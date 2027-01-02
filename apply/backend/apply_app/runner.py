"""Drive one application in a browser, from the posting to the decision to submit.

The one irreversible act is the click in ``_submit``. ``submit_state`` is
committed as SUBMITTING before it. Any later run that finds that state looks for
evidence that the application went through, and never clicks again.
"""

import logging
import mimetypes
import threading
import uuid
from contextlib import contextmanager
from datetime import timedelta
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, sync_playwright
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import crypto
from .accounts import NeedsUser, SignIn, find_account, save_session
from .ai import AIError, get_ai
from .applications import (
    S,
    duplicate_of,
    fingerprint,
    mark_submitted,
    may_auto_submit,
    open_questions,
    set_status,
    submitted_today,
)
from .browser.adapters import ADAPTERS, Adapter, find_blocker, pick_adapter, settle
from .browser.fields import FormField, extract, fill, load_options, page_errors, same_value
from .config import env
from .db import session
from .gmail import NotConnected, confirmation_received
from .logs import log, redact
from .models import Account, Application, ApplicationAnswer, ApplicationEvent, LiveRun, SubmitState, Task, utcnow
from .net import host_is_public
from .notify import notify
from .profile import get_profile
from .qa import (
    ALWAYS_REVIEW,
    Question,
    Resolution,
    clean_label,
    display_label,
    fit,
    map_to_fact,
    resolve,
    sensitivity_of,
)
from .queue import PermanentError, Requeue, RetryLater
from .resumes import cover_letter_docx, make_cover_letter, resume_path, select_resume
from .settings_store import get_settings

MAX_PAGES = 15


class Stopped(Exception):
    """The user pressed Stop."""


@contextmanager
def browser_page(storage_state: dict | None):
    """A fresh, disposable browser. No stealth: sites may see it is automated."""
    e = env()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=e.headless, args=["--window-size=1360,900", "--window-position=0,0"])
        try:
            ctx = browser.new_context(
                storage_state=storage_state,
                viewport={"width": 1340, "height": 800},
                accept_downloads=False,
                timezone_id=e.timezone,
            )
            ctx.set_default_timeout(15000)
            if not e.allow_private_targets:
                # A hostile page must not be able to use this browser to reach the home network.
                ctx.route("**/*", lambda r: r.continue_() if _public(r.request.url) else r.abort())
            yield ctx.new_page()
        finally:
            try:
                browser.close()
            except PlaywrightError:
                pass


def _public(url: str) -> bool:
    u = urlsplit(url)
    return u.scheme in ("data", "blob", "about") or (
        u.scheme in ("http", "https", "ws", "wss") and host_is_public(u.hostname or "")
    )


