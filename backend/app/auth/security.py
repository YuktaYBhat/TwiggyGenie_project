"""Password hashing (scrypt) and opaque bearer tokens (stored only as hashes)."""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta

from sqlalchemy.orm import Session

from app.db.models import AuthToken, User, utcnow

_SCRYPT = {"n": 2**14, "r": 8, "p": 1}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    _, salt, digest = stored.split("$")
    actual = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), **_SCRYPT)
    return hmac.compare_digest(actual.hex(), digest)


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def issue_token(db: Session, user_id: int, kind: str, days: int = 30) -> str:
    token = f"twg_{secrets.token_urlsafe(32)}"
    db.add(AuthToken(token_hash=sha256(token), user_id=user_id, kind=kind,
                     expires_at=utcnow() + timedelta(days=days)))
    return token


def user_for_token(db: Session, token: str) -> User | None:
    row = db.get(AuthToken, sha256(token))
    if row is None or row.expires_at <= utcnow():
        return None
    return db.get(User, row.user_id)


def bearer_from_header(header: str | None) -> str | None:
    if not header:
        return None
    scheme, _, token = header.partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None
