import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from apply_app import db
from apply_app.api.app import app
from apply_app.config import env
from apply_app.models import Application, ApplicationAnswer, Job, SubmitState, Task
from tests.conftest import PROFILE, docx

H = {"X-Requested-With": "apply"}
PW = "a long dashboard password"


@pytest.fixture
def anon():
    with TestClient(app, headers=H) as c:
        yield c


@pytest.fixture
def c(anon):
    key = (env().secrets_dir / "setup-token").read_text()
    assert anon.post("/api/auth/setup", json={"setup_key": key, "password": PW}).status_code == 200
    return anon


def test_everything_needs_a_session(anon):
    from fastapi.routing import APIRoute

    def walk(routes):
        for r in routes:
            if isinstance(r, APIRoute):
                yield r.path, r.methods
            elif hasattr(r, "original_router"):
                yield from walk(r.original_router.routes)
            elif hasattr(r, "routes"):
                yield from walk(r.routes)

    checked = 0
    for path, methods in walk(app.routes):
        if path.startswith("/api/auth/") and path != "/api/auth/check" or path == "/api/health":
            continue
        for m in methods:
            url = path.replace("{name}", "anthropic").replace("{kind}", "backup")
            for p in ("job_id", "app_id", "cid", "aid", "rid", "tid", "sid", "mid"):
                url = url.replace("{" + p + "}", "1")
            assert anon.request(m, url).status_code == 401, (m, path)
            checked += 1
    assert checked > 60


def test_setup_needs_the_key_and_happens_once(anon):
    assert anon.post("/api/auth/setup", json={"setup_key": "guess", "password": PW}).status_code == 403
    key = (env().secrets_dir / "setup-token").read_text()
    assert anon.post("/api/auth/setup", json={"setup_key": key, "password": "short"}).status_code == 422
    r = anon.post("/api/auth/setup", json={"setup_key": key, "password": PW})
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert not (env().secrets_dir / "setup-token").exists()
    assert anon.post("/api/auth/setup", json={"setup_key": key, "password": PW}).status_code == 409


def test_login_logout_and_lockout(c):
    c.post("/api/auth/logout")
    assert c.get("/api/overview").status_code == 401
    assert c.post("/api/auth/login", json={"password": PW}).status_code == 200
    assert c.get("/api/auth/check").status_code == 204
    for _ in range(5):
        assert c.post("/api/auth/login", json={"password": "no"}).status_code == 401
    assert c.post("/api/auth/login", json={"password": PW}).status_code == 429


def test_cross_site_requests_are_blocked(c):
    assert c.post("/api/auth/logout", headers={"X-Requested-With": ""}).status_code == 403
    assert c.post("/api/auth/logout", headers={"Origin": "https://evil.example"}).status_code == 403
    assert c.get("/api/auth/check", headers={"Origin": "https://evil.example"}).status_code == 401
    assert c.post("/api/run/backup", headers={"Origin": "http://testserver"}).status_code == 200


def test_changing_the_password_ends_other_sessions(c):
    with TestClient(app, headers=H) as other:
        other.post("/api/auth/login", json={"password": PW})
        assert other.get("/api/overview").status_code == 200
        assert c.post("/api/password", json={"current": PW, "new": PW + "2"}).status_code == 200
        assert other.get("/api/overview").status_code == 401 and c.get("/api/overview").status_code == 200


def test_profile_roundtrip_and_validation(c):
    assert "First name" in c.get("/api/profile").json()["missing"]
    assert c.put("/api/profile", json=PROFILE).json()["missing"] == []
    assert c.get("/api/profile").json()["profile"]["employment"][0]["employer"] == "Example Health"
    assert c.put("/api/profile", json=PROFILE | {"surprise": 1}).status_code == 422


def test_profile_file_is_checked_without_saving(c):
    got = c.post(
        "/api/profile/check", json={"first_name": "Sam", "licenses": ["California Registered Pharmacist"]}
    ).json()
    assert got["profile"]["first_name"] == "Sam" and got["profile"]["years_experience"] is None
    assert c.get("/api/profile").json()["profile"]["first_name"] == ""
    assert c.post("/api/profile/check", json={"frist_name": "Sam"}).status_code == 422


