"""Entry points: ``python -m apply_app.service scheduler|browser``."""

import logging
import signal
import sys
import threading
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select, update

from . import runner, tasks
from .config import env
from .db import session
from .logs import log, setup_logging
from .models import LiveRun, Schedule, utcnow
from .queue import Worker
from .settings_store import get_settings

CATCH_UP = timedelta(minutes=60)


def fire(schedule_id: int) -> None:
    with session() as db:
        s = db.get(Schedule, schedule_id)
        if s and s.enabled:
            s.last_enqueued_at = utcnow()
            t = tasks.run_now(db, s.kind)
            log(__name__, logging.INFO, "schedule fired", schedule=s.name, queued=bool(t))


def sync_schedules(sched: BackgroundScheduler, known: dict[int, tuple]) -> None:
    """Follow edits made in the dashboard without a restart."""
    with session() as db:
        rows = {s.id: (s.time, s.days) for s in db.scalars(select(Schedule).where(Schedule.enabled))}
    for sid in known.keys() - rows.keys():
        sched.remove_job(str(sid))
        del known[sid]
    for sid, spec in rows.items():
        if known.get(sid) != spec:
            hour, minute = spec[0].split(":")
            trigger = CronTrigger(hour=int(hour), minute=int(minute), day_of_week=spec[1], timezone=env().timezone)
            sched.add_job(
                fire, trigger, [sid], id=str(sid), replace_existing=True, coalesce=True, misfire_grace_time=3600
            )
            known[sid] = spec


def catch_up() -> None:
    """Run what was due while the NAS was restarting, if it was recent."""
    now = datetime.now(ZoneInfo(env().timezone))
    with session() as db:
        due = []
        for s in db.scalars(select(Schedule).where(Schedule.enabled)):
            h, m = map(int, s.time.split(":"))
            slot = now.replace(hour=h, minute=m, second=0, microsecond=0)
            if (
                s.last_enqueued_at
                and now.strftime("%a").lower() in s.days
                and timedelta(0) <= now - slot < CATCH_UP
                and s.last_enqueued_at < slot
            ):
                due.append(s.id)
    for sid in due:
        fire(sid)


def _stop_on_signal() -> threading.Event:
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    return stop


def _run(workers: list[Worker], stop: threading.Event, each: float, tick) -> None:
    threads = [threading.Thread(target=w.run_forever, args=(stop,), name=f"worker-{i}") for i, w in enumerate(workers)]
    for t in threads:
        t.start()
    while not stop.wait(each):
        try:
            tick()
        except Exception:
            logging.getLogger(__name__).exception("service tick failed")
    log(__name__, logging.INFO, "stopping; letting current steps finish")
    for t in threads:
        t.join(timeout=50)


def scheduler_main() -> None:
    setup_logging("scheduler")
    stop = _stop_on_signal()
    tasks.seed_schedules()
    catch_up()
    sched, known = BackgroundScheduler(timezone=env().timezone), {}
    sync_schedules(sched, known)
    sched.start()
    workers = [Worker("general", tasks.HANDLERS) for _ in range(3)]
    for w in workers:
        w.on_failure = tasks.failed
    log(__name__, logging.INFO, "scheduler ready", schedules=len(known), timezone=env().timezone)
    _run(workers, stop, 15, lambda: sync_schedules(sched, known))
    sched.shutdown(wait=False)


def browser_main() -> None:
    setup_logging("browser")
    stop = _stop_on_signal()
    with session() as db:
        # Runs left open by a crash or power cut. Their tasks come back via the lease.
        db.execute(update(LiveRun).where(LiveRun.state != "ended").values(state="ended", ended_at=utcnow()))
        n = get_settings(db).limits.browser_concurrency
    workers = [Worker("browser", {"apply": runner.handle_apply}) for _ in range(n)]
    for w in workers:
        w.on_failure = runner.apply_failed
    log(__name__, logging.INFO, "browser worker ready", concurrency=n, live_submission=env().live_submission)
    _run(workers, stop, 30, lambda: None)


if __name__ == "__main__":
    {"scheduler": scheduler_main, "browser": browser_main}[sys.argv[1]]()
