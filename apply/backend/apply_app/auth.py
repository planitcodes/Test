"""Single-user dashboard authentication."""

import hashlib
import hmac
import logging
import os
import secrets
from datetime import timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import HTTPException, Request
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .config import env
from .logs import log
from .models import AuthSession, LoginAttempt, utcnow
from .settings_store import get_value, put_value

COOKIE = "apply_session"
MIN_PASSWORD = 12
_ph = PasswordHasher()


def _setup_token_path():
    return env().secrets_dir / "setup-token"


def is_configured(db: Session) -> bool:
    return get_value(db, "admin") is not None


def ensure_setup_token(db: Session) -> None:
    """First boot: whoever can read the NAS logs or secrets folder claims the dashboard."""
    path = _setup_token_path()
    if is_configured(db):
        path.unlink(missing_ok=True)
        return
    if not path.exists():
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(18))
    log(
        __name__, logging.WARNING, f"First-run setup: open the dashboard and enter this setup key -> {path.read_text()}"
    )


def set_password(db: Session, password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise HTTPException(422, f"Use at least {MIN_PASSWORD} characters.")
    put_value(db, "admin", {"hash": _ph.hash(password)})
    db.execute(delete(AuthSession))


def complete_setup(db: Session, token: str, password: str) -> None:
    if is_configured(db):
        raise HTTPException(409, "Setup is already complete.")
    path = _setup_token_path()
    if not path.exists() or not hmac.compare_digest(path.read_text().strip(), token.strip()):
        raise HTTPException(403, "That setup key is not correct.")
    set_password(db, password)
    path.unlink()


def verify_password(db: Session, password: str) -> bool:
    row = get_value(db, "admin")
    if not row:
        return False
    try:
        return _ph.verify(row["hash"], password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def check_rate_limit(db: Session, ip: str) -> None:
    since = utcnow() - timedelta(minutes=15)
    bad = select(func.count(LoginAttempt.id)).where(LoginAttempt.at > since, LoginAttempt.ok.is_(False))
    if (db.scalar(bad.where(LoginAttempt.ip == ip)) or 0) >= 5 or (db.scalar(bad) or 0) >= 30:
        raise HTTPException(429, "Too many failed attempts. Try again in 15 minutes.")


def record_attempt(db: Session, ip: str, ok: bool) -> None:
    db.add(LoginAttempt(ip=ip, ok=ok))
    db.execute(delete(LoginAttempt).where(LoginAttempt.at < utcnow() - timedelta(days=30)))


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(db: Session, ip: str, user_agent: str) -> str:
    token = secrets.token_urlsafe(32)
    db.add(AuthSession(token_hash=_hash(token), ip=ip, user_agent=user_agent[:256]))
    return token


def end_session(db: Session, token: str) -> None:
    db.execute(delete(AuthSession).where(AuthSession.token_hash == _hash(token)))


def valid_session(db: Session, token: str | None) -> bool:
    row = db.get(AuthSession, _hash(token)) if token else None
    if row is None:
        return False
    now, e = utcnow(), env()
    if now - row.last_seen_at > timedelta(minutes=e.session_idle_minutes) or now - row.created_at > timedelta(
        hours=e.session_absolute_hours
    ):
        db.delete(row)
        return False
    if now - row.last_seen_at > timedelta(minutes=1):
        row.last_seen_at = now
    return True


def client_ip(request: Request) -> str:
    # nginx overwrites X-Real-IP, and the API port is not published by compose.
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "")


def origin_ok(request: Request) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return True
    allowed = {o.strip() for o in env().allowed_origins.split(",") if o.strip()}
    host = request.headers.get("host", "")
    return origin in allowed or origin.split("://", 1)[-1] == host
