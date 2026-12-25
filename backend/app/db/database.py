"""The database connection and the "one request = one transaction" helper."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings

_is_sqlite = settings.database_url.startswith("sqlite")

engine = create_engine(
    settings.database_url,
    # prepare_threshold=None: hosted connection poolers may not keep prepared statements.
    connect_args=({"check_same_thread": False, "timeout": 30} if _is_sqlite
                  else {"prepare_threshold": None}),
    pool_pre_ping=True,  # hosted Postgres closes idle connections
)

if _is_sqlite:
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")  # readers don't block the writer
        cursor.execute("PRAGMA foreign_keys=ON")   # SQLite ignores them by default
        cursor.close()

SessionLocal = sessionmaker(engine, expire_on_commit=False)


@contextmanager
def session_scope() -> Iterator[Session]:
    """Commit if the block succeeds, roll everything back if it raises."""
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()
