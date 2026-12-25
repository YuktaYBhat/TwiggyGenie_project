from __future__ import annotations

from typing import Iterator

from fastapi import Depends, Header
from sqlalchemy.orm import Session

from app.auth.security import bearer_from_header, user_for_token
from app.core.errors import CommerceError
from app.db.database import session_scope
from app.db.models import User


def db_session() -> Iterator[Session]:
    with session_scope() as db:
        yield db


def current_user(authorization: str | None = Header(None),
                 db: Session = Depends(db_session, scope="function")) -> User:
    token = bearer_from_header(authorization)
    user = user_for_token(db, token) if token else None
    if user is None:
        raise CommerceError("UNAUTHORIZED", "Log in first", 401)
    return user
