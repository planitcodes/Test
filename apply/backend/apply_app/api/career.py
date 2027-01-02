"""Overview, jobs, applications, companies and accounts."""

from datetime import timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from .. import accounts as acct
from .. import applications as apps
from .. import crypto
from ..audit import audit
from ..auth import check_rate_limit, client_ip, record_attempt, verify_password
from ..browser.adapters import ADAPTERS, Adapter
from ..config import env
from ..db import get_db
from ..discovery.classify import (
    canonical_url,
    categorize,
    clean_html,
    compensation,
    fingerprint,
    min_years,
    seniority_of,
)
from ..discovery.connectors import CONNECTORS, _jsonld, detect_board
from ..discovery.suggested import SUGGESTED
from ..models import Account, Application, AppStatus, Company, DiscoveryRun, Job, Resume, SubmitState, utcnow
from ..net import Fetcher, check_url
from ..queue import enqueue
from ..settings_store import get_settings

router = APIRouter(prefix="/api")
S = AppStatus
WAITING = [S.READY, S.MANUAL, S.ACCOUNT_REQUIRED, S.VERIFICATION_PENDING]


def must(db: Session, cls, id_: int):
    row = db.get(cls, id_)
    if row is None:
        raise HTTPException(404, "Not found.")
    return row


# --- overview -----------------------------------------------------------------


@router.get("/overview")
def overview(db: Session = Depends(get_db)):
    count = lambda *where: db.scalar(select(func.count(Application.id)).where(*where)) or 0  # noqa: E731
    submitted = count(Application.submitted_at.is_not(None))
    interviews = count(Application.interview_at.is_not(None))
    answered = count(
        Application.submitted_at.is_not(None),
        or_(Application.interview_at.is_not(None), Application.rejected_at.is_not(None), Application.status == S.OFFER),
    )
    tz = ZoneInfo(env().timezone)
    monday = (apps.day_start() - timedelta(days=apps.day_start().weekday())).date()
    weeks = {monday - timedelta(weeks=i): 0 for i in range(11, -1, -1)}
    for at in db.scalars(
        select(Application.submitted_at).where(Application.submitted_at >= utcnow() - timedelta(weeks=13))
    ):
        d = at.astimezone(tz).date()
        d -= timedelta(days=d.weekday())
        if d in weeks:
            weeks[d] += 1
    return {
        "jobs_discovered": db.scalar(select(func.count(Job.id))) or 0,
        "jobs_this_week": db.scalar(select(func.count(Job.id)).where(Job.discovered_at >= utcnow() - timedelta(days=7)))
        or 0,
        "submitted": submitted,
        "pending_review": count(Application.status.in_(WAITING), Application.skipped.is_(False)),
        "interviews": interviews,
        "rejections": count(Application.rejected_at.is_not(None)),
        "offers": count(Application.status == S.OFFER),
        "response_rate": round(100 * answered / submitted) if submitted else None,
        "weeks": [{"week": k.isoformat(), "count": v} for k, v in weeks.items()],
        "prepared_today": apps.prepared_today(db),
        "submitted_today": apps.submitted_today(db),
        "mode": get_settings(db).mode,
        "live_submission": env().live_submission,
    }


# --- jobs ------------------------------------------------------------------------


def job_row(j: Job, full: bool = False) -> dict:
    a = j.application
    out = {
        "id": j.id, "company": j.company, "title": j.title, "location": j.location, "remote": j.remote, "url": j.url,
        "category": j.category, "seniority": j.seniority, "industry": j.industry, "min_years": j.min_years,
        "comp_min": j.comp_min, "comp_max": j.comp_max, "comp_currency": j.comp_currency,
        "posted_at": j.posted_at, "discovered_at": j.discovered_at, "closed": j.closed, "source": j.source,
        "score": j.score, "decision": j.decision, "application_id": a.id if a else None,
        "status": a.status if a else "", "status_reason": a.status_reason if a else "", "skipped": a.skipped if a else False,
    }  # fmt: skip
    if full:
        out |= {
            "description": j.description,
            "department": j.department,
            "score_detail": j.score_detail,
            "score_engine": j.score_engine,
        }
    return out


