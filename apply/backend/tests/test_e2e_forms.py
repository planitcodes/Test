"""Greenhouse- and Lever-style applications in a real browser."""

import threading
import time

import pytest
from sqlalchemy import select

from apply_app import ai, db
from apply_app.applications import NotReady
from apply_app.config import env
from apply_app.models import AnswerMemory, Application, LiveRun, Notification
from apply_app.settings_store import AppSettings, save_settings
from tests.e2e_helpers import Snapshot, answer, approve_and_submit, go

pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("profile", "resumes")]
GH = "/greenhouse/acme/jobs/101"


def settings(**kw):
    cfg = AppSettings(**kw)
    cfg.limits.seconds_between_applications = 0
    with db.session() as s:
        save_settings(s, cfg)
    return cfg


@pytest.fixture(autouse=True)
def fast():
    settings()


def test_assisted_mode_fills_everything_and_stops(portal, make_job):
    i = make_job(GH)
    assert go(i).status == "done"
    a = Snapshot(i)
    assert a.status == "ready_for_review" and a.ats == "greenhouse" and a.resume == "MSL"
    assert portal.submissions == []
    assert a.answers["First Name"] == ("Jordan", "profile", "auto")
    assert a.answers["Are you legally authorized to work in the United States?"][0] == "Yes"
    assert a.answers["Will you now or in the future require sponsorship for employment visa status?"][0] == "No"
    assert a.answers["Gender"][2] == "skipped"
    assert not any("blank" in q for q in a.answers)  # the trap field
    assert a.open == [] and a.shots and (env().screenshots_dir / a.shots[-1]).stat().st_size > 10_000


def test_approval_submits_exactly_what_was_reviewed(portal, make_job):
    i = make_job(GH)
    go(i)
    approve_and_submit(i)
    a = Snapshot(i)
    assert (a.status, a.submit_state, a.confirmation) == ("submitted", "confirmed", "GH-20417")
    sub = portal.submissions[0]
    assert len(portal.submissions) == 1
    assert (sub["first_name"], sub["email"], sub["resume"], sub["question_2"], sub["question_3"]) == (
        "Jordan",
        "jordan.rivera@example.com",
        "msl.docx",
        "Yes",
        "No",
    )
    assert sub["website_hp"] == "" and sub["gender"] == ""


def test_submitted_application_cannot_run_again(portal, make_job):
    i = make_job(GH)
    go(i)
    approve_and_submit(i)
    with pytest.raises(NotReady):
        go(i)
    # The same role found elsewhere is refused too.
    j = make_job("/greenhouse/acme/jobs/999")
    with db.session() as s:
        s.get(Application, j).job.fingerprint = s.get(Application, i).job.fingerprint
    go(j)
    assert Snapshot(j).status == "manual_intervention_required" and "already applied" in Snapshot(j).reason
    assert len(portal.submissions) == 1


def test_form_that_changed_after_approval_goes_back_to_review(portal, make_job):
    i = make_job(GH)
    go(i)
    portal.flags["attest"] = True
    approve_and_submit(i)
    a = Snapshot(i)
    assert a.status == "ready_for_review" and portal.submissions == []
    assert a.open == ["I certify that the information provided is true and complete"]


def test_attestation_is_ticked_only_after_the_user_agrees(portal, make_job):
    portal.flags["attest"] = True
    i = make_job(GH)
    go(i)
    with pytest.raises(NotReady):
        approve_and_submit(i)
    answer(i, {"I certify that the information provided is true and complete": "Yes"})
    approve_and_submit(i)
    assert portal.submissions[0]["attest"] == "yes"


def test_live_submission_switch_blocks_even_approved_applications(portal, make_job, monkeypatch):
    i = make_job(GH)
    go(i)
    monkeypatch.setenv("APPLY_SUBMIT_TEST_HOSTS", "")
    env.cache_clear()
    approve_and_submit(i)
    a = Snapshot(i)
    assert a.status == "ready_for_review" and "switched off" in a.reason and portal.submissions == []


def test_automatic_mode_needs_the_category_enabled(portal, make_job):
    settings(mode="automatic")
    i = make_job(GH)
    go(i)
    assert Snapshot(i).status == "ready_for_review" and "not enabled for Medical science liaison" in Snapshot(i).reason
    settings(mode="automatic", approval={"auto_submit_categories": ["Medical science liaison"]})
    go(i)
    assert Snapshot(i).status == "submitted" and len(portal.submissions) == 1


def test_automatic_mode_still_stops_for_sensitive_questions(portal, make_job):
    portal.flags["attest"] = True
    settings(mode="automatic", approval={"auto_submit_categories": ["Medical science liaison"]})
    i = make_job(GH)
    go(i)
    assert Snapshot(i).status == "ready_for_review" and portal.submissions == []


