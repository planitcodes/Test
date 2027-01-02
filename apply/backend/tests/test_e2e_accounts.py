"""Workday-style flow: accounts, verification, sessions, wizard, recovery."""

import pytest
from sqlalchemy import select

from apply_app import accounts, crypto, db, gmail
from apply_app.config import env
from apply_app.models import Account, Application, AuditLog
from apply_app.settings_store import AppSettings, put_value, save_settings
from tests.e2e_helpers import Snapshot, account, answer, approve_and_submit, go, work

pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("profile", "resumes")]
WD = "/wd/acme/job/R1"


@pytest.fixture(autouse=True)
def allow():
    cfg = AppSettings()
    cfg.limits.seconds_between_applications = 0
    cfg.approval.allow_account_creation = True
    with db.session() as s:
        save_settings(s, cfg)


@pytest.fixture
def gmail_on():
    with db.session() as s:
        gmail.set_client(s, "x.apps.googleusercontent.com", "secret")
        gmail._save_token(s, {"access_token": "ya29.mock"}, "1//mock-refresh")
        put_value(s, "gmail", {"email": "candidate@example.com"})


@pytest.fixture
def wd_job(make_job):
    return lambda path=WD, **kw: make_job(
        path,
        **(
            {"company": "Acme", "title": "Utilization Management Pharmacist", "category": "Utilization management"} | kw
        ),
    )


def test_account_is_not_created_without_permission(portal, wd_job):
    cfg = AppSettings()
    cfg.limits.seconds_between_applications = 0
    with db.session() as s:
        save_settings(s, cfg)
    i = wd_job()
    go(i)
    assert Snapshot(i).status == "account_required" and portal.registrations == 0 and account() is None
    go(i, authorize_account=True)
    assert portal.registrations == 1


def test_register_verify_fill_and_submit(portal, wd_job, gmail_on):
    i = wd_job()
    go(i)
    a = Snapshot(i)
    assert (a.status, a.open, a.ats, a.resume) == ("ready_for_review", [], "workday", "UM"), a.reason
    acc = account()
    assert (acc.status, acc.verification, acc.session_state) == ("active", "verified", "active")
    user = portal.users["acme:jordan.rivera@example.com"]
    with db.session() as s:
        assert crypto.get_secret(s, acc.password_ref) == user["password"]
        actions = set(s.scalars(select(AuditLog.action)))
    assert {"account.created", "account.verified", "account.login"} <= actions
    assert portal.submissions == []
    approve_and_submit(i)
    sub = portal.submissions[0]
    assert Snapshot(i).status == "submitted" and len(portal.submissions) == 1
    # Both jobs and the degree, in order, plus the custom dropdowns.
    assert (sub["we1-company"], sub["we1-current"], sub["we1-sm"], sub["we1-sy"]) == (
        "Example Health",
        "on",
        "07",
        "2021",
    )
    assert sub["we2-company"] == "Sample Pharmacy" and "we2-current" not in sub and "we3-company" not in sub
    assert (sub["ed1-schoolName"], sub["state"], sub["country"], sub["auth"], sub["sponsor"]) == (
        "State University",
        "California",
        "United States of America",
        "Yes",
        "No",
    )
    assert sub["resume"] == "um.docx"


def test_session_is_reused_then_renewed_when_it_expires(portal, wd_job, gmail_on):
    i = wd_job()
    go(i)
    logins = portal.logins
    go(wd_job("/wd/acme/job/R2", title="Second role"))
    assert portal.logins == logins and portal.registrations == 1
    portal.sessions.clear()
    k = wd_job("/wd/acme/job/R3", title="Third role")
    go(k)
    assert Snapshot(k).status == "ready_for_review"
    assert portal.logins == logins + 1 and portal.registrations == 1 and account().session_state == "active"


def test_nothing_secret_is_readable_on_disk(portal, wd_job, gmail_on):
    go(wd_job())
    password, token = portal.users["acme:jordan.rivera@example.com"]["password"], next(iter(portal.sessions))
    for p in env().data_dir.rglob("*"):
        if p.is_file():
            data = p.read_bytes()
            for secret in (password, token, "1//mock-refresh"):
                assert secret.encode() not in data, p


def test_without_gmail_the_user_is_asked_to_verify(portal, wd_job):
    i = wd_job()
    go(i)
    assert Snapshot(i).status == "verification_pending" and account().verification == "pending"
    # They click the link themselves; the next run signs in with the stored password.
    portal.users["acme:jordan.rivera@example.com"]["verified"] = True
    go(i)
    assert Snapshot(i).status == "ready_for_review" and portal.registrations == 1


def test_wrong_password_is_tried_once(portal, wd_job):
    portal.users["acme:jordan.rivera@example.com"] = {"password": "Real-1", "verified": True}
    i = wd_job()
    with db.session() as s:
        a = Account(
            portal_key=f"workday:{s.get(Application, i).job.url.split('/')[2]}",
            employer="Acme",
            portal_url="x",
            ats="workday",
            username="jordan.rivera@example.com",
            status="active",
            verification="verified",
        )
        accounts.set_password(s, a, "Wrong-1")
        s.add(a)
    go(i)
    assert Snapshot(i).status == "account_required" and portal.logins == 1 and account().status == "login_failed"
    go(i)
    assert portal.logins == 1  # no guessing until the user fixes it
    with db.session() as s:
        a = s.scalar(select(Account))
        accounts.set_password(s, a, "Real-1")
        a.status = "active"
    go(i)
    assert Snapshot(i).status == "ready_for_review"


def test_existing_account_is_reported(portal, wd_job):
    portal.users["acme:jordan.rivera@example.com"] = {"password": "Real-1", "verified": True}
    i = wd_job()
    go(i)
    assert Snapshot(i).status == "account_required" and "already exists" in Snapshot(i).reason


def test_terms_of_use_are_left_to_the_user(portal, wd_job):
    portal.flags["terms"] = True
    i = wd_job()
    go(i)
    assert Snapshot(i).status == "account_required" and "terms" in Snapshot(i).reason and portal.registrations == 0


def test_mfa_stops_the_run(portal, wd_job, gmail_on):
    portal.flags["mfa"] = True
    i = wd_job()
    go(i)
    assert Snapshot(i).status == "manual_intervention_required" and "multi-factor" in Snapshot(i).reason


def test_sensitive_question_in_a_wizard(portal, wd_job, gmail_on):
    portal.flags["noncompete"] = True
    i = wd_job()
    go(i)
    a = Snapshot(i)
    q = "Are you subject to any non-compete agreement?"
    assert a.status == "manual_intervention_required" and a.open == [q]
    answer(i, {q: "No"})
    go(i)
    assert Snapshot(i).status == "ready_for_review"
    approve_and_submit(i)
    assert portal.submissions[0]["noncompete"] == "No"


def test_server_error_mid_wizard_is_retried(portal, wd_job, gmail_on):
    portal.flags["crash_step"] = 2
    i = wd_job()
    t = go(i)
    if t.status == "queued":
        t = work(t.id)
    if Snapshot(i).status != "ready_for_review":
        go(i)
    assert Snapshot(i).status == "ready_for_review" and portal.registrations == 1


def test_lost_response_is_settled_by_the_portal(portal, wd_job, gmail_on):
    i = wd_job()
    go(i)
    portal.flags["lost_response"] = True
    approve_and_submit(i)
    a = Snapshot(i)
    assert (a.status, a.submit_state) == ("submitted", "confirmed") and "shows your application" in a.reason
    assert len(portal.submissions) == 1
