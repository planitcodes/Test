"""In-app notifications, plus an optional push to ntfy, Synology Chat or a webhook."""

import json
import logging

import httpx
from sqlalchemy.orm import Session

from .crypto import get_secret
from .logs import log
from .models import Notification
from .settings_store import get_settings

WEBHOOK_SECRET = "notification_webhook"


def notify(db: Session, title: str, body: str = "", level: str = "info", link: str = "") -> None:
    db.add(Notification(level=level, title=title[:300], body=body, link=link))
    db.flush()
    cfg = get_settings(db).notifications
    if cfg.webhook_kind == "none" or not getattr(cfg, f"notify_{level}", True):
        return
    url = get_secret(db, WEBHOOK_SECRET)
    if url:
        try:
            push(cfg.webhook_kind, url, title, body, level)
        except httpx.HTTPError as e:
            # Delivery is best effort; the in-app copy is the record.
            log(__name__, logging.WARNING, "push notification failed", error=type(e).__name__)


def push(kind: str, url: str, title: str, body: str, level: str) -> None:
    if kind == "ntfy":
        r = httpx.post(
            url,
            content=(body or title).encode(),
            headers={"Title": title.encode("ascii", "ignore").decode(), "Priority": "4" if level != "info" else "3"},
            timeout=10,
        )
    elif kind == "synology_chat":
        r = httpx.post(url, data={"payload": json.dumps({"text": f"{title}\n{body}".strip()})}, timeout=10)
    else:
        r = httpx.post(url, json={"title": title, "body": body, "level": level}, timeout=10)
    r.raise_for_status()
