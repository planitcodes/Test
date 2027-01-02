"""Encrypted storage for passwords, OAuth tokens, API keys and browser sessions.

AES-256-GCM, with a fresh nonce per write and the record's identity bound in as
associated data, so a ciphertext copied onto another record fails to decrypt.
The master key is a file in secrets_dir, which is a separate volume from the data.
"""

import base64
import json
import os
import secrets
import uuid
from functools import lru_cache
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy.orm import Session

from .config import env
from .models import Secret

_VERSION = "v1"


class DecryptionError(Exception):
    """Wrong key, tampered data, or a ciphertext moved between records."""


def _key_path() -> Path:
    return env().secrets_dir / "master.key"


def _load_or_create_key() -> bytes:
    path = _key_path()
    if not path.exists():
        # Write in full, then link: services start together and only one may win,
        # and none may ever read a partly written key.
        tmp = path.with_name(f".master.{uuid.uuid4().hex}")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(base64.b64encode(secrets.token_bytes(32)))
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp, path)
        except FileExistsError:
            pass
        finally:
            tmp.unlink()
    key = base64.b64decode(path.read_bytes())
    if len(key) != 32:
        raise RuntimeError(f"{path} is not a 32-byte base64 key")
    return key


@lru_cache
def _master() -> bytes:
    return _load_or_create_key()


def encrypt_bytes(data: bytes, context: str, key: bytes | None = None) -> bytes:
    nonce = os.urandom(12)
    return nonce + AESGCM(key or _master()).encrypt(nonce, data, context.encode())


def decrypt_bytes(blob: bytes, context: str, key: bytes | None = None) -> bytes:
    try:
        return AESGCM(key or _master()).decrypt(blob[:12], blob[12:], context.encode())
    except InvalidTag as e:
        raise DecryptionError(f"cannot decrypt {context.split(':')[0]}") from e


def derive(purpose: str, length: int = 32) -> bytes:
    return HKDF(hashes.SHA256(), length, salt=None, info=purpose.encode()).derive(_master())


def vnc_password() -> str:
    """VNC auth only reads 8 characters; the real gate is the dashboard session."""
    return base64.b32encode(derive("vnc", 8)).decode()[:8]


# --- database-backed secrets -------------------------------------------------


def _ctx(sid: str, kind: str) -> str:
    return f"secret:{kind}:{sid}"


def put_secret(db: Session, kind: str, value: str, sid: str | None = None) -> str:
    sid = sid or uuid.uuid4().hex
    row = db.get(Secret, sid) or Secret(id=sid, kind=kind)
    row.ciphertext = f"{_VERSION}." + base64.b64encode(encrypt_bytes(value.encode(), _ctx(sid, kind))).decode()
    db.add(row)
    db.flush()
    return sid


def get_secret(db: Session, sid: str) -> str | None:
    row = db.get(Secret, sid) if sid else None
    if row is None:
        return None
    return decrypt_bytes(base64.b64decode(row.ciphertext.split(".", 1)[1]), _ctx(sid, row.kind)).decode()


def delete_secret(db: Session, sid: str) -> None:
    row = db.get(Secret, sid) if sid else None
    if row is not None:
        db.delete(row)


# --- encrypted browser sessions ----------------------------------------------


def _session_path(ref: str) -> Path:
    if not ref.isalnum():
        raise ValueError("bad session reference")
    return env().sessions_dir / f"{ref}.enc"


def save_storage_state(state: dict, ref: str = "") -> str:
    ref = ref or uuid.uuid4().hex
    path = _session_path(ref)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(encrypt_bytes(json.dumps(state).encode(), f"session:{ref}"))
    tmp.chmod(0o600)
    tmp.replace(path)
    return ref


def load_storage_state(ref: str) -> dict | None:
    if not ref or not _session_path(ref).exists():
        return None
    return json.loads(decrypt_bytes(_session_path(ref).read_bytes(), f"session:{ref}"))


def delete_storage_state(ref: str) -> None:
    if ref:
        _session_path(ref).unlink(missing_ok=True)


def rotate_master_key(db: Session) -> int:
    """Re-encrypt everything under a new key. Run with the other services stopped."""
    old, new = _master(), secrets.token_bytes(32)
    count = 0
    for row in db.query(Secret):
        ctx = _ctx(row.id, row.kind)
        plain = decrypt_bytes(base64.b64decode(row.ciphertext.split(".", 1)[1]), ctx, old)
        row.ciphertext = f"{_VERSION}." + base64.b64encode(encrypt_bytes(plain, ctx, new)).decode()
        count += 1
    staged = []
    for path in env().sessions_dir.glob("*.enc"):
        ctx = f"session:{path.stem}"
        out = path.with_suffix(".rotated")
        out.write_bytes(encrypt_bytes(decrypt_bytes(path.read_bytes(), ctx, old), ctx, new))
        staged.append((out, path))
        count += 1
    key = _key_path()
    previous = key.with_name("master.key.previous")
    previous.write_bytes(key.read_bytes())
    previous.chmod(0o600)
    tmp = key.with_name(".master.new")
    tmp.write_bytes(base64.b64encode(new))
    tmp.chmod(0o600)
    db.commit()
    tmp.replace(key)
    for out, path in staged:
        out.replace(path)
    _master.cache_clear()
    return count
