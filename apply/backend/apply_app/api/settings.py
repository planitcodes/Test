"""Sign-in, profile, documents, saved answers, settings, secrets and Gmail."""

from urllib.parse import parse_qs, urlsplit

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, TypeAdapter
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import auth, crypto, gmail
from ..ai import API_KEY_SECRET, AIError, get_ai, has_env_credentials
from ..audit import audit
from ..config import env
from ..db import get_db
from ..models import AnswerMemory, Application, AppStatus, CoverLetterTemplate, Job, Resume
from ..notify import WEBHOOK_SECRET, push
from ..profile import CandidateProfile, computed_years, get_profile, save_profile
from ..qa import remember
from ..resumes import MAX_SIZE, add_resume, resume_path
from ..scoring import apply_decision
from ..settings_store import CATEGORIES, SENIORITIES, AppSettings, Category, get_settings, get_value, save_settings
from .career import must

public = APIRouter(prefix="/api/auth")
router = APIRouter(prefix="/api")

# --- sign-in -------------------------------------------------------------------------


class SetupBody(BaseModel):
    setup_key: str
    password: str


class LoginBody(BaseModel):
    password: str = Field(max_length=1000)


def _cookie(r: Response, token: str) -> None:
    r.set_cookie(
        auth.COOKIE,
        token,
        httponly=True,
        samesite="strict",
        secure=env().cookie_secure,
        path="/",
        max_age=env().session_absolute_hours * 3600,
    )


@public.get("/status")
def auth_status(request: Request, db: Session = Depends(get_db)):
    return {"configured": auth.is_configured(db), "signed_in": auth.valid_session(db, request.cookies.get(auth.COOKIE))}