class Run:
    def __init__(self, db: Session, a: Application, payload: dict, stop: threading.Event):
        self.db, self.a, self.stop = db, a, stop
        self.interactive = bool(payload.get("interactive"))
        self.may_submit = bool(payload.get("submit"))
        self.authorized = bool(payload.get("authorize_account"))
        self.allow_similar = bool(payload.get("allow_similar"))
        self.settings, self.profile = get_settings(db), get_profile(db)
        self.adapter: Adapter = Adapter()
        self.page: Page = None  # type: ignore[assignment]
        self.live = LiveRun(application_id=a.id)
        self.seen: set[str] = set()
        self.user_values: dict[str, str] = {}
        self.page_no = 1

    # --- bookkeeping

    def event(self, kind: str, message: str, shot: str = "") -> None:
        self.db.add(ApplicationEvent(application_id=self.a.id, kind=kind, message=redact(message), screenshot=shot))
        self.db.commit()

    def screenshot(self, label: str) -> str:
        name = f"{self.a.id}-{uuid.uuid4().hex}.png"
        try:
            self.page.screenshot(
                path=env().screenshots_dir / name,
                full_page=True,
                mask=[self.page.locator("input[type=password]")],
                timeout=15000,
            )
        except PlaywrightError:
            return ""
        self.event("screenshot", label, name)
        return name

    def tick(self, step: str = "") -> None:
        """Between actions: report progress and obey the user and shutdown."""
        self.db.refresh(self.live)
        self.live.heartbeat_at = utcnow()
        if step:
            self.live.step = self.a.last_step = step
        command, self.live.command = self.live.command, ""
        self.db.commit()
        if self.stop.is_set():
            raise Requeue("The worker is shutting down; the application will continue after restart")
        if command == "stop":
            raise Stopped
        if command == "pause":
            self.hold("You took control", "paused")

    def hold(self, reason: str, state: str = "waiting", until=None) -> None:
        """Leave the browser to the user until they resume, or ``until()`` is true."""
        before = {f.key: f.value for f in extract(self.page)}
        self.live.state, self.live.reason = state, reason
        self.db.commit()
        if state == "waiting":
            notify(self.db, "The browser needs you", f"{self.a.job.company}: {reason}", "action", "/browser")
            self.db.commit()
        self.page.bring_to_front()
        deadline = utcnow() + timedelta(minutes=self.settings.browser.manual_hold_minutes)
        while True:
            self.page.wait_for_timeout(700)
            self.db.refresh(self.live)
            self.live.heartbeat_at = utcnow()
            command, self.live.command = self.live.command, ""
            self.db.commit()
            if self.stop.is_set():
                raise Requeue("The worker is shutting down; the application will continue after restart")
            if command == "stop":
                raise Stopped
            if command == "resume" or (until and until()):
                break
            if utcnow() > deadline:
                raise NeedsUser("timeout", f"{reason}. Nobody took over in time.")
        self.live.state, self.live.reason = "running", ""
        self.db.commit()
        # What the user typed in the browser is their answer.
        for f in extract(self.page):
            if f.value and f.type != "file" and before.get(f.key, "") != f.value:
                self.user_values[f.key] = f.value

    def check_blockers(self) -> None:
        while b := find_blocker(self.page):
            kind, reason = b
            if kind == "blocked" or not self.interactive:
                raise NeedsUser(
                    kind, reason + ("" if kind == "blocked" else ". Open it in the live browser to continue.")
                )
            self.hold(reason, until=lambda: find_blocker(self.page) is None)

    # --- the whole run

    def execute(self) -> None:
        a = self.a
        if a.submit_state == SubmitState.CONFIRMED:
            return
        if a.submit_state == SubmitState.NONE:
            if (dup := duplicate_of(self.db, a)) and not self.allow_similar:
                raise NeedsUser("duplicate", f"You already applied to this role (application {dup.id}).")
            self._documents()
            if self.may_submit and fingerprint(a) != a.approved_fingerprint:
                self.may_submit = False
            set_status(self.db, a, S.IN_PROGRESS)
            a.prepared_at = utcnow()
            a.validation_errors = []
        self.db.add(self.live)
        self.db.commit()
        url = a.job.apply_url or a.job.url
        if not _public(url):
            raise PermanentError("The posting address is private or local")
        acc = a.account or self._account_for(url)
        state = crypto.load_storage_state(acc.session_ref) if acc else None
        try:
            with browser_page(state) as self.page:
                self._go(url)
                if a.submit_state == SubmitState.SUBMITTING:
                    self._reconcile()
                else:
                    self._complete()
        finally:
            self.live.state, self.live.ended_at, self.live.command = "ended", utcnow(), ""
            self.db.commit()

    def _account_for(self, url: str) -> Account | None:
        """The account to load a session from, before the page can say which ATS it runs."""
        if cls := next((c for c in ADAPTERS if c.matches_url(url)), None):
            return find_account(self.db, cls().portal_key(url))
        host = urlsplit(url).netloc.lower()
        return next((x for x in self.db.scalars(select(Account)) if x.portal_key.split(":", 1)[1] == host), None)

    def _documents(self) -> None:
        a = self.a
        if not a.resume_id:
            r, why = select_resume(self.db, a.job)
            if r is None:
                raise NeedsUser("resume", "Upload a resume before applying.")
            a.resume, a.resume_reason = r, why
        # An empty letter marked approved means the user wants none.
        if not a.cover_letter and not a.cover_letter_approved:
            a.cover_letter, a.cover_letter_flags, a.cover_letter_approved = make_cover_letter(self.db, a.job, a.resume)
        self.db.commit()

    def _go(self, url: str) -> None:
        r = self.page.goto(url, wait_until="domcontentloaded", timeout=45000)
        settle(self.page)
        code = r.status if r else 200
        if code in (404, 410):
            self.a.job.closed = True
            raise PermanentError("The posting is no longer available")
        if code == 429 or code >= 500:
            raise RetryLater(f"The site answered {code}")
        if code in (401, 403) and not find_blocker(self.page):
            raise NeedsUser("blocked", f"The site refused access ({code})")
        self.adapter = pick_adapter(self.page, url)
        self.a.ats = self.adapter.name
        self.tick("Opened the posting")

    def _complete(self) -> None:
        self.check_blockers()
        if self.adapter.already_applied(self.page):
            mark_submitted(self.db, self.a, "The employer's site says you already applied")
            self.db.commit()
            return
        self.adapter.start(self.page)
        self.check_blockers()
        if self.adapter.needs_sign_in(self.page):
            self._sign_in()
        self.tick("Filling in the form")
        previous = ""
        while True:
            self.check_blockers()
            if self.adapter.already_applied(self.page):
                mark_submitted(self.db, self.a, "The employer's site says you already applied")
                self.db.commit()
                return
            fields = self._fill_page()
            if self.adapter.submit_button(self.page) and not self.adapter.next_button(self.page):
                return self._review(fields)
            self._require_answers(fields)
            nxt = self.adapter.next_button(self.page)
            if nxt is None:
                self.screenshot("Could not find the way forward")
                self._handover("navigation", "Could not find a Next or Submit button on this page")
                continue
            previous = self.adapter.signature(self.page)
            nxt.click()
            settle(self.page)
            self._wait_for_change(previous)
            if self.adapter.signature(self.page) == previous:
                errors = page_errors(self.page) or [f"{f.label}: {f.error}" for f in extract(self.page) if f.error]
                self.a.validation_errors = errors
                self.screenshot("The form did not accept this page")
                self._handover(
                    "validation", "The form did not accept this page: " + ("; ".join(errors[:3]) or "no reason shown")
                )
                continue
            self.a.validation_errors = []
            self.page_no += 1
            if self.page_no > MAX_PAGES:
                raise NeedsUser("navigation", f"Gave up after {MAX_PAGES} pages")
            self.tick(f"Page {self.page_no}")

    def _wait_for_change(self, previous: str) -> None:
        for _ in range(20):
            if self.adapter.signature(self.page) != previous or page_errors(self.page):
                return
            self.page.wait_for_timeout(250)

    def _handover(self, kind: str, reason: str) -> None:
        if not self.interactive:
            raise NeedsUser(kind, reason)
        self.hold(reason)

    def _sign_in(self) -> None:
        try:
            SignIn(self.db, self.page, self.adapter, self.a, self.authorized, self.tick).run()
        except NeedsUser as e:
            if not self.interactive or e.kind in ("account", "login") and not self.authorized:
                raise
            self.screenshot(e.reason)
            self.hold(e.reason, until=None)
            if self.adapter.needs_sign_in(self.page):
                raise
            if acc := find_account(self.db, self.adapter.portal_key(self.page.url)):
                acc.status, acc.last_error, acc.last_login_at = "active", "", utcnow()
                if acc.verification == "pending":
                    acc.verification = "verified"
                save_session(self.db, acc, self.page.context)
        if not self.adapter.on_form(self.page):
            self.adapter.start(self.page)

    # --- one page of the form

    def _fill_page(self) -> list[FormField]:
        self.adapter.prepare_page(self.page, self.profile)
        done: set[str] = set()
        # Filling one field can reveal others, so read again until nothing is new.
        for _ in range(5):
            fields = extract(self.page)
            new = [f for f in fields if f.key not in done]
            if not new:
                break
            self._identify(new)
            for f in new:
                done.add(f.key)
                self.tick()
                self._answer(f)
            self.page.wait_for_timeout(150)
        return extract(self.page)

    def _identify(self, fields: list[FormField]) -> None:
        """Rules first. Only labels they cannot place go to the AI, and it returns a fact's name, not a value."""
        unknown = []
        for f in fields:
            f.fact = self.adapter.preset(f)
            label = clean_label(f.label)
            if (
                not (
                    f.fact
                    or f.type in ("file", "checkbox", "textarea")
                    or map_to_fact(label, f.hint)
                    or sensitivity_of(label)
                )
                and f.required
                and not f.value
            ):
                unknown.append(f)
        unknown = [f for f in unknown if not self._stored(f)]
        ai = get_ai(self.db) if unknown and self.settings.ai.interpret_forms else None
        if not ai:
            return
        for f in unknown:
            load_options(f)
        self.db.commit()
        try:
            found = ai.map_fields(
                [
                    {"field_id": f.key, "label": f.label, "hint": f.hint, "type": f.type, "options": f.options[:40]}
                    for f in unknown
                ]
            )
        except AIError as e:
            log(__name__, logging.WARNING, "AI form interpretation failed", error=str(e))
            return
        for f in unknown:
            if f.key in found:
                f.fact = "ai:" + found[f.key]

    def _stored(self, f: FormField) -> ApplicationAnswer | None:
        return self.db.scalar(
            select(ApplicationAnswer).where(
                ApplicationAnswer.application_id == self.a.id, ApplicationAnswer.field_key == f.key
            )
        )

    def _answer(self, f: FormField) -> None:
        self.seen.add(f.key)
        if f.type == "file":
            return self._upload(f)
        row = self._stored(f)
        if f.key in self.user_values:
            res = Resolution(self.user_values[f.key], "user", "approved", reason="You entered this in the browser")
        elif row and row.status == "approved":
            res = Resolution(row.value, row.source, "approved", row.sensitivity, row.reason)
        else:
            load_options(f)
            guessed = f.fact.startswith("ai:")
            q = Question(
                f.label,
                "radio" if f.type == "buttons" else f.type,
                f.required,
                f.options,
                f.hint,
                f.fact.removeprefix("ai:"),
                f.max_length,
            )
            if f.fact.endswith(".current"):
                # "I currently work here" describes a job; it is not an attestation.
                res = Resolution(
                    self.profile.fact(f.fact) or "No", "profile", "auto", reason="From your employment history"
                )
                if f.type != "checkbox":
                    res.value = fit(res.value, q) or ""
            elif f.fact and not guessed and self.profile.fact(f.fact) is None:
                res = Resolution(
                    status="needs_review" if f.required else "skipped",
                    reason=f"Your profile does not say: {f.fact.split('.')[-1].replace('_', ' ')}",
                )
            else:
                res = resolve(self.db, q, self.profile, self.a.job, self.a.resume)
            if guessed and res.source == "profile":
                res.status, res.reason = (
                    "needs_review",
                    f"AI matched this field to your profile ({q.fact.replace('_', ' ')}); please check",
                )
        row = self._record(f, res, row)
        # Sensitive answers reach the page only after the user has approved them.
        if not res.value or (res.sensitivity in ALWAYS_REVIEW and res.status != "approved"):
            return
        if same_value(res.value, f.value, f.type):
            return
        try:
            fill(f, res.value)
        except (PlaywrightError, ValueError) as e:
            row.status, row.reason = "needs_review", f"Could not enter this value: {str(e).splitlines()[0][:150]}"
            self.db.commit()

    def _record(self, f: FormField, res: Resolution, row: ApplicationAnswer | None) -> ApplicationAnswer:
        row = row or ApplicationAnswer(application_id=self.a.id, field_key=f.key)
        row.question, row.field_type, row.options, row.required = display_label(f.label), f.type, f.options, f.required
        row.value, row.source, row.status, row.sensitivity, row.reason, row.page = (
            res.value,
            res.source,
            res.status,
            res.sensitivity,
            res.reason,
            self.page_no,
        )
        self.db.add(row)
        self.db.commit()
        return row

    def _upload(self, f: FormField) -> None:
        label = f"{f.label} {f.hint}".lower()
        cover = "cover" in label
        if cover and not self.a.cover_letter:
            self._record(
                f,
                Resolution(status="needs_review" if f.required else "skipped", reason="No cover letter prepared"),
                self._stored(f),
            )
            return
        if not cover and not ("resume" in label or "résumé" in label or "cv" in label.split() or f.required):
            self._record(f, Resolution(status="skipped", reason="Optional upload"), self._stored(f))
            return
        if (
            not cover
            and not any(w in label for w in ("resume", "résumé", "cv", "curriculum"))
            and f"{self.a.resume_id}" in self.seen
        ):
            self._record(
                f,
                Resolution(status="needs_review", reason="A document other than your resume is required"),
                self._stored(f),
            )
            return
        r = self.a.resume
        assert r is not None
        name = "Cover Letter.docx" if cover else r.filename
        if not f.value:
            # From memory: the browser reads the file again when the form is sent.
            data = cover_letter_docx(self.a.cover_letter) if cover else resume_path(r).read_bytes()
            mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
            f.locator().set_input_files({"name": name, "mimeType": mime, "buffer": data})
            settle(self.page)
        self.seen.add(f"{self.a.resume_id}")
        ok = not cover or self.a.cover_letter_approved
        self._record(
            f,
            Resolution(
                name,
                "resume",
                "auto" if ok else "needs_review",
                reason="Cover letter" if cover else self.a.resume_reason,
            ),
            self._stored(f),
        )

    def _missing(self, fields: list[FormField]) -> list[FormField]:
        return [f for f in fields if f.required and not f.value]

    def _require_answers(self, fields: list[FormField]) -> None:
        """A wizard will not advance past an empty required field, so ask now."""
        while missing := self._missing(fields):
            for f in missing:
                if row := self._stored(f):
                    row.status = "needs_review"
            self.db.commit()
            names = "; ".join(display_label(f.label)[:80] for f in missing[:3])
            if not self.interactive:
                self.screenshot("Waiting for your answers")
            self._handover("questions", f"{len(missing)} required question(s) need your answer: {names}")
            fields = self._fill_page()

    # --- review and submit

    def _review(self, fields: list[FormField]) -> None:
        a = self.a
        self.tick("Checking the completed form")
        for f in fields:
            row = self._stored(f)
            if (
                row
                and row.value
                and row.status != "needs_review"
                and f.type != "file"
                and not same_value(row.value, f.value, f.type)
                and not (f.type == "checkbox" and row.value == "No")
            ):
                row.status, row.reason = "needs_review", f"The form shows {f.value!r} instead"
        for f in self._missing(fields):
            row = self._stored(f)
            if row and row.status != "needs_review":
                row.status = "needs_review"
        a.validation_errors = [f"{display_label(f.label)}: {f.error}" for f in fields if f.error]
        # Answers from an earlier version of the form no longer apply.
        for row in list(a.answers):
            if row.field_key not in self.seen:
                self.db.delete(row)
        self.db.commit()
        self.db.refresh(a, ["answers"])
        self.screenshot("Completed form, before submission")
        reason = self._may_submit_now()
        if reason:
            waiting = len(open_questions(a))
            set_status(
                self.db, a, S.READY, f"{waiting} answer{'s' if waiting > 1 else ''} to confirm" if waiting else reason
            )
            notify(self.db, "Ready for your review", f"{a.job.company}: {a.job.title}", "action", f"/review?id={a.id}")
            self.db.commit()
            return
        self._submit()

    def _may_submit_now(self) -> str:
        """'' only when every condition for submitting holds."""
        a = self.a
        if self.may_submit:
            if open_questions(a) or a.validation_errors:
                return "The form changed since you approved it"
            if fingerprint(a) != a.approved_fingerprint:
                return "The form changed since you approved it"
        elif why := may_auto_submit(a, self.settings):
            return why
        host = (urlsplit(self.page.url).hostname or "").lower()
        if not env().live_submission and host not in env().test_hosts:
            return "Live submission is switched off (APPLY_LIVE_SUBMISSION)"
        if submitted_today(self.db) >= self.settings.limits.daily_submissions:
            return "Daily submission limit reached"
        return ""

    def _submit(self) -> None:
        a = self.a
        self.tick("Submitting")
        btn = self.adapter.submit_button(self.page)
        if btn is None:
            raise NeedsUser("navigation", "The Submit button disappeared")
        # Re-read under the lock: nothing else may have submitted this meanwhile.
        self.db.refresh(a)
        if a.submit_state != SubmitState.NONE or (duplicate_of(self.db, a) and not self.allow_similar):
            raise NeedsUser("duplicate", "This role was already submitted.")
        before = self.page.url
        a.submit_state, a.submit_started_at = SubmitState.SUBMITTING, utcnow()
        self.db.commit()
        try:
            btn.click(no_wait_after=True)
        except PlaywrightError as e:
            log(__name__, logging.WARNING, "submit click raised", error=str(e).splitlines()[0])
        self._await_outcome(before)

    def _await_outcome(self, before: str) -> None:
        for i in range(max(4, env().confirmation_seconds * 2)):
            self.page.wait_for_timeout(500)
            if self._confirmed():
                return
            if find_blocker(self.page) and i > 2:
                break
            # The form itself refused, client side: nothing was sent.
            if (
                i > 2
                and self.page.url == before
                and (bad := [f"{display_label(f.label)}: {f.error}" for f in extract(self.page) if f.error])
            ):
                self.a.submit_state, self.a.submit_started_at, self.a.validation_errors = SubmitState.NONE, None, bad
                self.a.approved_at, self.a.approved_fingerprint = None, ""
                self.screenshot("The form rejected the submission")
                raise NeedsUser("validation", "The form rejected the submission: " + "; ".join(bad[:3]))
        self.screenshot("No confirmation appeared")
        if self.interactive and find_blocker(self.page):
            self.hold(
                "Finish the check in the browser. If the form is still there, press its Submit button yourself, then resume.",
                until=self._has_confirmation,
            )
            if self._confirmed():
                return
        self._reconcile()

    def _has_confirmation(self) -> bool:
        return self.adapter.confirmation(self.page) is not None

    def _confirmed(self) -> bool:
        try:
            c = self.adapter.confirmation(self.page)
        except PlaywrightError:
            return False  # mid-navigation
        if c is None:
            return False
        mark_submitted(self.db, self.a, c.text, c.number)
        self.db.commit()
        self.screenshot("Confirmation")
        notify(
            self.db,
            "Application submitted",
            f"{self.a.job.company}: {self.a.job.title}",
            "info",
            f"/tracker?id={self.a.id}",
        )
        self.db.commit()
        return True

    def _reconcile(self) -> None:
        """A submission was started and its result is unknown. Gather evidence; never resubmit."""
        a = self.a
        self.event("step", "Checking whether the earlier submission went through")
        evidence = ""
        try:
            if confirmation_received(self.db, a):
                evidence = "Confirmed by email"
        except (NotConnected, RetryLater, PermanentError):
            pass
        if not evidence:
            try:
                self.page.goto(a.job.apply_url or a.job.url)
                settle(self.page)
                if not self.adapter.already_applied(self.page):
                    self.adapter.start(self.page)
                    if self.adapter.needs_sign_in(self.page):
                        SignIn(self.db, self.page, self.adapter, a, False, self.tick).run()
                if self.adapter.already_applied(self.page):
                    evidence = "The employer's site shows your application"
            except (PlaywrightError, NeedsUser, RetryLater) as e:
                log(__name__, logging.INFO, "could not check the portal", application=a.id, error=type(e).__name__)
        if evidence:
            mark_submitted(self.db, a, evidence)
            self.db.commit()
            return
        self.screenshot("Submission could not be confirmed")
        raise NeedsUser(
            "unconfirmed",
            "The application may have been submitted, but no confirmation was found. Check with the employer's site or your email, then record the result here.",
        )