@router.get("/jobs")
def jobs(
    db: Session = Depends(get_db),
    q: str = "", company: str = "", location: str = "", category: str = "", seniority: str = "", industry: str = "",
    decision: str = "", min_score: int = 0, min_comp: int = 0, max_years: float | None = None, posted_days: int = 0,
    exclude: str = "", view: Literal["open", "skipped", "all"] = "open",
    sort: Literal["score", "posted", "company"] = "score",
    limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
):  # fmt: skip
    stmt = select(Job).join(Application).options(joinedload(Job.application))
    if view == "open":
        stmt = stmt.where(Application.skipped.is_(False), Job.closed.is_(False))
    elif view == "skipped":
        stmt = stmt.where(Application.skipped)
    has = lambda col, v: col.icontains(v, autoescape=True)  # noqa: E731
    for v in q.split():
        stmt = stmt.where(or_(has(Job.title, v), has(Job.company, v), has(Job.description, v)))
    for v in (x.strip() for x in exclude.split(",") if x.strip()):
        stmt = stmt.where(~has(Job.title, v), ~has(Job.description, v))
    for col, v in ((Job.company, company), (Job.location, location), (Job.industry, industry)):
        if v:
            stmt = stmt.where(has(col, v))
    for col, v in ((Job.category, category), (Job.seniority, seniority), (Job.decision, decision)):
        if v:
            stmt = stmt.where(col == v)
    if min_score:
        stmt = stmt.where(Job.score >= min_score)
    if min_comp:
        stmt = stmt.where(Job.comp_max >= min_comp)
    if max_years is not None:
        stmt = stmt.where(or_(Job.min_years.is_(None), Job.min_years <= max_years))
    if posted_days:
        stmt = stmt.where(Job.posted_at >= utcnow() - timedelta(days=posted_days))
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    order = {
        "score": (Job.score.desc().nulls_last(), Job.posted_at.desc()),
        "posted": (Job.posted_at.desc().nulls_last(),),
        "company": (Job.company, Job.title),
    }[sort]
    rows = db.scalars(stmt.order_by(*order, Job.id).limit(limit).offset(offset))
    return {"total": total, "items": [job_row(j) for j in rows]}


@router.get("/jobs/{job_id}")
def job(job_id: int, db: Session = Depends(get_db)):
    return job_row(must(db, Job, job_id), full=True)


class ManualJob(BaseModel):
    url: str
    company: str = ""
    title: str = ""
    location: str = ""
    description: str = ""


@router.post("/jobs")
def add_job(body: ManualJob, db: Session = Depends(get_db)):
    """Add one posting by address, reading what the page declares about itself."""
    check_url(body.url)
    found = None
    if not (body.title and body.company):
        with Fetcher(0) as f:
            if f.allowed(body.url):
                found = next(_jsonld(f.request("GET", body.url).text, body.url), None)
    title, company = body.title or (found.title if found else ""), body.company or (found.company if found else "")
    if not title or not company:
        raise HTTPException(422, "The page does not describe the job in a readable way. Enter the company and title.")
    if db.scalar(select(Job.id).where(Job.canonical_url == canonical_url(body.url))):
        raise HTTPException(409, "This posting is already in your list.")
    desc = clean_html(body.description) or (found.description if found else "")
    location = body.location or (found.location if found else "")
    lo, hi = compensation(desc)
    j = Job(
        source="manual", external_id=canonical_url(body.url)[:300], fingerprint=fingerprint(company, title, location), canonical_url=canonical_url(body.url),
        company=company, title=title, location=location, url=body.url, description=desc, category=categorize(title, "", desc),
        seniority=seniority_of(title), min_years=min_years(desc), comp_min=lo, comp_max=hi, posted_at=found.posted_at if found else None,
    )  # fmt: skip
    j.application = Application()
    db.add(j)
    db.flush()
    enqueue(db, "score", dedupe_key="score", priority=2)
    return job_row(j)


class ApplyBody(BaseModel):
    interactive: bool = True
    authorize_account: bool = False
    allow_similar: bool = False


@router.post("/jobs/{job_id}/apply")
def apply(job_id: int, body: ApplyBody, db: Session = Depends(get_db)):
    a = must(db, Job, job_id).application
    if get_settings(db).mode == "discovery":
        raise HTTPException(409, "APPLY is in Discovery only mode. Change the mode in Settings to open applications.")
    a.skipped = False
    if a.status == S.DISCOVERED:
        apps.set_status(db, a, S.SHORTLISTED, "Chosen by you")
    t = apps.start_run(db, a, **body.model_dump())
    if body.authorize_account:
        audit(db, "account.authorized", f"application:{a.id}", actor="user", employer=a.job.company)
    return {"queued": t is not None, "application_id": a.id}


@router.post("/jobs/{job_id}/skip")
def skip(job_id: int, skipped: bool = True, db: Session = Depends(get_db)):
    must(db, Job, job_id).application.skipped = skipped
    return {"ok": True}