def test_settings_validation_and_rethreshold(c, make_job):
    i = make_job("/a", status="discovered")
    cfg = c.get("/api/settings").json()["settings"]
    assert cfg["mode"] == "assisted"
    cfg["thresholds"]["eligible"] = 95
    assert c.put("/api/settings", json=cfg).status_code == 200
    with db.session() as s:
        assert s.get(Application, i).job.decision == "review"
    cfg["mode"] = "yolo"
    assert c.put("/api/settings", json=cfg).status_code == 422


def test_secrets_are_write_only(c):
    c.put("/api/secrets/anthropic", json={"value": "sk-ant-very-secret"})
    r = c.get("/api/settings")
    assert r.json()["anthropic_key"] == "saved" and "very-secret" not in r.text
    assert "very-secret" not in c.get("/api/audit").text


def test_company_crud_and_discovery(c):
    r = c.post("/api/companies", json={"name": "Acme", "board_url": "https://boards.greenhouse.io/acme", "priority": 1})
    cid = r.json()["id"]
    assert (
        r.json()["ats"] == "greenhouse"
        and c.post("/api/companies", json={"name": "acme", "board_url": "https://jobs.lever.co/acme"}).status_code
        == 409
    )
    from apply_app import queue, tasks

    assert queue.Worker("general", tasks.HANDLERS).run_once()
    jobs = c.get("/api/jobs").json()
    assert jobs["total"] == 3
    assert c.get("/api/jobs", params={"q": "science liaison"}).json()["total"] == 1
    assert c.get("/api/jobs", params={"exclude": "sponsor", "location": "San Francisco"}).json()["total"] == 1
    assert c.get("/api/companies").json()[0]["jobs"] == 3
    assert c.delete(f"/api/companies/{cid}").status_code == 200
    assert c.get("/api/jobs").json()["total"] == 3


def test_suggested_companies_are_added_once(c):
    from apply_app.discovery.suggested import SUGGESTED

    c.post("/api/companies", json={"name": "GSK US", "board_url": "https://gsk.wd5.myworkdayjobs.com/GSKCareers"})
    assert c.post("/api/companies/suggested").json()["added"] == len(SUGGESTED) - 1
    assert c.post("/api/companies/suggested").json()["added"] == 0


def test_add_job_by_address(c, server):
    r = c.post("/api/jobs", json={"url": f"{server}/careers/job/managed-care"})
    assert r.json()["company"] == "Custom Co" and r.json()["category"] == "Managed care pharmacy"
    assert c.post("/api/jobs", json={"url": f"{server}/careers/job/managed-care?utm_source=x"}).status_code == 409
    assert c.post("/api/jobs", json={"url": f"{server}/careers"}).status_code == 422


def test_skip_apply_and_discovery_mode(c, make_job):
    i = make_job("/a", status="discovered")
    with db.session() as s:
        jid = s.get(Application, i).job_id
    c.post(f"/api/jobs/{jid}/skip")
    assert (
        c.get("/api/jobs").json()["total"] == 0 and c.get("/api/jobs", params={"view": "skipped"}).json()["total"] == 1
    )
    assert c.post(f"/api/jobs/{jid}/apply", json={}).json()["queued"] is True
    assert c.post(f"/api/jobs/{jid}/apply", json={}).json()["queued"] is False
    cfg = c.get("/api/settings").json()["settings"] | {"mode": "discovery"}
    c.put("/api/settings", json=cfg)
    assert c.post(f"/api/jobs/{jid}/apply", json={}).status_code == 409


def test_resume_upload(c):
    f = {"file": ("../../evil name.docx", docx("private equity"), "application/octet-stream")}
    r = c.post("/api/resumes", files=f, data={"name": "PE", "categories": json.dumps(["Market access"])}).json()
    assert r["filename"] == "evil name.docx" and r["is_default"]
    assert c.get(f"/api/resumes/{r['id']}/file").content[:2] == b"PK"
    assert c.post("/api/resumes", files={"file": ("x.pdf", b"not a pdf", "application/pdf")}).status_code == 422
    assert c.post("/api/resumes", files={"file": ("x.exe", b"MZ", "application/pdf")}).status_code == 422
    c.delete(f"/api/resumes/{r['id']}")
    assert not list(env().resumes_dir.iterdir())