def pace(db: Session, payload: dict) -> None:
    """Spread out unattended runs."""
    gap = get_settings(db).limits.seconds_between_applications
    last = db.scalar(select(LiveRun.started_at).order_by(LiveRun.id.desc()).limit(1))
    if not payload.get("interactive") and last and (wait := gap - (utcnow() - last).total_seconds()) > 0:
        raise Requeue("Pacing between applications", delay=wait)


def handle_apply(task: Task, stop: threading.Event) -> dict:
    """Queue handler. Raises only for failures worth retrying."""
    with session() as db:
        a = db.get(Application, task.payload["application_id"])
        if a is None or a.skipped or a.status in (S.WITHDRAWN, S.REJECTED, S.INTERVIEW, S.OFFER):
            return {"note": "nothing to do"}
        pace(db, task.payload)
        run = Run(db, a, task.payload, stop)
        try:
            run.execute()
        except NeedsUser as e:
            run.event("step", e.reason)
            set_status(db, a, e.status, e.reason)
            notify(db, "An application needs you", f"{a.job.company}: {e.reason}", "action", f"/review?id={a.id}")
        except Stopped:
            set_status(db, a, S.MANUAL, "Stopped by you")
        except (RetryLater, Requeue, PermanentError) as e:
            if a.account and a.account.verification == "pending" and isinstance(e, RetryLater):
                set_status(db, a, S.VERIFICATION_PENDING, str(e))
            db.commit()
            raise
        except PlaywrightError as e:
            # Includes browser crashes. Progress is in the database; start again.
            db.commit()
            log(
                __name__,
                logging.ERROR,
                "browser error",
                application=a.id,
                step=a.last_step,
                error=str(e).splitlines()[0],
            )
            raise RetryLater(f"Browser error: {str(e).splitlines()[0][:200]}") from e
        db.commit()
        return {"status": a.status, "text": a.status_reason}


def apply_failed(task: Task, error: str) -> None:
    """All retries are used up."""
    with session() as db:
        a = db.get(Application, task.payload["application_id"])
        if a is None or a.status in (S.SUBMITTED, S.INTERVIEW, S.REJECTED, S.OFFER, S.WITHDRAWN):
            return
        if a.submit_state == SubmitState.SUBMITTING:
            set_status(db, a, S.MANUAL, "The application may have been submitted, but this could not be confirmed.")
        elif "verification email" in error:
            set_status(db, a, S.VERIFICATION_PENDING, error)
        else:
            set_status(db, a, S.FAILED, error)
        notify(db, "Application failed", f"{a.job.company}: {error[:300]}", "error", f"/review?id={a.id}")