@router.post("/jobs/rescore")
def rescore(db: Session = Depends(get_db)):
    for j in db.scalars(
        select(Job)
        .join(Application)
        .where(Application.status.in_([S.DISCOVERED, S.SHORTLISTED]), Job.closed.is_(False))
    ):
        j.scored_at = None
    enqueue(db, "score", dedupe_key="score", priority=2)
    return {"ok": True}


# --- applications -------------------------------------------------------------------


def app_row(a: Application) -> dict:
    return {
        "id": a.id, "job_id": a.job_id, "company": a.job.company, "title": a.job.title, "location": a.job.location, "url": a.job.url,
        "category": a.job.category, "score": a.job.score, "status": a.status, "status_reason": a.status_reason, "submit_state": a.submit_state,
        "submitted_at": a.submitted_at, "updated_at": a.updated_at, "confirmation": a.confirmation, "ats": a.ats or a.job.source,
        "open_questions": len(apps.open_questions(a)), "notes": a.notes,
    }  # fmt: skip


@router.get("/applications")
def applications(
    scope: Literal["tracker", "review"] = "tracker",
    status: str = "",
    limit: int = Query(500, le=2000),
    db: Session = Depends(get_db),
):
    stmt = (
        select(Application)
        .options(joinedload(Application.job), joinedload(Application.answers))
        .where(Application.skipped.is_(False))
    )
    if scope == "review":
        stmt = stmt.where(Application.status.in_([*WAITING, S.FAILED]))
    elif status:
        stmt = stmt.where(Application.status == status)
    rows = db.scalars(stmt.order_by(Application.updated_at.desc()).limit(limit)).unique()
    return [app_row(a) for a in rows]


@router.get("/applications/counts")
def counts(db: Session = Depends(get_db)):
    rows = db.execute(
        select(Application.status, func.count()).where(Application.skipped.is_(False)).group_by(Application.status)
    )
    return {s: n for s, n in rows}


@router.get("/applications/{app_id}")
def application(app_id: int, db: Session = Depends(get_db)):
    a = must(db, Application, app_id)
    return app_row(a) | {
        "resume_id": a.resume_id, "resume_name": a.resume.name if a.resume else "", "resume_reason": a.resume_reason,
        "cover_letter": a.cover_letter, "cover_letter_flags": a.cover_letter_flags, "cover_letter_approved": a.cover_letter_approved,
        "approved_at": a.approved_at, "validation_errors": a.validation_errors, "last_step": a.last_step, "submit_started_at": a.submit_started_at,
        "answers": [{"id": x.id, "question": x.question, "type": x.field_type, "options": x.options, "required": x.required, "value": x.value, "source": x.source, "status": x.status, "sensitivity": x.sensitivity, "reason": x.reason, "page": x.page} for x in a.answers],
        "events": [{"id": e.id, "at": e.at, "kind": e.kind, "message": e.message, "screenshot": e.screenshot} for e in a.events],
        "account": {"id": a.account.id, "employer": a.account.employer, "status": a.account.status} if a.account else None,
    }  # fmt: skip


class AppPatch(BaseModel):
    status: AppStatus | None = None
    notes: str | None = None
    resume_id: int | None = None
    cover_letter: str | None = None
    approve_cover_letter: bool | None = None


@router.patch("/applications/{app_id}")
def patch_application(app_id: int, body: AppPatch, db: Session = Depends(get_db)):
    a = must(db, Application, app_id)
    if body.status:
        apps.manual_status(db, a, body.status)
        audit(db, "application.status", f"application:{a.id}", actor="user", status=body.status)
    if body.notes is not None:
        a.notes = body.notes
    editing = body.resume_id is not None or body.cover_letter is not None or body.approve_cover_letter is not None
    if editing:
        if a.submit_state != SubmitState.NONE:
            raise HTTPException(409, "This application was already sent.")
        a.approved_at, a.approved_fingerprint = None, ""
        if body.resume_id is not None:
            a.resume, a.resume_reason = must(db, Resume, body.resume_id), "Chosen by you"
        if body.cover_letter is not None:
            a.cover_letter, a.cover_letter_flags = body.cover_letter, []
            # Clearing the letter is a decision too: do not write another.
            a.cover_letter_approved = not body.cover_letter
        if body.approve_cover_letter is not None:
            a.cover_letter_approved = body.approve_cover_letter
            for x in a.answers:
                if (
                    x.field_type == "file"
                    and x.reason == "Cover letter"
                    and x.status == "needs_review"
                    and body.approve_cover_letter
                ):
                    x.status = "approved"
    return {"ok": True}


class AnswerEdit(BaseModel):
    id: int
    value: str = Field(max_length=20000)
    remember: bool = False


