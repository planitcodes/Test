"""Handlers for the general queue, and the scheduled jobs that feed it."""

import logging
import sqlite3
import threading
from datetime import timedelta

from sqlalchemy import delete, func, select

from . import gmail
from .applications import S, day_start, prepare_batch
from .config import env
from .db import session
from .discovery.service import discover_company
from .logs import log
from .models import Application, ApplicationEvent, AuthSession, Company, Job, Notification, Schedule, Task, utcnow
from .notify import notify
from .queue import RetryLater, enqueue
from .scoring import score_job
from .settings_store import get_settings


def discover_all(task: Task, stop: threading.Event) -> dict:
    with session() as db:
        rows = list(db.scalars(select(Company).where(Company.enabled).order_by(Company.priority, Company.name)))
        n = sum(
            1
            for c in rows
            if enqueue(
                db, "discover_company", {"company_id": c.id}, dedupe_key=f"discover:{c.id}", priority=c.priority + 2
            )
        )
        return {"companies": n}


def discover_one(task: Task, stop: threading.Event) -> dict:
    with session() as db:
        c = db.get(Company, task.payload["company_id"])
        if c is None:
            return {}
        run = discover_company(db, c)
        if run.new:
            enqueue(db, "score", dedupe_key="score", delay=5)
        return {"found": run.found, "new": run.new, "duplicates": run.duplicates, "filtered": run.filtered}


def score(task: Task, stop: threading.Event) -> dict:
    n = 0
    with session() as db:
        ids = list(
            db.scalars(
                select(Job.id).where(Job.scored_at.is_(None), Job.closed.is_(False)).order_by(Job.posted_at.desc())
            )
        )
    for jid in ids:
        if stop.is_set():
            raise RetryLater("shutting down", delay=5)
        with session() as db:
            if job := db.get(Job, jid):
                score_job(db, job)
                n += 1
    return {"scored": n}


def prepare(task: Task, stop: threading.Event) -> dict:
    with session() as db:
        return prepare_batch(db)


def gmail_sync(task: Task, stop: threading.Event) -> dict:
    with session() as db:
        if not gmail.is_connected(db):
            return {"note": "Gmail is not connected"}
        try:
            return gmail.sync(db)
        except gmail.NotConnected as e:
            notify(db, "Gmail needs to be reconnected", str(e), "action", "/settings?tab=gmail")
            return {"note": str(e)}


def summary(task: Task, stop: threading.Event) -> dict:
    with session() as db:
        since = day_start()
        count = lambda q: db.scalar(q) or 0  # noqa: E731
        facts = {
            "found": count(select(func.count(Job.id)).where(Job.discovered_at >= since)),
            "shortlisted": count(select(func.count(Job.id)).where(Job.scored_at >= since, Job.decision == "eligible")),
            "submitted": count(select(func.count(Application.id)).where(Application.submitted_at >= since)),
            "waiting": count(
                select(func.count(Application.id)).where(
                    Application.status.in_([S.READY, S.MANUAL, S.ACCOUNT_REQUIRED, S.VERIFICATION_PENDING]),
                    Application.skipped.is_(False),
                )
            ),
            "interviews": count(select(func.count(Application.id)).where(Application.interview_at >= since)),
            "declined": count(select(func.count(Application.id)).where(Application.rejected_at >= since)),
            "failed": count(
                select(func.count(Application.id)).where(
                    Application.status == S.FAILED, Application.updated_at >= since
                )
            ),
        }
        notify(
            db, "Daily summary",
            "{found} jobs found, {shortlisted} shortlisted, {submitted} submitted. {waiting} waiting for you. "
            "{interviews} interview invitations, {declined} declined, {failed} failed.".format(**facts),
            "info", "/",
        )  # fmt: skip
        return facts


def backup(task: Task | None = None, stop: threading.Event | None = None) -> dict:
    """Consistent online copy. Contains encrypted secrets, never the key."""
    out = env().backups_dir / f"apply-{utcnow():%Y%m%d-%H%M%S}.sqlite3"
    src, dst = sqlite3.connect(env().db_path), sqlite3.connect(out)
    try:
        src.backup(dst)
        ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        src.close()
        dst.close()
    if ok != "ok":
        out.unlink()
        raise RuntimeError(f"backup failed its integrity check: {ok}")
    with session() as db:
        keep = get_settings(db).security.backup_retention
    for old in sorted(env().backups_dir.glob("apply-*.sqlite3"))[:-keep]:
        old.unlink()
    cleanup()
    return {"file": out.name, "bytes": out.stat().st_size}


def cleanup() -> None:
    now = utcnow()
    with session() as db:
        days = get_settings(db).browser.screenshot_retention_days
        db.execute(
            delete(Task).where(
                Task.status.in_(["done", "cancelled", "failed"]), Task.finished_at < now - timedelta(days=30)
            )
        )
        db.execute(delete(Notification).where(Notification.read, Notification.at < now - timedelta(days=60)))
        db.execute(
            delete(AuthSession).where(AuthSession.last_seen_at < now - timedelta(hours=env().session_absolute_hours))
        )
        old = now - timedelta(days=days)
        for e in db.scalars(
            select(ApplicationEvent).where(ApplicationEvent.screenshot != "", ApplicationEvent.at < old)
        ):
            (env().screenshots_dir / e.screenshot).unlink(missing_ok=True)
            e.screenshot = ""


HANDLERS = {
    "discover": discover_all,
    "discover_company": discover_one,
    "score": score,
    "prepare": prepare,
    "gmail_sync": gmail_sync,
    "summary": summary,
    "backup": backup,
}
# What a schedule or the "Run now" button may start.
RUNNABLE = {
    "discover": "Discover new postings",
    "score": "Score and shortlist",
    "prepare": "Prepare eligible applications",
    "gmail_sync": "Check Gmail for updates",
    "summary": "Daily summary",
    "backup": "Back up the database",
}

DEFAULT_SCHEDULES = [
    ("Morning discovery", "discover", "07:00"),
    ("Score and shortlist", "score", "07:15"),
    ("Prepare applications", "prepare", "07:30"),
    ("Morning email check", "gmail_sync", "08:00"),
    ("Midday discovery", "discover", "12:00"),
    ("Midday email check", "gmail_sync", "13:00"),
    ("Evening applications", "prepare", "18:00"),
    ("Evening email check", "gmail_sync", "20:45"),
    ("Daily summary", "summary", "21:00"),
    ("Nightly backup", "backup", "02:30"),
]


def seed_schedules() -> None:
    with session() as db:
        if not db.scalar(select(func.count(Schedule.id))):
            db.add_all(Schedule(name=n, kind=k, time=t) for n, k, t in DEFAULT_SCHEDULES)


def run_now(db, kind: str) -> Task | None:
    return enqueue(db, kind, dedupe_key=kind, priority=2)


def failed(task: Task, error: str) -> None:
    with session() as db:
        name = ""
        if task.kind == "discover_company" and (c := db.get(Company, task.payload["company_id"])):
            name = f" ({c.name})"
        notify(db, f"{RUNNABLE.get(task.kind, 'Discovery')} failed{name}", error[:500], "error", "/activity")
    log(__name__, logging.ERROR, "task gave up", kind=task.kind, error=error)