@public.post("/setup")
def setup(body: SetupBody, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = auth.client_ip(request)
    auth.check_rate_limit(db, ip)
    try:
        auth.complete_setup(db, body.setup_key, body.password)
    except HTTPException as e:
        if e.status_code == 403:
            auth.record_attempt(db, ip, False)
            db.commit()
        raise
    audit(db, "auth.setup", actor="user", ip=ip)
    _cookie(response, auth.start_session(db, ip, request.headers.get("user-agent", "")))
    return {"ok": True}


@public.post("/login")
def login(body: LoginBody, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = auth.client_ip(request)
    auth.check_rate_limit(db, ip)
    ok = auth.verify_password(db, body.password)
    auth.record_attempt(db, ip, ok)
    audit(db, "auth.login" if ok else "auth.login_failed", actor="user", ip=ip)
    db.commit()
    if not ok:
        raise HTTPException(401, "That password is not correct.")
    _cookie(response, auth.start_session(db, ip, request.headers.get("user-agent", "")))
    return {"ok": True}


@public.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    auth.end_session(db, request.cookies.get(auth.COOKIE, ""))
    response.delete_cookie(auth.COOKIE, path="/")
    return {"ok": True}


@public.get("/check")
def check(request: Request, db: Session = Depends(get_db)):
    """nginx asks this before opening the browser socket."""
    if not auth.valid_session(db, request.cookies.get(auth.COOKIE)) or not auth.origin_ok(request):
        raise HTTPException(401)
    return Response(status_code=204)


class PasswordBody(BaseModel):
    current: str
    new: str


@router.post("/password")
def change_password(body: PasswordBody, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = auth.client_ip(request)
    auth.check_rate_limit(db, ip)
    if not auth.verify_password(db, body.current):
        auth.record_attempt(db, ip, False)
        db.commit()
        raise HTTPException(403, "Your current password is not correct.")
    auth.set_password(db, body.new)
    audit(db, "auth.password_changed", actor="user", ip=ip)
    _cookie(response, auth.start_session(db, ip, request.headers.get("user-agent", "")))
    return {"ok": True}


# --- profile ----------------------------------------------------------------------------


@router.get("/profile")
def profile(db: Session = Depends(get_db)):
    p = get_profile(db)
    return {"profile": p.model_dump(), "missing": p.missing(), "computed_years": computed_years(p)}


@router.put("/profile")
def put_profile(body: CandidateProfile, db: Session = Depends(get_db)):
    save_profile(db, body)
    audit(db, "profile.updated", actor="user")
    return {"missing": body.missing(), "computed_years": computed_years(body)}


@router.post("/profile/check")
def check_profile(body: CandidateProfile):
    """Validates a profile file for the form. Saves nothing."""
    return {"profile": body.model_dump()}


# --- resumes and templates -----------------------------------------------------------------


def _resume(r: Resume) -> dict:
    return {
        "id": r.id,
        "name": r.name,
        "filename": r.filename,
        "categories": r.categories,
        "is_default": r.is_default,
        "created_at": r.created_at,
        "words": len(r.text.split()),
    }


@router.get("/resumes")
def resumes(db: Session = Depends(get_db)):
    return [_resume(r) for r in db.scalars(select(Resume).order_by(Resume.id))]


@router.post("/resumes")
def upload(file: UploadFile, name: str = Form(""), categories: str = Form("[]"), db: Session = Depends(get_db)):
    r = add_resume(
        db,
        file.file.read(MAX_SIZE + 1),
        file.filename or "resume",
        name.strip(),
        TypeAdapter(list[Category]).validate_json(categories),
    )
    return _resume(r)


class ResumePatch(BaseModel):
    name: str | None = Field(None, min_length=1)
    categories: list[Category] | None = None
    is_default: bool | None = None


@router.patch("/resumes/{rid}")
def patch_resume(rid: int, body: ResumePatch, db: Session = Depends(get_db)):
    r = must(db, Resume, rid)
    if body.name:
        r.name = body.name
    if body.categories is not None:
        r.categories = body.categories
    if body.is_default:
        for other in db.scalars(select(Resume)):
            other.is_default = other.id == rid
    return _resume(r)


@router.get("/resumes/{rid}/file")
def resume_file(rid: int, db: Session = Depends(get_db)):
    r = must(db, Resume, rid)
    return FileResponse(resume_path(r), filename=r.filename)


@router.delete("/resumes/{rid}")
def delete_resume(rid: int, db: Session = Depends(get_db)):
    r = must(db, Resume, rid)
    path = resume_path(r)
    db.delete(r)
    db.commit()
    path.unlink(missing_ok=True)
    return {"ok": True}


class TemplateBody(BaseModel):
    name: str = Field(min_length=1)
    categories: list[Category] = []
    body: str = Field(min_length=1)


@router.get("/templates")
def templates(db: Session = Depends(get_db)):
    return [
        {"id": t.id, "name": t.name, "categories": t.categories, "body": t.body}
        for t in db.scalars(select(CoverLetterTemplate))
    ]


@router.post("/templates")
def add_template(body: TemplateBody, db: Session = Depends(get_db)):
    t = CoverLetterTemplate(**body.model_dump())
    db.add(t)
    db.flush()
    return {"id": t.id}


@router.put("/templates/{tid}")
def edit_template(tid: int, body: TemplateBody, db: Session = Depends(get_db)):
    t = must(db, CoverLetterTemplate, tid)
    for k, v in body.model_dump().items():
        setattr(t, k, v)
    return {"ok": True}


@router.delete("/templates/{tid}")
def delete_template(tid: int, db: Session = Depends(get_db)):
    db.delete(must(db, CoverLetterTemplate, tid))
    return {"ok": True}


# --- saved answers ------------------------------------------------------------------------------


class MemoryBody(BaseModel):
    question: str = Field(min_length=3)
    answer: str = Field(min_length=1)
    company: str = ""


@router.get("/answers")
def memory(db: Session = Depends(get_db)):
    return [
        {k: getattr(m, k) for k in ("id", "question", "answer", "company", "sensitivity", "times_used", "updated_at")}
        for m in db.scalars(select(AnswerMemory).order_by(AnswerMemory.question))
    ]


@router.post("/answers")
def add_memory(body: MemoryBody, db: Session = Depends(get_db)):
    return {"id": remember(db, body.question, body.answer, body.company).id}


@router.put("/answers/{mid}")
def edit_memory(mid: int, body: MemoryBody, db: Session = Depends(get_db)):
    must(db, AnswerMemory, mid).answer = body.answer
    return {"ok": True}


@router.delete("/answers/{mid}")
def delete_memory(mid: int, db: Session = Depends(get_db)):
    db.delete(must(db, AnswerMemory, mid))
    return {"ok": True}


# --- settings and secrets -------------------------------------------------------------------------


@router.get("/settings")
def read_settings(db: Session = Depends(get_db)):
    return {
        "settings": get_settings(db).model_dump(),
        "options": {"categories": CATEGORIES, "seniorities": SENIORITIES},
        "anthropic_key": "saved"
        if crypto.get_secret(db, API_KEY_SECRET)
        else "environment"
        if has_env_credentials()
        else "",
        "webhook_set": bool(crypto.get_secret(db, WEBHOOK_SECRET)),
        "live_submission": env().live_submission,
        "timezone": env().timezone,
    }


@router.put("/settings")
def write_settings(body: AppSettings, request: Request, db: Session = Depends(get_db)):
    old = get_settings(db)
    save_settings(db, body)
    audit(
        db,
        "settings.updated",
        actor="user",
        ip=auth.client_ip(request),
        mode=body.mode,
        auto_submit=body.approval.auto_submit_categories,
    )
    if old.thresholds != body.thresholds:
        for j in db.scalars(
            select(Job)
            .join(Application)
            .where(Job.score.is_not(None), Application.status.in_([AppStatus.DISCOVERED, AppStatus.SHORTLISTED]))
        ):
            apply_decision(j, body)
    return {"ok": True}


class SecretBody(BaseModel):
    value: str = Field(max_length=2000)


@router.put("/secrets/{name}")
def put_secret(name: str, body: SecretBody, db: Session = Depends(get_db)):
    sid = {"anthropic": API_KEY_SECRET, "webhook": WEBHOOK_SECRET}.get(name)
    if sid is None:
        raise HTTPException(404, "Not found.")
    value = body.value.strip()
    if value and name == "webhook" and urlsplit(value).scheme not in ("http", "https"):
        raise HTTPException(422, "Enter a web address.")
    crypto.put_secret(db, sid, value, sid) if value else crypto.delete_secret(db, sid)
    audit(db, "secret.saved" if value else "secret.deleted", name, actor="user")
    return {"ok": True}


@router.post("/settings/test-ai")
def test_ai(db: Session = Depends(get_db)):
    ai = get_ai(db)
    if ai is None:
        raise HTTPException(409, "AI is switched off, or there is no API key.")
    try:
        mapped = ai.map_fields([{"field_id": "t", "label": "Given name", "hint": "", "type": "text", "options": []}])
    except AIError as e:
        raise HTTPException(502, str(e)) from e
    return {"ok": True, "model": ai.model, "understood": mapped.get("t") == "first_name"}


@router.post("/settings/test-notification")
def test_notification(db: Session = Depends(get_db)):
    kind, url = get_settings(db).notifications.webhook_kind, crypto.get_secret(db, WEBHOOK_SECRET)
    if kind == "none" or not url:
        raise HTTPException(409, "Choose a notification service and save its address first.")
    try:
        push(kind, url, "APPLY test", "Notifications are working.", "info")
    except Exception as e:
        raise HTTPException(502, f"The service did not accept the message ({type(e).__name__}).") from e
    return {"ok": True}


# --- Gmail ---------------------------------------------------------------------------------------------


class GmailClient(BaseModel):
    client_id: str = Field(pattern=r"^[\w.-]+\.apps\.googleusercontent\.com$")
    client_secret: str = Field(min_length=5)


class GmailConnect(BaseModel):
    redirect_uri: str = "http://127.0.0.1:8085/gmail/callback"


class GmailComplete(BaseModel):
    url: str


@router.get("/gmail")
def gmail_status(db: Session = Depends(get_db)):
    return {
        "has_client": bool(crypto.get_secret(db, gmail.CLIENT_SECRET)),
        "scope": gmail.SCOPE,
        **(get_value(db, "gmail") or {}),
    }


@router.put("/gmail/client")
def gmail_client(body: GmailClient, db: Session = Depends(get_db)):
    gmail.set_client(db, body.client_id, body.client_secret)
    audit(db, "gmail.client_saved", actor="user")
    return {"ok": True}


@router.post("/gmail/connect")
def gmail_connect(body: GmailConnect, db: Session = Depends(get_db)):
    if not body.redirect_uri.endswith("/gmail/callback"):
        raise HTTPException(422, "The redirect address must end in /gmail/callback.")
    return {"url": gmail.authorization_url(db, body.redirect_uri)}


def _finish(db: Session, code: str, state: str) -> str:
    email = gmail.complete_authorization(db, code, state)
    audit(db, "gmail.connected", actor="user")
    return email


@router.post("/gmail/complete")
def gmail_complete(body: GmailComplete, db: Session = Depends(get_db)):
    """For a NAS address Google will not redirect to: the user pastes the final address."""
    q = parse_qs(urlsplit(body.url.strip()).query)
    if "code" not in q or "state" not in q:
        raise HTTPException(422, "That address has no sign-in code. Copy the whole address after approving access.")
    return {"email": _finish(db, q["code"][0], q["state"][0])}


@router.delete("/gmail")
def gmail_disconnect(db: Session = Depends(get_db)):
    gmail.disconnect(db)
    audit(db, "gmail.disconnected", actor="user")
    return {"ok": True}
