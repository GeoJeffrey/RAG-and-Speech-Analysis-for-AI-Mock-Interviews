"""Background jobs. With REDIS_URL set, jobs go to the arq worker
(workers/worker.py) so the API stays fast and workers scale separately.
Without Redis (simple local runs) they run in-process after the response."""
from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

from fastapi import BackgroundTasks

from .db import SessionLocal
from .services.ingest import ingest_document
from .services.interview import build_report, score_turn
from .settings import get_settings

log = logging.getLogger(__name__)

JOBS: dict[str, Callable[..., Awaitable[None]]] = {
    "ingest_document": ingest_document,
    "score_turn": score_turn,
    "build_report": build_report,
}

_pool: Any = None


async def run_job(name: str, *args: Any) -> None:
    async with SessionLocal() as db:
        try:
            await JOBS[name](db, *args)
        except Exception:
            log.exception("job %s%s failed", name, args)


async def _arq_pool() -> Any:
    global _pool
    if _pool is None:
        from arq import create_pool
        from arq.connections import RedisSettings

        _pool = await create_pool(RedisSettings.from_dsn(get_settings().redis_url))
    return _pool


async def enqueue(name: str, *args: Any, background: BackgroundTasks) -> None:
    if name not in JOBS:
        raise KeyError(name)
    if get_settings().redis_url:
        pool = await _arq_pool()
        await pool.enqueue_job(name, *args)
    else:
        background.add_task(run_job, name, *args)