class AnswersBody(BaseModel):
    answers: list[AnswerEdit] = []
    action: Literal["save", "continue", "approve"] = "save"
    interactive: bool = True


@router.post("/applications/{app_id}/answers")
def answers(app_id: int, body: AnswersBody, db: Session = Depends(get_db)):
    """Save edits, then optionally resume filling in or approve and submit."""
    a = must(db, Application, app_id)
    if a.submit_state != SubmitState.NONE:
        raise HTTPException(409, "This application was already sent.")
    if body.answers:
        apps.save_answers(db, a, [e.model_dump() for e in body.answers])
    queued = None
    if body.action == "continue":
        queued = apps.start_run(db, a, interactive=body.interactive)
    elif body.action == "approve":
        apps.approve(db, a)
        queued = apps.start_run(db, a, interactive=body.interactive, submit=True)
    return {"queued": queued is not None}


class Outcome(BaseModel):
    submitted: bool


@router.post("/applications/{app_id}/outcome")
def outcome(app_id: int, body: Outcome, db: Session = Depends(get_db)):
    """The user settles an unconfirmed submission."""
    a = must(db, Application, app_id)
    if a.submit_state != SubmitState.SUBMITTING:
        raise HTTPException(409, "There is no unconfirmed submission to settle.")
    audit(db, "application.outcome", f"application:{a.id}", actor="user", submitted=body.submitted)
    if body.submitted:
        apps.mark_submitted(db, a, "Confirmed by you")
    else:
        a.submit_state, a.submit_started_at, a.approved_at, a.approved_fingerprint = SubmitState.NONE, None, None, ""
        apps.set_status(db, a, S.READY if a.answers else S.SHORTLISTED, "You confirmed it was not submitted")
    return {"ok": True}


# --- companies -------------------------------------------------------------------------


class CompanyBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    board_url: str = Field(min_length=4, max_length=1000)
    ats: str = ""
    industry: str = ""
    category: str = ""
    priority: int = Field(3, ge=1, le=5)
    enabled: bool = True
    notes: str = ""


def company_row(c: Company, n: int = 0) -> dict:
    return {
        k: getattr(c, k)
        for k in (
            "id",
            "name",
            "ats",
            "board_url",
            "board_token",
            "industry",
            "category",
            "priority",
            "enabled",
            "notes",
            "last_checked_at",
            "last_error",
        )
    } | {"jobs": n}


def _fill_company(db: Session, c: Company, body: CompanyBody) -> Company:
    board = detect_board(body.board_url)
    check_url(board.url)
    ats = body.ats or board.ats
    if ats not in CONNECTORS:
        raise HTTPException(422, "Unknown applicant tracking system.")
    if ats in ("greenhouse", "lever", "ashby", "smartrecruiters", "workday") and not board.token:
        raise HTTPException(422, "The address does not include the company's board name.")
    other = db.scalar(select(Company).where(func.lower(Company.name) == body.name.lower()))
    if other and other.id != c.id:
        raise HTTPException(409, f"{other.name} is already on your list.")
    for k, v in body.model_dump(exclude={"ats", "board_url"}).items():
        setattr(c, k, v)
    c.ats, c.board_url, c.board_token = ats, board.url, board.token
    db.add(c)
    db.flush()
    return c


@router.get("/companies")
def companies(db: Session = Depends(get_db)):
    n = dict(db.execute(select(Job.company_id, func.count()).group_by(Job.company_id)).all())
    return [
        company_row(c, n.get(c.id, 0)) for c in db.scalars(select(Company).order_by(Company.priority, Company.name))
    ]


@router.post("/companies")
def add_company(body: CompanyBody, db: Session = Depends(get_db)):
    c = _fill_company(db, Company(), body)
    if c.enabled:
        enqueue(db, "discover_company", {"company_id": c.id}, dedupe_key=f"discover:{c.id}", priority=2)
    return company_row(c)


@router.post("/companies/suggested")
def add_suggested(db: Session = Depends(get_db)):
    """Adds the ones not listed yet, by name or by board."""
    have = {c.name.lower() for c in db.scalars(select(Company))} | {
        (c.ats, c.board_token) for c in db.scalars(select(Company))
    }
    added = 0
    for name, url, industry in SUGGESTED:
        board = detect_board(url)
        if name.lower() in have or (board.ats, board.token) in have:
            continue
        add_company(CompanyBody(name=name, board_url=url, industry=industry), db)
        added += 1
    return {"added": added}


@router.put("/companies/{cid}")
def edit_company(cid: int, body: CompanyBody, db: Session = Depends(get_db)):
    return company_row(_fill_company(db, must(db, Company, cid), body))


