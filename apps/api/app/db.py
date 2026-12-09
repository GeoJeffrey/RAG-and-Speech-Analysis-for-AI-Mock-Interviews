from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from .settings import get_settings


class Base(DeclarativeBase):
    pass


_settings = get_settings()
_is_sqlite = _settings.database_url.startswith("sqlite")
# SQLite: wait up to 30 s for a lock instead of failing at once (the interview, the scoring worker and the coding
# clock write at the same time on a laptop; "database is locked" lost a score in a real interview).
engine = create_async_engine(_settings.database_url, pool_pre_ping=True,
                             **({"connect_args": {"timeout": 30}} if _is_sqlite else {}))

if engine.dialect.name == "sqlite":
    # SQLite ignores foreign keys unless asked; deleting a user must cascade.
    @event.listens_for(engine.sync_engine, "connect")
    def _enable_fk(dbapi_conn, _record):  # pragma: no cover
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=30000")
        # Not WAL: in WAL mode a transaction that read, waited for a slow model and then wrote fails at once
        # ("database is locked", stale snapshot) if anyone committed in between, whatever the timeout.
        cursor.close()

SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_db() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session
