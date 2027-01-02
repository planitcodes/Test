import json
import logging
import os
import stat
import threading
from datetime import timedelta

import pytest
from sqlalchemy import select

from apply_app import accounts, crypto, db, queue, tasks
from apply_app.applications import TransitionError, approve, can_move, prepare_batch, save_answers, set_status
from apply_app.config import env
from apply_app.logs import JsonFormatter, redact
from apply_app.models import Account, Application, ApplicationAnswer, Secret, Task, utcnow
from apply_app.settings_store import AppSettings, save_settings

# --- encryption ------------------------------------------------------------------------


def test_secret_roundtrip_and_no_plaintext_on_disk(s):
    sid = crypto.put_secret(s, "account_password", "hunter2-Correct!")
    s.commit()
    assert crypto.get_secret(s, sid) == "hunter2-Correct!"
    for p in env().db_path.parent.iterdir():
        assert b"hunter2" not in p.read_bytes()


def test_key_is_private_and_outside_the_data(s):
    crypto.put_secret(s, "x", "y")
    key = env().secrets_dir / "master.key"
    assert stat.S_IMODE(os.stat(key).st_mode) == 0o600
    assert env().data_dir not in key.parents


def test_ciphertext_cannot_be_moved_or_altered(s):
    a, b = crypto.put_secret(s, "account_password", "one"), crypto.put_secret(s, "account_password", "two")
    s.get(Secret, a).ciphertext = s.get(Secret, b).ciphertext
    with pytest.raises(crypto.DecryptionError):
        crypto.get_secret(s, a)


def test_same_value_encrypts_differently(s):
    a, b = crypto.put_secret(s, "k", "same"), crypto.put_secret(s, "k", "same")
    assert s.get(Secret, a).ciphertext != s.get(Secret, b).ciphertext


def test_sessions_are_encrypted_and_deletable():
    ref = crypto.save_storage_state({"cookies": [{"name": "sid", "value": "cookie-secret"}]})
    blob = (env().sessions_dir / f"{ref}.enc").read_bytes()
    assert b"cookie-secret" not in blob
    assert crypto.load_storage_state(ref)["cookies"][0]["value"] == "cookie-secret"
    crypto.delete_storage_state(ref)
    assert crypto.load_storage_state(ref) is None
    with pytest.raises(ValueError):
        crypto.load_storage_state("../../etc/passwd")


def test_key_rotation(s):
    sid, ref = crypto.put_secret(s, "k", "v"), crypto.save_storage_state({"a": 1})
    old = (env().secrets_dir / "master.key").read_bytes()
    assert crypto.rotate_master_key(s) == 2
    assert (env().secrets_dir / "master.key").read_bytes() != old
    assert crypto.get_secret(s, sid) == "v" and crypto.load_storage_state(ref) == {"a": 1}


def test_concurrent_first_start_makes_one_key():
    seen = []
    ts = [threading.Thread(target=lambda: seen.append(crypto._load_or_create_key())) for _ in range(12)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(set(seen)) == 1


def test_passwords_are_unique_and_varied():
    pws = {accounts.generate_password() for _ in range(200)}
    assert len(pws) == 200
    for p in pws:
        assert (
            len(p) == 20
            and any(c.islower() for c in p)
            and any(c.isupper() for c in p)
            and any(c.isdigit() for c in p)
            and any(not c.isalnum() for c in p)
        )


def test_deleting_an_account_deletes_its_secrets(s):
    a = Account(portal_key="k", employer="A", portal_url="u", ats="workday", username="me")
    accounts.set_password(s, a, "pw")
    a.session_ref = crypto.save_storage_state({})
    s.add(a)
    s.flush()
    sid, ref = a.password_ref, a.session_ref
    accounts.delete_account(s, a)
    s.flush()
    assert s.get(Secret, sid) is None and crypto.load_storage_state(ref) is None


# --- logging ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "password=Secret99",
        "Authorization: Bearer abc.def",
        "key sk-ant-abc123",
        "code: 483920",
        "mail me@example.com",
        "https://x.example/verify?token=abc",
        "call 415-555-0134",
    ],
)
def test_redaction(text):
    out = redact(text)
    for leak in ("Secret99", "abc.def", "abc123", "483920", "me@example.com", "token=abc", "555-0134"):
        assert leak not in out


def test_structured_fields_are_redacted():
    r = logging.LogRecord("x", 20, "", 0, "hi", None, None)
    r.fields = {"password": "p1", "nested": {"api_key": "k1", "ok": 1}}
    out = JsonFormatter("t").format(r)
    assert "p1" not in out and "k1" not in out and json.loads(out)["nested"]["ok"] == 1


# --- queue -----------------------------------------------------------------------------------


def add(kind="k", **kw):
    with db.session() as x:
        t = queue.enqueue(x, kind, **kw)
        return t.id if t else None


def get(tid):
    with db.session() as x:
        return x.get(Task, tid)


def test_dedupe_until_finished():
    first = add(dedupe_key="a")
    assert add(dedupe_key="a") is None
    queue.Worker("general", {"k": lambda t, e: {}}).run_once()
    assert get(first).status == "done" and add(dedupe_key="a")


def test_backoff_then_give_up():
    tid, failures = add(max_attempts=2), []

    def boom(t, e):
        raise queue.RetryLater("site down")

    w = queue.Worker("general", {"k": boom})
    w.on_failure = lambda t, err: failures.append(err)
    w.run_once()
    t = get(tid)
    assert t.status == "queued" and t.run_after > utcnow() + timedelta(seconds=15)
    assert not w.run_once()  # not due yet
    with db.session() as x:
        x.get(Task, tid).run_after = utcnow()
    w.run_once()
    assert get(tid).status == "failed" and len(failures) == 1


