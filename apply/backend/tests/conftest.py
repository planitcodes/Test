import io
import os
import shutil
import socket
import threading
import time

import pytest
import uvicorn

# Before anything reads the environment: tests can never submit to a real site.
os.environ["APPLY_LIVE_SUBMISSION"] = "false"
os.environ["APPLY_SUBMIT_TEST_HOSTS"] = "127.0.0.1"
for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"):
    os.environ.pop(k, None)

from apply_app import ai, config, crypto, db, net  # noqa: E402
from apply_app.models import Application, Company, Job  # noqa: E402
from apply_app.profile import CandidateProfile, save_profile  # noqa: E402
from apply_app.resumes import add_resume  # noqa: E402
from mock_portals.app import S as STATE  # noqa: E402
from mock_portals.app import app as mock_app  # noqa: E402


@pytest.fixture(scope="session")
def server():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(mock_app, port=port, log_level="warning"))
    threading.Thread(target=srv.run, daemon=True).start()
    while not srv.started:
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True


def _clear():
    for f in (config.env, db.engine, db._factory, crypto._master):
        f.cache_clear()
    net.Fetcher._next.clear()


@pytest.fixture(scope="session")
def blank_db(tmp_path_factory):
    d = tmp_path_factory.mktemp("template")
    os.environ.update(APPLY_DATA_DIR=str(d / "data"), APPLY_SECRETS_DIR=str(d / "secrets"))
    _clear()
    db.migrate()
    db.engine().dispose()
    return config.env().db_path


@pytest.fixture(autouse=True)
def workspace(tmp_path, monkeypatch, server, blank_db):
    for k, v in {
        "DATA_DIR": tmp_path / "data",
        "SECRETS_DIR": tmp_path / "secrets",
        "HEADLESS": "true",
        "CONFIRMATION_SECONDS": 5,
        "ALLOW_PRIVATE_TARGETS": "true",
        "GREENHOUSE_API": f"{server}/gh-api",
        "LEVER_API": f"{server}/lever-api",
        "ASHBY_API": f"{server}/ashby-api",
        "SMARTRECRUITERS_API": f"{server}/sr-api",
        "GMAIL_API": server,
        "GOOGLE_TOKEN_URL": f"{server}/google/token",
        "GOOGLE_REVOKE_URL": f"{server}/google/revoke",
    }.items():
        monkeypatch.setenv(f"APPLY_{k}", str(v))
    _clear()
    shutil.copy(blank_db, config.env().db_path)
    STATE.reset()
    ai.set_override(None)
    yield
    db.engine().dispose()
    _clear()


@pytest.fixture
def portal():
    return STATE


@pytest.fixture
def s():
    with db.session() as session:
        yield session


PROFILE = {
    "first_name": "Jordan",
    "last_name": "Rivera",
    "email": "jordan.rivera@example.com",
    "phone": "415-555-0134",
    "address": {"line1": "1 Market St", "city": "San Francisco", "state": "CA", "postal_code": "94105"},
    "linkedin_url": "https://www.linkedin.com/in/jordan-rivera-example",
    "education": [
        {
            "school": "State University",
            "degree": "Bachelor of Science",
            "field": "Finance",
            "gpa": "3.8",
            "start": "2015-09",
            "end": "2019-05",
        }
    ],
    "employment": [
        {
            "employer": "Example Bank",
            "title": "Investment Banking Associate",
            "start": "2021-07",
            "current": True,
            "description": "M&A for software companies",
        },
        {"employer": "Sample Advisors", "title": "Investment Banking Analyst", "start": "2019-07", "end": "2021-06"},
    ],
    "years_experience": 5,
    "authorized_us": True,
    "requires_sponsorship": False,
    "willing_to_relocate": True,
    "preferred_locations": ["San Francisco", "Los Angeles"],
    "compensation": {"target": 200000, "statement": "$200,000 base, flexible"},
    "career_objectives": "Move into growth equity or corporate development in software",
    "target_seniorities": ["Associate"],
    "target_industries": ["software"],
    "skills": ["financial modeling", "LBO"],
}


@pytest.fixture
def profile():
    p = CandidateProfile.model_validate(PROFILE)
    with db.session() as session:
        save_profile(session, p)
    return p


def docx(text: str) -> bytes:
    from docx import Document

    d = Document()
    d.add_paragraph(text)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


@pytest.fixture
def resumes():
    with db.session() as session:
        a = add_resume(
            session,
            docx("Growth equity and software investing, LBO modeling"),
            "growth.docx",
            "Growth",
            ["Growth equity"],
        )
        b = add_resume(
            session,
            docx("Corporate development, acquisitions, integration"),
            "corpdev.docx",
            "Corp dev",
            ["Corporate development"],
        )
        return a.id, b.id


@pytest.fixture
def make_job(server):
    def make(
        path: str,
        company="Acme Growth",
        title="Growth Equity Associate",
        category="Growth equity",
        status="shortlisted",
        **kw,
    ) -> int:
        with db.session() as session:
            j = Job(
                source="test",
                external_id=path,
                fingerprint=path,
                canonical_url=path,
                company=company,
                title=title,
                url=server + path,
                category=category,
                decision="eligible",
                score=90,
                **kw,
            )
            j.application = Application(status=status)
            session.add(j)
            session.flush()
            return j.application.id

    return make


@pytest.fixture
def make_company():
    def make(ats: str, token: str = "acme", url: str = "", name: str = "Acme", **kw) -> int:
        with db.session() as session:
            c = Company(name=name, ats=ats, board_token=token, board_url=url, **kw)
            session.add(c)
            session.flush()
            return c.id

    return make