def test_accounts_hide_passwords(c):
    body = {
        "employer": "Acme",
        "portal_url": "https://acme.wd5.myworkdayjobs.com/Careers",
        "username": "me@example.com",
        "password": "Portal-pw-9",
    }
    aid = c.post("/api/accounts", json=body).json()["id"]
    assert c.post("/api/accounts", json=body).status_code == 409
    r = c.get("/api/accounts")
    assert "Portal-pw-9" not in r.text and r.json()[0]["has_password"]
    assert c.post(f"/api/accounts/{aid}/reveal", json={"dashboard_password": "no"}).status_code == 403
    assert c.post(f"/api/accounts/{aid}/reveal", json={"dashboard_password": PW}).json()["password"] == "Portal-pw-9"
    actions = [x["action"] for x in c.get("/api/audit").json()]
    assert "account.password_revealed" in actions and "account.reveal_denied" in actions
    assert c.delete(f"/api/accounts/{aid}", params={"credentials_only": True}).status_code == 200
    assert c.get("/api/accounts").json()[0]["has_password"] is False
    c.delete(f"/api/accounts/{aid}")
    assert c.get("/api/accounts").json() == []


def test_review_flow(c, make_job):
    i = make_job("/a", status="ready_for_review")
    with db.session() as s:
        s.add(
            ApplicationAnswer(
                application_id=i,
                field_key="k",
                question="Why us?",
                field_type="textarea",
                required=True,
                status="needs_review",
                value="draft",
            )
        )
    assert c.get("/api/applications", params={"scope": "review"}).json()[0]["open_questions"] == 1
    assert c.post(f"/api/applications/{i}/answers", json={"action": "approve"}).status_code == 409
    aid = c.get(f"/api/applications/{i}").json()["answers"][0]["id"]
    r = c.post(
        f"/api/applications/{i}/answers",
        json={"action": "approve", "answers": [{"id": aid, "value": "Because.", "remember": True}]},
    )
    assert r.json()["queued"]
    with db.session() as s:
        assert s.scalar(select(Task)).payload["submit"] is True
    assert c.get("/api/answers").json()[0]["answer"] == "Because."


def test_unconfirmed_submission_is_settled_by_the_user(c, make_job):
    i = make_job("/a", status="manual_intervention_required")
    with db.session() as s:
        s.get(Application, i).submit_state = SubmitState.SUBMITTING
    assert c.post(f"/api/applications/{i}/answers", json={"action": "save"}).status_code == 409
    assert c.post(f"/api/applications/{i}/outcome", json={"submitted": True}).status_code == 200
    assert c.get(f"/api/applications/{i}").json()["status"] == "submitted"
    assert c.post(f"/api/applications/{i}/outcome", json={"submitted": False}).status_code == 409


def test_overview(c, make_job):
    i = make_job("/a")
    c.patch(f"/api/applications/{i}", json={"status": "submitted"})
    c.patch(f"/api/applications/{i}", json={"status": "interview"})
    o = c.get("/api/overview").json()
    assert (o["submitted"], o["interviews"], o["response_rate"]) == (1, 1, 100)
    assert len(o["weeks"]) == 12 and o["weeks"][-1]["count"] == 1 and o["live_submission"] is False


def test_schedule_validation(c):
    ok = {"name": "x", "kind": "discover", "time": "06:30", "days": "mon,fri"}
    sid = c.post("/api/schedules", json=ok).json()["id"]
    for bad in ({"time": "25:00"}, {"kind": "rm"}, {"days": "someday"}):
        assert c.put(f"/api/schedules/{sid}", json=ok | bad).status_code == 422


@pytest.mark.parametrize("name", ["..%2F..%2Fsecrets%2Fmaster.key", "1-zz.png", "master.key"])
def test_screenshot_paths_are_confined(c, name):
    assert c.get(f"/api/screenshots/{name}").status_code == 404


def test_logs(c):
    assert isinstance(c.get("/api/logs", params={"service": "api"}).json(), list)
    assert c.get("/api/logs", params={"service": "../x"}).status_code == 422
    assert Job.__tablename__ == "jobs"
