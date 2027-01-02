"""Application state, approval and the rules for starting a run."""

import hashlib
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .audit import audit
from .config import env
from .models import Application, ApplicationAnswer, ApplicationEvent, AppStatus, Job, SubmitState, Task, utcnow
from .notify import notify
from .qa import remember
from .queue import ACTIVE, enqueue
from .settings_store import AppSettings, get_settings

S = AppStatus
_PREP = {
    S.DISCOVERED,
    S.SHORTLISTED,
    S.ACCOUNT_REQUIRED,
    S.VERIFICATION_PENDING,
    S.IN_PROGRESS,
    S.MANUAL,
    S.READY,
    S.FAILED,
}
_POST = {S.SUBMITTED, S.INTERVIEW, S.REJECTED, S.OFFER, S.WITHDRAWN}


class TransitionError(ValueError):
    pass


def can_move(old: str, new: str) -> bool:
    """Preparation states mix freely; once submitted, an application never returns to them."""
    if old in _PREP:
        return new in _PREP or new in (S.SUBMITTED, S.WITHDRAWN)
    return new in _POST and not (new == S.SUBMITTED and old != S.SUBMITTED)


def set_status(db: Session, a: Application, new: str, reason: str = "") -> None:
    if not can_move(a.status, new):
        raise TransitionError(f"cannot move an application from {a.status} to {new}")
    if a.status != new or a.status_reason != reason:
        db.add(ApplicationEvent(application_id=a.id, kind="status", message=f"{new}{': ' + reason if reason else ''}"))
    a.status, a.status_reason = new, reason
    now = utcnow()
    if new == S.INTERVIEW:
        a.interview_at = a.interview_at or now
    elif new == S.REJECTED:
        a.rejected_at = a.rejected_at or now
    db.flush()


def manual_status(db: Session, a: Application, new: str) -> None:
    """The user may also correct the tracker for applications made elsewhere."""
    if new == S.SUBMITTED and a.status in _PREP:
        mark_submitted(db, a, "Marked as submitted by you")
    elif a.status in _POST and new in _POST - {S.SUBMITTED} or a.status in _PREP and new == S.WITHDRAWN:
        set_status(db, a, new, "Set by you")
    elif a.status == S.WITHDRAWN and a.submit_state == SubmitState.NONE and new == S.DISCOVERED:
        a.status, a.status_reason = S.DISCOVERED, ""
    else:
        raise TransitionError(f"cannot change {a.status} to {new}")


def mark_submitted(db: Session, a: Application, how: str, number: str = "") -> None:
    a.submit_state, a.submitted_at = SubmitState.CONFIRMED, a.submitted_at or utcnow()
    a.submit_started_at = a.submit_started_at or a.submitted_at
    a.confirmation = number or a.confirmation
    if a.status in _PREP:
        set_status(db, a, S.SUBMITTED, how)
    audit(db, "application.submitted", f"application:{a.id}", how=how)


def email_update(db: Session, a: Application, kind: str, subject: str, at: datetime) -> None:
    db.add(ApplicationEvent(application_id=a.id, kind="email", message=f"{kind}: {subject}"))
    where = f"{a.job.company}: {a.job.title}"
    link = f"/tracker?id={a.id}"
    if (
        kind == "confirmation"
        and a.submit_state == SubmitState.SUBMITTING
        and a.submit_started_at
        and at >= a.submit_started_at - timedelta(minutes=1)
    ):
        mark_submitted(db, a, "Confirmed by email")
    elif kind == "interview" and a.status in (S.SUBMITTED, S.INTERVIEW):
        a.interview_at = a.interview_at or at
        set_status(db, a, S.INTERVIEW, subject)
        notify(db, "Interview invitation", where, "action", link)
    elif kind == "offer" and a.status in (S.SUBMITTED, S.INTERVIEW):
        # Too important to infer from wording alone.
        notify(db, "This looks like an offer", f"{where}\nSet the status yourself if it is.", "action", link)
    elif kind == "rejection" and a.status in (S.SUBMITTED, S.INTERVIEW):
        a.rejected_at = a.rejected_at or at
        set_status(db, a, S.REJECTED, subject)
        notify(db, "Application declined", where, "info", link)


# --- approval ---------------------------------------------------------------------


def fingerprint(a: Application) -> str:
    """Identifies exactly what the user approved."""
    answers = sorted((x.field_key, x.value) for x in a.answers if x.value)
    return hashlib.sha256(json.dumps([answers, a.resume_id, a.cover_letter]).encode()).hexdigest()


def open_questions(a: Application) -> list[ApplicationAnswer]:
    return [x for x in a.answers if x.status == "needs_review"]


class NotReady(ValueError):
    pass