def test_daily_submission_limit(portal, make_job):
    settings(
        mode="automatic",
        approval={"auto_submit_categories": ["Medical science liaison"]},
        limits={"daily_submissions": 1, "seconds_between_applications": 0},
    )
    a, b = make_job(GH), make_job("/greenhouse/acme/jobs/102")
    go(a)
    go(b)
    assert Snapshot(b).status == "ready_for_review" and "limit" in Snapshot(b).reason and len(portal.submissions) == 1


def test_lost_confirmation_never_leads_to_a_second_submission(portal, make_job):
    i = make_job(GH)
    go(i)
    portal.flags["lost_response"] = True
    t0 = time.monotonic()
    approve_and_submit(i)
    a = Snapshot(i)
    assert (a.status, a.submit_state) == ("manual_intervention_required", "submitting")
    assert "may have been submitted" in a.reason and time.monotonic() - t0 < 100
    portal.flags["lost_response"] = False
    go(i, submit=True)
    assert len(portal.submissions) == 1 and Snapshot(i).submit_state == "submitting"


def test_unanswered_essay_is_asked_then_remembered(portal, make_job):
    portal.flags["essay"] = True
    i = make_job(GH)
    go(i)
    q = "Describe your prior authorization experience"
    assert Snapshot(i).open == [q]
    answer(i, {q: "Two sell-side software deals at Example Health."}, remember=True)
    approve_and_submit(i)
    assert portal.submissions[0]["question_9"].startswith("Two sell-side")
    with db.session() as s:
        assert s.scalar(select(AnswerMemory)).question == q
    j = make_job("/greenhouse/acme/jobs/102", title="Other role")
    go(j)
    assert Snapshot(j).answers[q][1:] == ("memory", "auto")


def test_ai_identifies_an_odd_field_without_seeing_the_value(portal, make_job):
    class Fake:
        model, seen = "fake", None

        def map_fields(self, fields):
            Fake.seen = fields
            return {f["field_id"]: "linkedin_url" for f in fields}

    ai.set_override(Fake())
    portal.flags["odd_field"] = True
    i = make_job(GH)
    go(i)
    value, source, status = Snapshot(i).answers["Handle on the professional network"]
    assert value.endswith("jordan-rivera-example") and (source, status) == ("profile", "needs_review")
    assert "jordan" not in str(Fake.seen).lower() and len(Fake.seen) == 1


def test_captcha_stops_an_unattended_run(portal, make_job):
    portal.flags["captcha"] = True
    i = make_job(GH)
    go(i)
    assert Snapshot(i).status == "manual_intervention_required" and "CAPTCHA" in Snapshot(i).reason


def drive(script):
    """Play the user at the dashboard while the run holds."""

    def body():
        for state, command in script:
            for _ in range(200):
                time.sleep(0.1)
                with db.session() as s:
                    r = s.scalar(select(LiveRun).order_by(LiveRun.id.desc()).limit(1))
                    if r and r.state == state and not r.command:
                        r.command = command
                        break

    t = threading.Thread(target=body)
    t.start()
    return t


def test_attended_run_waits_for_the_user_and_notifies(portal, make_job):
    portal.flags["captcha"] = True
    i = make_job(GH)
    t = drive([("waiting", "stop")])
    go(i, interactive=True)
    t.join()
    assert Snapshot(i).reason == "Stopped by you"
    with db.session() as s:
        assert s.scalar(select(Notification).where(Notification.title == "The browser needs you"))


def test_pause_and_resume(portal, make_job):
    i = make_job(GH)
    t = drive([("running", "pause"), ("paused", "resume")])
    go(i, interactive=True)
    t.join()
    assert Snapshot(i).status == "ready_for_review"


def test_shutdown_mid_form_keeps_the_task(portal, make_job):
    i, stop = make_job(GH), threading.Event()
    threading.Timer(1.5, stop.set).start()
    t = go(i, stop=stop)
    if t.status == "done":
        pytest.skip("the run finished before the shutdown signal")
    assert (t.status, t.attempts) == ("queued", 0) and Snapshot(i).status == "in_progress"


def test_closed_posting(portal, make_job):
    portal.flags["closed"] = True
    i = make_job(GH)
    assert go(i).status == "failed"
    assert Snapshot(i).status == "failed" and "no longer available" in Snapshot(i).reason


def test_page_instructions_are_ignored(portal, make_job):
    portal.flags["injection"] = True
    i = make_job(GH)
    go(i)
    approve_and_submit(i)
    assert Snapshot(i).status == "submitted"


def test_lever(portal, make_job):
    i = make_job("/lever/acme/aaaa-1", title="Patient Access Specialist", category="Patient access")
    go(i)
    a = Snapshot(i)
    assert a.ats == "lever" and a.status == "ready_for_review" and a.open == []
    approve_and_submit(i)
    sub = portal.submissions[0]
    assert Snapshot(i).status == "submitted"
    assert sub["name"] == "Jordan Rivera" and sub["org"] == "Example Health" and sub["cards[1][field0]"] == "Yes"
    assert sub["cards[1][field1]"].startswith("$200,000") and sub["cards[1][field2]"] == "3-5 years"
