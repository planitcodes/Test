import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from .. import __version__, auth
from ..applications import NotReady, TransitionError
from ..db import get_db, session
from ..gmail import NotConnected
from ..logs import setup_logging
from ..queue import PermanentError, RetryLater
from ..resumes import BadFile
from . import automation, career, settings


def require_user(request: Request, db: Session = Depends(get_db)) -> None:
    if not auth.valid_session(db, request.cookies.get(auth.COOKIE)):
        raise HTTPException(401, "Sign in to continue.")


@asynccontextmanager
async def lifespan(_: FastAPI):
    setup_logging("api")
    with session() as db:
        auth.ensure_setup_token(db)
    yield


app = FastAPI(title="APPLY", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def guard(request: Request, call_next):
    """CSRF: a custom header that cross-site forms cannot send, plus an Origin check."""
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        if request.headers.get("x-requested-with") != "apply" or not auth.origin_ok(request):
            return JSONResponse({"detail": "Request blocked."}, 403)
    r = await call_next(request)
    r.headers.setdefault("Cache-Control", "no-store")
    r.headers["X-Content-Type-Options"] = "nosniff"
    return r


def _error(status: int):
    async def handler(_: Request, e: Exception):
        return JSONResponse({"detail": str(e)}, status)

    return handler


for cls, status in (
    (NotReady, 409),
    (TransitionError, 409),
    (NotConnected, 409),
    (PermanentError, 422),
    (BadFile, 422),
    (RetryLater, 502),
):
    app.add_exception_handler(cls, _error(status))


@app.exception_handler(Exception)
async def unexpected(_: Request, e: Exception):
    logging.getLogger(__name__).error("unhandled error", exc_info=e)
    return JSONResponse({"detail": "Something went wrong. The details are in the log."}, 500)


@app.get("/api/health")
def health(db: Session = Depends(get_db)):
    auth.is_configured(db)
    return {"ok": True}


app.include_router(settings.public)
for router in (career.router, automation.router, settings.router):
    app.include_router(router, dependencies=[Depends(require_user)])
