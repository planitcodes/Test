"""Read-only Gmail: verification mail and application updates.

Scope is gmail.readonly, the narrowest that can search and read a message body.
Classification is local; mail is never sent to the AI, and bodies and codes are
never stored or logged.
"""

import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.utils import parseaddr
from urllib.parse import urlencode, urlsplit

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import crypto
from .config import env
from .logs import log
from .models import Application, EmailRecord, Job, SubmitState, utcnow
from .queue import PermanentError, RetryLater
from .settings_store import get_value, put_value

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
CLIENT_SECRET, TOKEN_SECRET = "gmail_client", "gmail_token"


class NotConnected(Exception):
    pass


# --- OAuth ---------------------------------------------------------------------


def set_client(db: Session, client_id: str, client_secret: str) -> None:
    crypto.put_secret(db, CLIENT_SECRET, json.dumps({"id": client_id, "secret": client_secret}), CLIENT_SECRET)


def _client(db: Session) -> dict:
    raw = crypto.get_secret(db, CLIENT_SECRET)
    if not raw:
        raise NotConnected("Add your Google OAuth client first.")
    return json.loads(raw)


def authorization_url(db: Session, redirect_uri: str) -> str:
    verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(24)
    pending = {"verifier": verifier, "state": state, "redirect_uri": redirect_uri, "at": time.time()}
    crypto.put_secret(db, "gmail_pending", json.dumps(pending), "gmail_pending")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return f"{env().google_auth_url}?" + urlencode({
        "client_id": _client(db)["id"], "redirect_uri": redirect_uri, "response_type": "code", "scope": SCOPE,
        "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256",
    })  # fmt: skip


def complete_authorization(db: Session, code: str, state: str) -> str:
    raw = crypto.get_secret(db, "gmail_pending")
    pending = json.loads(raw) if raw else {}
    if not pending or not hmac.compare_digest(pending["state"], state) or time.time() - pending["at"] > 900:
        raise PermanentError("This sign-in link has expired. Start again.")
    crypto.delete_secret(db, "gmail_pending")
    c = _client(db)
    r = httpx.post(env().google_token_url, timeout=20, data={
        "client_id": c["id"], "client_secret": c["secret"], "code": code, "code_verifier": pending["verifier"],
        "grant_type": "authorization_code", "redirect_uri": pending["redirect_uri"],
    })  # fmt: skip
    if r.status_code != 200 or "refresh_token" not in r.json():
        raise PermanentError("Google did not accept the sign-in. Check the OAuth client and try again.")
    tok = r.json()
    if SCOPE not in tok.get("scope", SCOPE).split():
        raise PermanentError("Permission to read Gmail was not granted.")
    _save_token(db, tok, tok["refresh_token"])
    email = Gmail(db)._get("profile")["emailAddress"]
    put_value(db, "gmail", {"email": email, "connected_at": utcnow().isoformat(), "last_sync": None, "error": ""})
    return email


def _save_token(db: Session, tok: dict, refresh: str) -> None:
    data = {
        "access": tok["access_token"],
        "refresh": refresh,
        "expires": time.time() + tok.get("expires_in", 3600) - 60,
    }
    crypto.put_secret(db, TOKEN_SECRET, json.dumps(data), TOKEN_SECRET)


def disconnect(db: Session) -> None:
    raw = crypto.get_secret(db, TOKEN_SECRET)
    if raw:
        try:
            httpx.post(env().google_revoke_url, data={"token": json.loads(raw)["refresh"]}, timeout=10)
        except httpx.HTTPError:
            pass  # local deletion below is what matters; access can also be removed in the Google account
    crypto.delete_secret(db, TOKEN_SECRET)
    put_value(db, "gmail", {})


def is_connected(db: Session) -> bool:
    return bool((get_value(db, "gmail") or {}).get("email"))


# --- reading ---------------------------------------------------------------------


@dataclass
class Mail:
    id: str
    sender: str
    subject: str
    received: datetime
    text: str
    links: list[str] = field(default_factory=list)

    @property
    def sender_domain(self) -> str:
        return parseaddr(self.sender)[1].rpartition("@")[2].lower()


