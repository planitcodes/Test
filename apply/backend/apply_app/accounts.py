"""Employer portal accounts: credentials, sign-in, registration, sessions."""

import logging
import re
import secrets
import string
from datetime import datetime
from urllib.parse import urlsplit

from playwright.sync_api import BrowserContext, Page
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import crypto
from .audit import audit
from .browser.adapters import Adapter, body_text, find_blocker, first, settle
from .browser.fields import main_frame
from .gmail import NotConnected, find_verification, is_connected
from .logs import log
from .models import Account, Application, AppStatus, utcnow
from .profile import get_profile
from .queue import RetryLater
from .settings_store import get_settings


class NeedsUser(Exception):
    """Stop and hand over. ``status`` is the application status to show."""

    def __init__(self, kind: str, reason: str, status: str = AppStatus.MANUAL):
        super().__init__(reason)
        self.kind, self.reason, self.status = kind, reason, status


_SYMBOLS = "!@#$%*?"


def generate_password(length: int = 20) -> str:
    """Random, and always containing each class that portals commonly demand."""
    sets = [string.ascii_lowercase, string.ascii_uppercase, string.digits, _SYMBOLS]
    chars = [secrets.choice(s) for s in sets] + [secrets.choice("".join(sets)) for _ in range(length - len(sets))]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def set_password(db: Session, acc: Account, password: str) -> None:
    acc.password_ref = crypto.put_secret(db, "account_password", password, acc.password_ref or None)


def find_account(db: Session, key: str) -> Account | None:
    return db.scalar(select(Account).where(Account.portal_key == key))


def forget_session(db: Session, acc: Account) -> None:
    crypto.delete_storage_state(acc.session_ref)
    acc.session_ref, acc.session_state, acc.session_saved_at = "", "none", None


def delete_credentials(db: Session, acc: Account) -> None:
    crypto.delete_secret(db, acc.password_ref)
    acc.password_ref = ""
    forget_session(db, acc)
    acc.status = "disabled"


def delete_account(db: Session, acc: Account) -> None:
    """Removes APPLY's record. The account on the employer's site is not touched."""
    delete_credentials(db, acc)
    db.delete(acc)


def save_session(db: Session, acc: Account, ctx: BrowserContext) -> None:
    acc.session_ref = crypto.save_storage_state(ctx.storage_state(), acc.session_ref)
    acc.session_saved_at, acc.session_state = utcnow(), "active"
    db.commit()


_BAD_LOGIN = re.compile(
    r"(wrong|invalid|incorrect|not recogni[sz]ed|doesn.t match|does not match|could not (find|sign)|unable to sign)[^.]{0,60}",
    re.I,
)
_LOCKED = re.compile(r"(account (is |has been )?(temporarily )?locked|too many (failed )?(attempts|sign))", re.I)
_EXISTS = re.compile(r"(already (exists|registered|in use|have an account|been used)|account with this e-?mail)", re.I)
_UNVERIFIED = re.compile(
    r"(verify your (e-?mail|account)|verification (e-?mail|link|code)|check your (e-?mail|inbox)|confirm your e-?mail|sent (you )?(an e-?mail|a code)|activate your account)",
    re.I,
)


