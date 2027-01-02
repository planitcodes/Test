import threading

from sqlalchemy import select

from apply_app import db, queue, runner
from apply_app.applications import approve, save_answers, start_run
from apply_app.models import Account, Application, Task, utcnow


def go(app_id: int, interactive=False, stop=None, **payload) -> Task:
    """Queue a run and work it once, exactly as the browser service does."""
    with db.session() as s:
        t = start_run(s, s.get(Application, app_id), interactive=interactive, **payload)
        tid = t.id
    return work(tid, stop)


def work(tid: int, stop=None) -> Task:
    with db.session() as s:
        s.get(Task, tid).run_after = utcnow()
    w = queue.Worker("browser", {"apply": runner.handle_apply})
    w.on_failure = runner.apply_failed
    w.run_once(stop or threading.Event())
    with db.session() as s:
        return s.get(Task, tid)


class Snapshot:
    def __init__(self, app_id: int):
        with db.session() as s:
            a = s.get(Application, app_id)
            self.status, self.reason, self.submit_state, self.confirmation = (
                a.status,
                a.status_reason,
                a.submit_state,
                a.confirmation,
            )
            self.ats, self.errors = a.ats, a.validation_errors
            self.answers = {x.question: (x.value, x.source, x.status) for x in a.answers}
            self.ids = {x.question: x.id for x in a.answers}
            self.open = [x.question for x in a.answers if x.status == "needs_review"]
            self.shots = [e.screenshot for e in a.events if e.screenshot]
            self.resume = a.resume.name if a.resume else None


def answer(app_id: int, values: dict[str, str], remember=False) -> None:
    ids = Snapshot(app_id).ids
    with db.session() as s:
        save_answers(
            s, s.get(Application, app_id), [{"id": ids[q], "value": v, "remember": remember} for q, v in values.items()]
        )


def approve_and_submit(app_id: int, **kw) -> Task:
    with db.session() as s:
        approve(s, s.get(Application, app_id))
    return go(app_id, submit=True, **kw)


def account() -> Account | None:
    with db.session() as s:
        return s.scalar(select(Account))