class Gmail:
    def __init__(self, db: Session):
        self.db = db

    def _access(self) -> str:
        raw = crypto.get_secret(self.db, TOKEN_SECRET)
        if not raw:
            raise NotConnected("Gmail is not connected.")
        tok = json.loads(raw)
        if tok["expires"] > time.time():
            return tok["access"]
        c = _client(self.db)
        try:
            r = httpx.post(
                env().google_token_url,
                timeout=20,
                data={
                    "client_id": c["id"],
                    "client_secret": c["secret"],
                    "refresh_token": tok["refresh"],
                    "grant_type": "refresh_token",
                },
            )
        except httpx.HTTPError as e:
            raise RetryLater("could not reach Google") from e
        if r.status_code in (400, 401):
            state = get_value(self.db, "gmail") or {}
            put_value(self.db, "gmail", {**state, "error": "Google revoked access. Reconnect Gmail."})
            self.db.commit()
            raise NotConnected("Gmail access was revoked. Reconnect it in Settings.")
        if r.status_code != 200:
            raise RetryLater(f"Google answered {r.status_code}")
        _save_token(self.db, r.json(), r.json().get("refresh_token", tok["refresh"]))
        self.db.commit()
        return r.json()["access_token"]

    def _get(self, path: str, **params) -> dict:
        try:
            r = httpx.get(
                f"{env().gmail_api}/gmail/v1/users/me/{path}",
                params=params,
                headers={"Authorization": f"Bearer {self._access()}"},
                timeout=20,
            )
        except httpx.HTTPError as e:
            raise RetryLater("could not reach Gmail") from e
        if r.status_code == 429 or r.status_code >= 500:
            raise RetryLater(f"Gmail answered {r.status_code}")
        if r.status_code >= 400:
            raise PermanentError(f"Gmail answered {r.status_code}")
        return r.json()

    def search(self, query: str, limit: int = 50) -> list[str]:
        ids, token = [], ""
        while len(ids) < limit:
            page = self._get(
                "messages", q=query, maxResults=min(100, limit - len(ids)), **({"pageToken": token} if token else {})
            )
            ids += [m["id"] for m in page.get("messages", [])]
            token = page.get("nextPageToken", "")
            if not token:
                break
        return ids

    def read(self, mid: str) -> Mail:
        m = self._get(f"messages/{mid}", format="full")
        head = {h["name"].lower(): h["value"] for h in m["payload"].get("headers", [])}
        plain, html = [], []

        def walk(part: dict) -> None:
            data = (part.get("body") or {}).get("data")
            if data and part.get("mimeType", "").startswith("text/"):
                text = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
                (html if part["mimeType"] == "text/html" else plain).append(text)
            for p in part.get("parts") or []:
                walk(p)

        walk(m["payload"])
        soup = BeautifulSoup("\n".join(html), "html.parser")
        for t in soup(["style", "script"]):
            t.decompose()
        text = "\n".join(plain) or soup.get_text(" ")
        links = [a["href"] for a in soup.find_all("a", href=True)] + re.findall(
            r"https?://[^\s<>\"')]+", "\n".join(plain)
        )
        return Mail(
            mid,
            head.get("from", ""),
            head.get("subject", ""),
            datetime.fromtimestamp(int(m["internalDate"]) / 1000, UTC),
            text,
            list(dict.fromkeys(links)),
        )


# --- verification mail -------------------------------------------------------------

ATS_MAIL = (
    "myworkday.com",
    "myworkdayjobs.com",
    "workday.com",
    "icims.com",
    "taleo.net",
    "oracle.com",
    "greenhouse.io",
    "greenhouse-mail.io",
    "lever.co",
    "ashbyhq.com",
    "smartrecruiters.com",
    "eightfold.ai",
)
_VERIFY = re.compile(
    r"(verif(y|ication)|confirm your (e-?mail|account)|activate your|one-?time (pass)?code|security code)", re.I
)
_CODE = re.compile(
    r"(?:code|passcode|pin)\b[^A-Za-z0-9]{0,12}(?:is|below|:)?[^A-Za-z0-9]{0,12}([0-9]{4,8}|(?=[A-Z0-9]*\d)[A-Z0-9]{6,8})\b"
)


def site(host: str) -> str:
    """Registrable domain, near enough for comparing senders with portals."""
    parts = host.lower().rstrip(".").split(".")
    n = 3 if len(parts) > 2 and len(parts[-1]) == 2 and parts[-2] in ("co", "com", "org", "ac", "gov") else 2
    return ".".join(parts[-n:])


@dataclass
class Verification:
    link: str = ""
    code: str = ""


def pick_verification(mail: Mail, portal_host: str, employer: str) -> Verification | None:
    """Trust a message only if it comes from the portal or its ATS and, for links, leads back to the portal."""
    ours = site(mail.sender_domain) == site(portal_host)
    ats = any(mail.sender_domain == d or mail.sender_domain.endswith("." + d) for d in ATS_MAIL)
    words = f"{mail.subject}\n{mail.text}"
    if not _VERIFY.search(words) or not (ours or (ats and employer.lower() in (words + mail.sender).lower())):
        return None
    for link in mail.links:
        u = urlsplit(link)
        if (u.hostname or "").lower() == portal_host.lower() and re.search(r"verif|activat|confirm|token", link, re.I):
            return Verification(link=link)
    m = _CODE.search(words)
    return Verification(code=m[1]) if m else None


def find_verification(db: Session, portal_host: str, employer: str, since: datetime) -> Verification | None:
    g = Gmail(db)
    query = f"after:{int((since - timedelta(minutes=1)).timestamp())} (verify OR verification OR confirm OR activate OR code)"
    mails = sorted((g.read(i) for i in g.search(query, 20)), key=lambda m: m.received, reverse=True)
    return next(
        (
            v
            for m in mails
            if m.received >= since - timedelta(minutes=1) and (v := pick_verification(m, portal_host, employer))
        ),
        None,
    )


