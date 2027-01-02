"""Live browser, queue, schedules, notifications, logs and backups."""

import json
import re
from collections import deque
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ..audit import audit
from ..config import env
from ..crypto import vnc_password
from ..db import get_db
from ..models import AuditLog, LiveRun, Notification, Schedule, Task, utcnow
from ..tasks import RUNNABLE, run_now
from .career import must

router = APIRouter(prefix="/api")

# --- live browser -----------------------------------------------------------------


@router.get("/live")
def live(db: Session = Depends(get_db)):
    rows = db.scalars(select(LiveRun).where(LiveRun.state != "ended").order_by(LiveRun.id.desc()))
    now = utcnow()
    return [
        {
            "id": r.id, "application_id": r.application_id, "company": r.application.job.company, "title": r.application.job.title,
            "state": r.state, "reason": r.reason, "step": r.step, "command": r.command, "started_at": r.started_at,
            "stale": (now - r.heartbeat_at).total_seconds() > 90,
        }
        for r in rows
    ]  # fmt: skip


class Command(BaseModel):
    command: Literal["pause", "resume", "stop"]


@router.post("/live/{rid}/command")
def command(rid: int, body: Command, db: Session = Depends(get_db)):
    r = must(db, LiveRun, rid)
    if r.state == "ended":
        raise HTTPException(409, "This run has already ended.")
    r.command = body.command
    audit(db, f"browser.{body.command}", f"application:{r.application_id}", actor="user")
    return {"ok": True}


@router.post("/live/ticket")
def ticket():
    """The VNC password, for the signed-in dashboard only. The socket itself also checks the session."""
    return {"password": vnc_password()}


@router.get("/screenshots/{name}")
def screenshot(name: str):
    path = env().screenshots_dir / name
    if not re.fullmatch(r"\d+-[0-9a-f]{32}\.png", name) or not path.is_file():
        raise HTTPException(404, "Not found.")
    return FileResponse(path, media_type="image/png")


# --- queue and schedules ---------------------------------------------------------------


@router.get("/tasks")
def tasks(limit: int = Query(60, le=300), db: Session = Depends(get_db)):
    keys = (
        "id",
        "kind",
        "status",
        "attempts",
        "max_attempts",
        "payload",
        "error",
        "result",
        "created_at",
        "started_at",
        "finished_at",
        "run_after",
    )
    active = (Task.status.in_(["queued", "running"])).desc()
    return [
        {k: getattr(t, k) for k in keys} for t in db.scalars(select(Task).order_by(active, Task.id.desc()).limit(limit))
    ]


@router.post("/tasks/{tid}/cancel")
def cancel(tid: int, db: Session = Depends(get_db)):
    r = db.execute(
        update(Task).where(Task.id == tid, Task.status == "queued").values(status="cancelled", finished_at=utcnow())
    )
    if not r.rowcount:
        raise HTTPException(
            409, "Only a waiting task can be cancelled. Stop a running application from the live browser."
        )
    return {"ok": True}


@router.post("/run/{kind}")
def run(kind: str, db: Session = Depends(get_db)):
    if kind not in RUNNABLE:
        raise HTTPException(404, "Not found.")
    return {"queued": run_now(db, kind) is not None}


class ScheduleBody(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    kind: str
    time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    days: str = "mon,tue,wed,thu,fri,sat,sun"
    enabled: bool = True

    @field_validator("kind")
    @classmethod
    def _kind(cls, v):
        if v not in RUNNABLE:
            raise ValueError("unknown task")
        return v

    @field_validator("days")
    @classmethod
    def _days(cls, v):
        days = v.split(",")
        if not days or any(d not in ("mon", "tue", "wed", "thu", "fri", "sat", "sun") for d in days):
            raise ValueError("choose at least one day")
        return v


def _sched(s: Schedule) -> dict:
    return {k: getattr(s, k) for k in ("id", "name", "kind", "time", "days", "enabled", "last_enqueued_at")}


@router.get("/schedules")
def schedules(db: Session = Depends(get_db)):
    return {
        "timezone": env().timezone,
        "kinds": RUNNABLE,
        "items": [_sched(s) for s in db.scalars(select(Schedule).order_by(Schedule.time))],
    }


@router.post("/schedules")
def add_schedule(body: ScheduleBody, db: Session = Depends(get_db)):
    s = Schedule(**body.model_dump())
    db.add(s)
    db.flush()
    return _sched(s)


@router.put("/schedules/{sid}")
def edit_schedule(sid: int, body: ScheduleBody, db: Session = Depends(get_db)):
    s = must(db, Schedule, sid)
    for k, v in body.model_dump().items():
        setattr(s, k, v)
    return _sched(s)


@router.delete("/schedules/{sid}")
def remove_schedule(sid: int, db: Session = Depends(get_db)):
    db.delete(must(db, Schedule, sid))
    return {"ok": True}


# --- notifications, audit, logs, backups -----------------------------------------------------


@router.get("/notifications")
def notifications(limit: int = Query(40, le=200), db: Session = Depends(get_db)):
    unread = db.scalar(select(func.count(Notification.id)).where(Notification.read.is_(False)))
    rows = db.scalars(select(Notification).order_by(Notification.id.desc()).limit(limit))
    return {
        "unread": unread,
        "items": [{k: getattr(n, k) for k in ("id", "at", "level", "title", "body", "link", "read")} for n in rows],
    }


@router.post("/notifications/read")
def mark_read(db: Session = Depends(get_db)):
    db.execute(update(Notification).values(read=True))
    return {"ok": True}


@router.get("/audit")
def audit_log(limit: int = Query(100, le=500), db: Session = Depends(get_db)):
    return [
        {k: getattr(x, k) for k in ("id", "at", "actor", "action", "target", "detail", "ip")}
        for x in db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit))
    ]


@router.get("/logs")
def logs(
    service: Literal["api", "scheduler", "browser"] = "browser",
    level: Literal["ALL", "WARNING", "ERROR"] = "ALL",
    limit: int = Query(200, le=1000),
):
    path = env().logs_dir / f"{service}.jsonl"
    if not path.exists():
        return []
    keep = {"ALL": None, "WARNING": {"WARNING", "ERROR", "CRITICAL"}, "ERROR": {"ERROR", "CRITICAL"}}[level]
    out: deque = deque(maxlen=limit)
    with path.open() as f:
        for line in f:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if keep is None or row.get("level") in keep:
                out.append(row)
    return list(reversed(out))


@router.get("/backups")
def backups():
    return [
        {"name": p.name, "bytes": p.stat().st_size}
        for p in sorted(env().backups_dir.glob("apply-*.sqlite3"), reverse=True)
    ]