class SignIn:
    """Get past a sign-in wall on the current page, or raise."""

    def __init__(self, db: Session, page: Page, adapter: Adapter, a: Application, authorized: bool, tick):
        self.db, self.page, self.adapter, self.a = db, page, adapter, a
        self.authorized, self.tick = authorized, tick
        self.url = page.url

    def run(self) -> Account:
        key = self.adapter.portal_key(self.url)
        acc = find_account(self.db, key)
        if acc and acc.status in ("login_failed", "locked", "disabled") and not self.authorized:
            raise NeedsUser(
                "login",
                f"The {acc.employer} account needs attention: {acc.last_error or acc.status}",
                AppStatus.ACCOUNT_REQUIRED,
            )
        if acc and acc.password_ref:
            if acc.session_state == "active":
                acc.session_state = "expired"
            self._attach(acc)
            # A pending account whose form was never sent has nothing to sign in to.
            if acc.status == "pending" and acc.verification == "unknown":
                self._register(acc)
            else:
                self._sign_in(acc)
            return acc
        if not (self.authorized or get_settings(self.db).approval.allow_account_creation):
            raise NeedsUser(
                "account",
                f"{self.a.job.company} requires an account. Authorize one, or add your existing login.",
                AppStatus.ACCOUNT_REQUIRED,
            )
        acc = acc or self._new_account(key)
        self._attach(acc)
        self._register(acc)
        return acc

    def _attach(self, acc: Account) -> None:
        self.a.account_id = acc.id
        self.db.commit()

    def _new_account(self, key: str) -> Account:
        p = get_profile(self.db)
        username = get_settings(self.db).approval.account_username or p.email
        if not username:
            raise NeedsUser(
                "account", "Add your email address to the candidate profile first.", AppStatus.ACCOUNT_REQUIRED
            )
        u = urlsplit(self.url)
        acc = Account(
            portal_key=key,
            employer=self.a.job.company,
            portal_url=f"{u.scheme}://{u.netloc}",
            ats=self.adapter.name,
            username=username,
        )
        # Saved before the form is sent: a crash must not orphan a real account.
        set_password(self.db, acc, generate_password())
        self.db.add(acc)
        self.db.flush()
        audit(self.db, "account.created", f"account:{acc.id}", employer=acc.employer, ats=acc.ats)
        return acc

    def _password(self, acc: Account) -> str:
        """Release the password only to the portal it was made for."""
        if (
            self.adapter.portal_key(main_frame(self.page).url) != acc.portal_key
            and self.adapter.portal_key(self.page.url) != acc.portal_key
        ):
            raise NeedsUser(
                "login", "The sign-in page is not on the site this account belongs to.", AppStatus.ACCOUNT_REQUIRED
            )
        return crypto.get_secret(self.db, acc.password_ref) or ""

    def _blockers(self) -> None:
        if b := find_blocker(self.page):
            raise NeedsUser(*b)

    def _register(self, acc: Account) -> None:
        self.tick("Creating an account")
        if not self.adapter.show_register(self.page):
            raise NeedsUser("account", "Could not find the create-account form.", AppStatus.ACCOUNT_REQUIRED)
        self._blockers()
        since = utcnow()
        sent = self.adapter.register(self.page, acc.username, self._password(acc), get_profile(self.db))
        if not sent:
            raise NeedsUser(
                "account",
                "The create-account form has terms only you can accept. Accept them in the live browser, create the account, then resume.",
                AppStatus.ACCOUNT_REQUIRED,
            )
        text = body_text(self.page)
        log(__name__, logging.INFO, "registration form sent", account=acc.id)
        if _EXISTS.search(text):
            self._fail(acc, "login_failed", "An account already exists for this email. Add its password in Accounts.")
        self._blockers()
        acc.verification = "pending" if _UNVERIFIED.search(text) else "not_required"
        self.db.commit()
        if acc.verification == "pending":
            self._verify(acc, since)
        if self.adapter.needs_sign_in(self.page):
            self._sign_in(acc, since)
        else:
            self._success(acc)

    def _sign_in(self, acc: Account, since: datetime | None = None) -> None:
        self.tick("Signing in")
        self._blockers()
        began = since or utcnow()
        self.adapter.sign_in(self.page, acc.username, self._password(acc))
        text = body_text(self.page)
        if _LOCKED.search(text):
            self._fail(acc, "locked", "The employer's site has locked this account.")
        self._blockers()
        if acc.verification in ("pending", "unknown") and _UNVERIFIED.search(text):
            acc.verification = "pending"
            self.db.commit()
            self._verify(acc, began)
            if self.adapter.needs_sign_in(self.page):
                self.adapter.sign_in(self.page, acc.username, self._password(acc))
        if self.adapter.needs_sign_in(self.page):
            m = _BAD_LOGIN.search(body_text(self.page))
            # One attempt per run: repeated guesses are how accounts get locked.
            self._fail(acc, "login_failed", m.group(0).strip() if m else "Sign-in did not succeed.")
        self._success(acc)

    def _fail(self, acc: Account, status: str, reason: str) -> None:
        acc.status, acc.last_error = status, reason
        self.db.commit()
        raise NeedsUser("login", f"{acc.employer}: {reason}", AppStatus.ACCOUNT_REQUIRED)

    def _success(self, acc: Account) -> None:
        acc.status, acc.last_error, acc.last_login_at = "active", "", utcnow()
        if acc.verification == "pending":
            acc.verification = "verified"
        save_session(self.db, acc, self.page.context)
        audit(self.db, "account.login", f"account:{acc.id}", employer=acc.employer)
        self.db.commit()

    def _verify(self, acc: Account, since: datetime) -> None:
        """Ordinary email verification. MFA codes never come through here."""
        host = urlsplit(self.url).hostname or ""
        if not is_connected(self.db):
            raise NeedsUser(
                "verification",
                "Check your email for the verification message, complete it, then resume. Connecting Gmail automates this.",
                AppStatus.VERIFICATION_PENDING,
            )
        # An earlier run may have requested the message this one is looking for.
        since = min(since, acc.created_at) if acc.verification == "pending" and acc.last_login_at is None else since
        for attempt in range(12):
            self.tick("Waiting for the verification email")
            try:
                v = find_verification(self.db, host, acc.employer, since)
            except NotConnected as e:
                raise NeedsUser("verification", str(e), AppStatus.VERIFICATION_PENDING) from e
            if v:
                break
            self.page.wait_for_timeout(min(2000 * (attempt + 1), 15000))
        else:
            raise RetryLater("The verification email has not arrived yet.", delay=300)
        if v.link:
            self.page.goto(v.link)
            settle(self.page)
            self.page.goto(self.url)
            settle(self.page)
            self.adapter.start(self.page)
        else:
            f = main_frame(self.page)
            box = first(
                f,
                "input[autocomplete=one-time-code]",
                "input[name*=code i]",
                "input[id*=code i]",
                "input[data-automation-id*=code i]",
            )
            if box is None:
                raise NeedsUser(
                    "verification",
                    "A code arrived by email but the page has no place to enter it.",
                    AppStatus.VERIFICATION_PENDING,
                )
            box.fill(v.code)
            self.adapter._press(self.page, ("button:text-matches('(verify|confirm|continue|submit)', 'i')",), box)
        acc.verification = "verified"
        audit(self.db, "account.verified", f"account:{acc.id}", employer=acc.employer)
        self.db.commit()