# --- application updates --------------------------------------------------------------

_RULES: list[tuple[str, str]] = [
    ("rejection", r"(unfortunately|regret to inform|not (be )?(moving|move|proceed\w*) forward|decided (not to|to (move|proceed) (forward )?with other)|pursue other candidates|other candidates whose|will not be (progressing|advancing)|no longer (under consideration|being considered)|position has been filled|not selected)"),
    ("offer", r"(pleased|excited|delighted|happy) to (extend|offer)|offer letter|formal offer"),
    ("interview", r"(invit\w+ (you )?(to|for) (an? )?([\w-]+ )?(interview|call|conversation)|schedule (an?|your|a time for) ([\w-]+ )?(interview|call|chat|conversation)|(phone|video|first[- ]round|onsite|superday|hirevue)\s*(interview|screen)|interview (invitation|request|availability|confirmation)|next (step|round).{0,60}(interview|call|speak)|like to (speak|meet|chat) with you)"),
    ("confirmation", r"(thank(s| you) for (applying|your (application|interest|submission))|(received|receipt of) your application|application (has been |was )?(received|submitted)|successfully (applied|submitted))"),
    ("verification", _VERIFY.pattern),
]  # fmt: skip


def classify(subject: str, text: str) -> str:
    """Rejections often open with thanks, so the order of the rules is the logic."""
    body = f"{subject}\n{text[:6000]}"
    return next((name for name, pattern in _RULES if re.search(pattern, body, re.I)), "other")


_GENERIC = {
    "capital",
    "partners",
    "group",
    "management",
    "inc",
    "llc",
    "the",
    "company",
    "financial",
    "holdings",
    "global",
    "corp",
    "technologies",
}


def match_application(db: Session, mail: Mail) -> tuple[Application | None, str]:
    """The employer must be named, and the title must settle it when there is a choice."""
    text = f"{mail.sender} {mail.subject} {mail.text[:6000]}".lower()
    hits = []
    for a in db.scalars(select(Application).join(Job).where(Application.submit_state != SubmitState.NONE)):
        name = re.sub(r"[^a-z0-9& ]", " ", a.job.company.lower()).strip()
        core = " ".join(w for w in name.split() if w not in _GENERIC) or name
        by_name = re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text) or (
            len(core) >= 4 and re.search(rf"(?<!\w){re.escape(core)}(?!\w)", text)
        )
        by_site = (
            a.job.company_ref
            and a.job.company_ref.board_url
            and site(mail.sender_domain) == site(urlsplit(a.job.company_ref.board_url).hostname or "-")
            and not any(site(mail.sender_domain) == d for d in ATS_MAIL)
        )
        if by_name or by_site:
            hits.append((a, a.job.title.lower() in text))
    titled = [a for a, t in hits if t]
    if len(titled) == 1:
        return titled[0], "Employer and job title match"
    if len(hits) == 1:
        return hits[0][0], "Only application at this employer"
    return None, f"{len(hits)} applications could match" if hits else ""


def sync(db: Session) -> dict:
    """Classify new job mail and move the matching applications along."""
    from .applications import email_update

    state = get_value(db, "gmail") or {}
    g = Gmail(db)
    last = state.get("last_sync")
    since = datetime.fromisoformat(last) - timedelta(hours=1) if last else utcnow() - timedelta(days=14)
    started, counts = utcnow(), {}
    query = f"after:{int(since.timestamp())} (application OR applying OR interview OR candidate OR position OR offer) -in:spam -in:trash"
    for mid in reversed(g.search(query, 300)):
        if db.scalar(select(EmailRecord.id).where(EmailRecord.message_id == mid)):
            continue
        mail = g.read(mid)
        kind = classify(mail.subject, mail.text)
        if kind in ("other", "verification"):
            continue
        a, why = match_application(db, mail)
        if a is None and kind != "interview":
            continue  # unrelated mail leaves no trace
        db.add(
            EmailRecord(
                message_id=mid,
                received_at=mail.received,
                sender=mail.sender[:300],
                subject=mail.subject[:500],
                category=kind,
                application_id=a.id if a else None,
                match_reason=why,
            )
        )
        if a:
            email_update(db, a, kind, mail.subject, mail.received)
        counts[kind] = counts.get(kind, 0) + 1
        db.commit()
    put_value(db, "gmail", {**(get_value(db, "gmail") or {}), "last_sync": started.isoformat(), "error": ""})
    log(__name__, logging.INFO, "gmail sync", **counts)
    return counts


def confirmation_received(db: Session, a: Application) -> bool:
    """Did the employer acknowledge this application after we pressed submit?"""
    if not is_connected(db) or not a.submit_started_at:
        return False
    g = Gmail(db)
    for mid in g.search(f"after:{int(a.submit_started_at.timestamp()) - 60} (application OR applying)", 50):
        mail = g.read(mid)
        if (
            mail.received >= a.submit_started_at - timedelta(minutes=1)
            and classify(mail.subject, mail.text) == "confirmation"
            and match_application(db, mail)[0] is a
        ):
            return True
    return False