def test_backoff_grows():
    assert 24 <= queue.backoff(1) <= 36 and 96 <= queue.backoff(3) <= 144 and queue.backoff(30) <= 4320


def test_requeue_costs_no_attempt():
    tid = add(max_attempts=1)

    def later(t, e):
        raise queue.Requeue("shutting down")

    queue.Worker("general", {"k": later}).run_once()
    assert (get(tid).status, get(tid).attempts) == ("queued", 0)


def test_dead_worker_is_recovered():
    tid = add()
    assert queue.claim("general", "dead").id == tid
    assert queue.claim("general", "other") is None
    with db.session() as x:
        x.get(Task, tid).lease_until = utcnow() - timedelta(seconds=1)
    assert queue.claim("general", "other").attempts == 2
    assert queue.finish(tid, "dead", status="done") is False  # the late worker cannot overwrite


def test_one_task_is_never_claimed_twice():
    for _ in range(20):
        add()
    got, lock = [], threading.Lock()

    def grab(n):
        while t := queue.claim("general", f"w{n}"):
            with lock:
                got.append(t.id)

    ts = [threading.Thread(target=grab, args=(i,)) for i in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(got) == 20 == len(set(got))


# --- application states and approval -------------------------------------------------------------


def test_submitted_applications_never_go_back():
    assert (
        can_move("in_progress", "submitted")
        and can_move("submitted", "interview")
        and can_move("interview", "rejected")
    )
    for new in ("in_progress", "ready_for_review", "shortlisted", "failed", "discovered"):
        assert not can_move("submitted", new)
    assert not can_move("rejected", "submitted")


def ready(s, make_job, **answer):
    a = s.get(Application, make_job("/x", status="ready_for_review"))
    row = ApplicationAnswer(
        application_id=a.id,
        field_key="q",
        question="Are you bound by a non-compete?",
        field_type="radio",
        options=["Yes", "No"],
        required=True,
        status="needs_review",
        sensitivity="employment_restriction",
        **answer,
    )
    s.add(row)
    s.flush()
    s.refresh(a, ["answers"])
    return a, row


def test_approval_needs_every_answer(s, make_job):
    a, row = ready(s, make_job)
    with pytest.raises(ValueError, match="still need your answer"):
        approve(s, a)
    with pytest.raises(ValueError, match="listed options"):
        save_answers(s, a, [{"id": row.id, "value": "Maybe"}])
    save_answers(s, a, [{"id": row.id, "value": "No"}])
    approve(s, a)
    assert a.approved_fingerprint


def test_editing_after_approval_withdraws_it(s, make_job):
    a, row = ready(s, make_job)
    save_answers(s, a, [{"id": row.id, "value": "No"}])
    approve(s, a)
    save_answers(s, a, [{"id": row.id, "value": "Yes"}])
    assert a.approved_at is None and a.approved_fingerprint == ""


def test_only_ready_applications_can_be_approved(s, make_job):
    a = s.get(Application, make_job("/y"))
    with pytest.raises(ValueError):
        approve(s, a)
    with pytest.raises(TransitionError):
        set_status(s, a, "interview")


def test_batch_respects_mode_limit_and_eligibility(s, make_job):
    for i in range(5):
        make_job(f"/j{i}")
    cfg = AppSettings(mode="discovery")
    save_settings(s, cfg)
    assert prepare_batch(s)["queued"] == 0
    cfg.mode, cfg.limits.daily_applications = "assisted", 3
    save_settings(s, cfg)
    assert prepare_batch(s)["queued"] == 3
    assert prepare_batch(s)["queued"] == 0
    assert all(t.payload["submit"] is False for t in s.scalars(select(Task)))


def test_defaults_are_cautious():
    cfg = AppSettings()
    assert (
        cfg.mode == "assisted" and cfg.approval.auto_submit_categories == [] and not cfg.approval.allow_account_creation
    )
    assert env().live_submission is False


# --- schedules and backups ---------------------------------------------------------------------------


def test_schedules_fire_and_follow_edits(s):
    from apscheduler.schedulers.background import BackgroundScheduler

    from apply_app import service
    from apply_app.models import Schedule

    tasks.seed_schedules()
    tasks.seed_schedules()
    rows = list(s.scalars(select(Schedule)))
    assert len(rows) == len(tasks.DEFAULT_SCHEDULES)
    sched, known = BackgroundScheduler(timezone="America/Los_Angeles"), {}
    service.sync_schedules(sched, known)
    sched.start(paused=True)
    job = sched.get_job(str(rows[0].id))
    assert (job.next_run_time.hour, str(job.next_run_time.tzinfo)) == (7, "America/Los_Angeles")
    rows[0].time, rows[1].enabled = "09:30", False
    s.commit()
    service.sync_schedules(sched, known)
    assert sched.get_job(str(rows[0].id)).next_run_time.hour == 9 and sched.get_job(str(rows[1].id)) is None
    service.fire(rows[0].id)
    assert s.scalar(select(Task).where(Task.kind == rows[0].kind))
    sched.shutdown()


def test_backup_is_restorable_and_pruned(s):
    import sqlite3

    crypto.put_secret(s, "k", "v", "sid")
    cfg = AppSettings()
    cfg.security.backup_retention = 2
    save_settings(s, cfg)
    s.commit()
    for i in range(3):
        (env().backups_dir / f"apply-2020010{i}-000000.sqlite3").write_bytes(b"")
    name = tasks.backup()["file"]
    left = sorted(p.name for p in env().backups_dir.iterdir())
    assert len(left) == 2 and name in left
    assert sqlite3.connect(env().backups_dir / name).execute("select count(*) from secrets").fetchone()[0] == 1


def test_daily_summary(s, make_job):
    make_job("/r", status="ready_for_review")
    assert tasks.summary(None, None)["waiting"] == 1
