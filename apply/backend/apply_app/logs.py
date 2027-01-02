"""JSON logs to stdout and a rotating file, with secrets redacted before writing."""

import json
import logging
import re
import sys
from logging.handlers import RotatingFileHandler

from .config import env
from .models import utcnow

_SECRET_KEY = re.compile(
    r"pass(word|wd)?|secret|token|api[_-]?key|cookie|authorization|credential|storage_state|code", re.I
)
_SAFE_KEYS = {"status_code", "error_code", "exit_code", "code_path"}
_PATTERNS = [
    (re.compile(r"sk-ant-[\w-]+"), "[api-key]"),
    (re.compile(r"(?i)bearer\s+[\w.~+/=-]+"), "Bearer [redacted]"),
    (re.compile(r"ya29\.[\w-]+|1//[\w-]{20,}"), "[google-token]"),
    (
        re.compile(r"(?i)\b(password|passwd|secret|token|api[_-]?key|code|cookie)\b(\s*[=:]\s*)[^\s,;&\"']+"),
        r"\1\2[redacted]",
    ),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[email]"),
    (re.compile(r"(?<![\w-])\+?\d?[\s.-]?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?!\w)"), "[phone]"),
    # Query strings on verification links carry one-time tokens.
    (re.compile(r"(https?://[^\s?\"']+)\?[^\s\"']+"), r"\1?[redacted]"),
]


def redact(text: str) -> str:
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text


def redact_obj(value, key: str = ""):
    if key and key not in _SAFE_KEYS and _SECRET_KEY.search(key):
        return "[redacted]"
    if isinstance(value, dict):
        return {k: redact_obj(v, str(k)) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact_obj(v) for v in value]
    return redact(value) if isinstance(value, str) else value


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str):
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": utcnow().isoformat(),
            "level": record.levelname,
            "service": self.service,
            "logger": record.name,
            "msg": redact(record.getMessage()),
        }
        if fields := getattr(record, "fields", None):
            entry.update(redact_obj(fields))
        if record.exc_info:
            entry["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(entry, default=str)


def setup_logging(service: str) -> None:
    fmt = JsonFormatter(service)
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    handlers.append(RotatingFileHandler(env().logs_dir / f"{service}.jsonl", maxBytes=10_000_000, backupCount=5))
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(env().log_level.upper())
    for h in handlers:
        h.setFormatter(fmt)
        root.addHandler(h)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(name)
        lg.handlers.clear()
        lg.propagate = True
    # These log full URLs (OAuth codes, verification links) at INFO.
    for name in ("httpx", "httpx2", "httpcore", "uvicorn.access"):
        logging.getLogger(name).setLevel(logging.WARNING)


def log(name: str, level: int, msg: str, **fields) -> None:
    logging.getLogger(name).log(level, msg, extra={"fields": fields})