def save_answers(db: Session, a: Application, edits: list[dict]) -> None:
    """Record the user's answers. Each edit: id, value, remember."""
    by_id = {x.id: x for x in a.answers}
    for e in edits:
        x = by_id.get(e["id"])
        if x is None:
            raise NotReady("That question belongs to another application.")
        value = e["value"].strip()
        if x.options and value:
            parts = value.split("; ") if x.field_type == "checkboxes" else [value]
            if any(v not in x.options for v in parts):
                raise NotReady(f"Choose one of the listed options for: {x.question}")
        if value != x.value:
            x.source = "user"
        x.value = value
        x.status = "approved" if value else ("needs_review" if x.required else "skipped")
        if e.get("remember") and value and x.field_type not in ("file", "checkbox"):
            remember(db, x.question, value, a.job.company)
    a.approved_at, a.approved_fingerprint = None, ""
    db.flush()


def approve(db: Session, a: Application) -> None:
    if a.status != S.READY:
        raise NotReady("Only an application that is ready for review can be approved.")
    if left := open_questions(a):
        raise NotReady(f"{len(left)} question(s) still need your answer, starting with: {left[0].question}")
    if a.cover_letter and not a.cover_letter_approved:
        raise NotReady("Approve or clear the cover letter first.")
    for x in a.answers:
        if x.status == "auto":
            x.status = "approved"
    a.approved_at, a.approved_fingerprint = utcnow(), fingerprint(a)
    audit(db, "application.approved", f"application:{a.id}", actor="user")


# --- starting runs -----------------------------------------------------------------


def day_start() -> datetime:
    return datetime.now(ZoneInfo(env().timezone)).replace(hour=0, minute=0, second=0, microsecond=0)


def prepared_today(db: Session) -> int:
    return db.scalar(select(func.count(Application.id)).where(Application.prepared_at >= day_start())) or 0


def submitted_today(db: Session) -> int:
    """Counts attempts as well, so an unconfirmed click still uses the allowance."""
    return db.scalar(select(func.count(Application.id)).where(Application.submit_started_at >= day_start())) or 0


def duplicate_of(db: Session, a: Application) -> Application | None:
    """Another application for the same role that was, or may have been, submitted."""
    return db.scalar(
        select(Application)
        .join(Job)
        .where(
            Application.id != a.id,
            Application.submit_state != SubmitState.NONE,
            or_(Job.fingerprint == a.job.fingerprint, Job.canonical_url == a.job.canonical_url),
        )
        .limit(1)
    )


def start_run(db: Session, a: Application, interactive: bool, submit: bool = False, **payload) -> Task | None:
    if a.status in _POST:
        raise NotReady(f"This application is already {a.status}.")
    return enqueue(
        db,
        "apply",
        {"application_id": a.id, "interactive": interactive, "submit": submit, **payload},
        queue="browser",
        dedupe_key=f"apply:{a.id}",
        priority=1 if interactive else 5,
    )


def prepare_batch(db: Session) -> dict:
    """The scheduled "prepare eligible applications" step."""
    settings = get_settings(db)
    if settings.mode == "discovery":
        return {"queued": 0, "note": "Discovery only mode: applications are not opened"}
    pending = db.scalar(select(func.count(Task.id)).where(Task.kind == "apply", Task.status.in_(ACTIVE))) or 0
    room = settings.limits.daily_applications - prepared_today(db) - pending
    if room <= 0:
        return {"queued": 0, "note": "Daily application limit reached"}
    rows = db.scalars(
        select(Application)
        .join(Job)
        .where(
            Application.status == S.SHORTLISTED,
            Application.skipped.is_(False),
            Application.submit_state == SubmitState.NONE,
            Job.decision == "eligible",
            Job.closed.is_(False),
        )
        .order_by(Job.score.desc(), Job.posted_at.desc())
        .limit(room)
    )
    queued = sum(1 for a in rows if start_run(db, a, interactive=False))
    return {"queued": queued}


def may_auto_submit(a: Application, s: AppSettings) -> str:
    """'' when automatic submission is allowed, else the reason it is not."""
    if s.mode != "automatic":
        return "Waiting for your approval"
    if a.job.category not in s.approval.auto_submit_categories:
        return f"Automatic submission is not enabled for {a.job.category or 'uncategorized jobs'}"
    if a.job.decision != "eligible":
        return "The score is below the automatic threshold"
    if left := open_questions(a):
        return "1 answer needs your review" if len(left) == 1 else f"{len(left)} answers need your review"
    if a.cover_letter and not a.cover_letter_approved:
        return "The cover letter needs your review"
    if a.validation_errors:
        return "The form reported errors"
    return ""
