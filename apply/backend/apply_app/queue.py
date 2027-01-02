"""Persistent task queue on SQLite.

A worker claims a row under a lease and renews it while it works. If the worker
dies, the lease lapses and another worker picks the task up. Failures back off
exponentially. Handlers are therefore at-least-once; the submit step guards
itself separately (see runner.py).
"""

import logging
import os
import random
import socket
import threading
import time
from collections.abc import Callable
from datetime import timedelta

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.orm import Session

from .db import session
from .logs import log, redact
from .models import Task, utcnow

LEASE = timedelta(seconds=90)
ACTIVE = ("queued", "running")


class RetryLater(Exception):
    """Transient failure: back off and try again."""

    def __init__(self, msg: str, delay: float | None = None):
        super().__init__(msg)
        self.delay = delay


class Requeue(Exception):
    """Not a failure (shutdown, pacing): put it back without using an attempt."""

    def __init__(self, msg: str, delay: float = 0):
        super().__init__(msg)
        self.delay = delay


class PermanentError(Exception):
    """Retrying cannot help."""


def enqueue(
    db: Session,
    kind: str,
    payload: dict | None = None,
    queue: str = "general",
    dedupe_key: str = "",
    priority: int = 5,
    max_attempts: int = 4,
    delay: float = 0,
) -> Task | None:
    """Add a task. Returns None when one with the same dedupe_key is already active."""
    if dedupe_key and db.scalar(select(Task.id).where(Task.dedupe_key == dedupe_key, Task.status.in_(ACTIVE)).limit(1)):
        return None
    t = Task(
        queue=queue,
        kind=kind,
        payload=payload or {},
        dedupe_key=dedupe_key,
        priority=priority,
        max_attempts=max_attempts,
        run_after=utcnow() + timedelta(seconds=delay),
    )
    db.add(t)
    db.flush()
    return t


def claim(queue: str, owner: str) -> Task | None:
    now = utcnow()
    with session() as db:
        # IMMEDIATE takes the write lock first, so two workers cannot pick one row.
        db.execute(text("BEGIN IMMEDIATE"))
        ready = or_(
            (Task.status == "queued") & (Task.run_after <= now),
            (Task.status == "running") & (Task.lease_until < now),
        )
        t = db.scalar(
            select(Task).where(Task.queue == queue, ready).order_by(Task.priority, Task.run_after, Task.id).limit(1)
        )
        if t is None:
            return None
        if t.status == "running":
            log(__name__, logging.WARNING, "recovering task from a dead worker", task=t.id, kind=t.kind)
            if t.attempts >= t.max_attempts:
                t.status, t.finished_at, t.error = "failed", now, "the worker died repeatedly while running this"
                return None
        t.status, t.lease_owner, t.lease_until = "running", owner, now + LEASE
        t.attempts += 1
        t.started_at = now
        return t


def backoff(attempt: int) -> float:
    """30s, 60s, 120s ... capped at an hour, with jitter."""
    return min(3600, 30 * 2 ** (attempt - 1)) * random.uniform(0.8, 1.2)


def finish(task_id: int, owner: str, **values) -> bool:
    """Write the outcome only if this worker still holds the lease."""
    with session() as db:
        r = db.execute(
            update(Task)
            .where(Task.id == task_id, Task.lease_owner == owner, Task.status == "running")
            .values(lease_owner="", lease_until=None, **values)
        )
        return r.rowcount == 1


def active_count(db: Session, kind: str) -> int:
    return db.scalar(select(func.count(Task.id)).where(Task.kind == kind, Task.status.in_(ACTIVE))) or 0


class Worker:
    def __init__(self, queue: str, handlers: dict[str, Callable[[Task, threading.Event], dict | None]]):
        self.queue, self.handlers = queue, handlers
        self.owner = f"{socket.gethostname()}:{os.getpid()}:{threading.get_ident()}:{random.randrange(1 << 30)}"
        self.on_failure: Callable[[Task, str], None] = lambda task, error: None

    def run_forever(self, stop: threading.Event, poll: float = 1.0) -> None:
        while not stop.is_set():
            try:
                worked = self.run_once(stop)
            except Exception:
                logging.getLogger(__name__).exception("worker loop error")
                worked = False
            if not worked:
                stop.wait(poll)

    def run_once(self, stop: threading.Event | None = None) -> bool:
        stop = stop or threading.Event()
        task = claim(self.queue, f"{self.owner}:{time.monotonic_ns()}")
        if task is None:
            return False
        owner = task.lease_owner
        done = threading.Event()
        beat = threading.Thread(target=self._heartbeat, args=(task.id, owner, done), daemon=True)
        beat.start()
        now = utcnow
        try:
            result = self.handlers[task.kind](task, stop)
            finish(task.id, owner, status="done", finished_at=now(), result=result or {}, error="")
        except Requeue as e:
            finish(
                task.id, owner, status="queued", attempts=task.attempts - 1, error=str(e),
                run_after=now() + timedelta(seconds=e.delay),
            )  # fmt: skip
        except PermanentError as e:
            self._fail(task, owner, str(e))
        except Exception as e:
            error = redact(f"{type(e).__name__}: {e}")[:2000]
            log(
                __name__, logging.ERROR, "task failed", task=task.id, kind=task.kind, attempt=task.attempts, error=error
            )
            if not isinstance(e, RetryLater):
                logging.getLogger(__name__).error("unexpected task error", exc_info=e)
            if task.attempts >= task.max_attempts:
                self._fail(task, owner, error)
            else:
                delay = e.delay if isinstance(e, RetryLater) and e.delay is not None else backoff(task.attempts)
                finish(task.id, owner, status="queued", error=error, run_after=now() + timedelta(seconds=delay))
        finally:
            done.set()
            beat.join(timeout=5)
        return True

    def _fail(self, task: Task, owner: str, error: str) -> None:
        if finish(task.id, owner, status="failed", finished_at=utcnow(), error=redact(error)):
            self.on_failure(task, redact(error))

    def _heartbeat(self, task_id: int, owner: str, done: threading.Event) -> None:
        while not done.wait(LEASE.total_seconds() / 3):
            with session() as db:
                db.execute(
                    update(Task)
                    .where(Task.id == task_id, Task.lease_owner == owner)
                    .values(lease_until=utcnow() + LEASE)
                )