@router.delete("/companies/{cid}")
def remove_company(cid: int, db: Session = Depends(get_db)):
    db.delete(must(db, Company, cid))
    return {"ok": True}


@router.post("/companies/{cid}/discover")
def discover(cid: int, db: Session = Depends(get_db)):
    must(db, Company, cid)
    return {
        "queued": enqueue(db, "discover_company", {"company_id": cid}, dedupe_key=f"discover:{cid}", priority=2)
        is not None
    }


@router.get("/companies/{cid}/runs")
def runs(cid: int, db: Session = Depends(get_db)):
    rows = db.scalars(
        select(DiscoveryRun).where(DiscoveryRun.company_id == cid).order_by(DiscoveryRun.id.desc()).limit(10)
    )
    return [{k: getattr(r, k) for k in ("at", "found", "new", "duplicates", "filtered", "error")} for r in rows]


# --- accounts ------------------------------------------------------------------------------


def account_row(a: Account) -> dict:
    keys = (
        "id",
        "employer",
        "portal_url",
        "ats",
        "username",
        "created_at",
        "last_login_at",
        "verification",
        "status",
        "last_error",
        "session_state",
        "session_saved_at",
    )
    return {k: getattr(a, k) for k in keys} | {"has_password": bool(a.password_ref)}


class AccountBody(BaseModel):
    employer: str = Field(min_length=1, max_length=200)
    portal_url: str = Field(min_length=4, max_length=1000)
    username: str = Field(min_length=1, max_length=300)
    password: str = Field(min_length=1, max_length=300)


class AccountPatch(BaseModel):
    username: str | None = Field(None, min_length=1, max_length=300)
    password: str | None = Field(None, min_length=1, max_length=300)


@router.get("/accounts")
def accounts(db: Session = Depends(get_db)):
    return [account_row(a) for a in db.scalars(select(Account).order_by(Account.employer))]


@router.post("/accounts")
def add_account(body: AccountBody, db: Session = Depends(get_db)):
    check_url(body.portal_url)
    adapter = next((c for c in ADAPTERS if c.matches_url(body.portal_url)), Adapter)()
    key = adapter.portal_key(body.portal_url)
    if acct.find_account(db, key):
        raise HTTPException(409, "There is already an account for this portal. Update that one.")
    a = Account(
        portal_key=key,
        employer=body.employer,
        portal_url=body.portal_url,
        ats=adapter.name,
        username=body.username,
        status="active",
    )
    acct.set_password(db, a, body.password)
    db.add(a)
    db.flush()
    audit(db, "account.added", f"account:{a.id}", actor="user", employer=a.employer)
    return account_row(a)


@router.patch("/accounts/{aid}")
def patch_account(aid: int, body: AccountPatch, request: Request, db: Session = Depends(get_db)):
    a = must(db, Account, aid)
    if body.username:
        a.username = body.username
    if body.password:
        acct.set_password(db, a, body.password)
        acct.forget_session(db, a)
        a.status, a.last_error = "active", ""
    audit(db, "account.updated", f"account:{aid}", actor="user", ip=client_ip(request))
    return account_row(a)


class Confirm(BaseModel):
    dashboard_password: str


@router.post("/accounts/{aid}/reveal")
def reveal(aid: int, body: Confirm, request: Request, db: Session = Depends(get_db)):
    a, ip = must(db, Account, aid), client_ip(request)
    check_rate_limit(db, ip)
    ok = verify_password(db, body.dashboard_password)
    record_attempt(db, ip, ok)
    audit(db, "account.password_revealed" if ok else "account.reveal_denied", f"account:{aid}", actor="user", ip=ip)
    db.commit()
    if not ok:
        raise HTTPException(403, "That is not your dashboard password.")
    return {"password": crypto.get_secret(db, a.password_ref) or ""}


@router.post("/accounts/{aid}/forget-session")
def forget_session(aid: int, db: Session = Depends(get_db)):
    acct.forget_session(db, must(db, Account, aid))
    audit(db, "account.session_deleted", f"account:{aid}", actor="user")
    return {"ok": True}


@router.delete("/accounts/{aid}")
def delete_account(aid: int, credentials_only: bool = False, db: Session = Depends(get_db)):
    a = must(db, Account, aid)
    audit(
        db,
        "account.credentials_deleted" if credentials_only else "account.deleted",
        f"account:{aid}",
        actor="user",
        employer=a.employer,
    )
    (acct.delete_credentials if credentials_only else acct.delete_account)(db, a)
    return {"ok": True}
