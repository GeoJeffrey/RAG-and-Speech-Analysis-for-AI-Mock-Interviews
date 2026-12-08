"""Background jobs. With REDIS_URL set, jobs go to the arq worker
(workers/worker.py) so the API stays fast and workers scale separately.
Without Redis (simple local runs) they run in-process after the response.

Daily jobs (audio retention) run as arq cron jobs with Redis, otherwise in
an in-process loop the API starts at startup (run_periodically)."""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable

from fastapi import BackgroundTasks

from .db import SessionLocal
from .services.coding import review_attempt
from .services.emotion import estimate_turn
from .services.ingest import ingest_document
from .services.interview import build_report, score_turn
from .services.retention import delete_old_audio
from .settings import get_settings

log = logging.getLogger(__name__)

JOBS: dict[str, Callable[..., Awaitable[Any]]] = {
    "ingest_document": ingest_document,
    "score_turn": score_turn,
    "build_report": build_report,
    "delete_old_audio": delete_old_audio,
    "review_coding_attempt": review_attempt,      # coding round (CODING_ROUND=1)
    "estimate_emotion": estimate_turn,            # voice emotion estimate (VOICE_EMOTION=1)
}

DAY_S = 24 * 60 * 60

_pool: Any = None


async def run_job(name: str, *args: Any) -> None:
    async with SessionLocal() as db:
        try:
            await JOBS[name](db, *args)
        except Exception:
            log.exception("job %s%s failed", name, args)


async def run_periodically(name: str, interval_s: float = DAY_S) -> None:
    """Run a job now, then every interval_s seconds until cancelled. A failed
    run is logged by run_job and does not stop the loop."""
    while True:
        await run_job(name)
        await asyncio.sleep(interval_s)


async def _arq_pool() -> Any:
    global _pool
    if _pool is None:
        from arq import create_pool
        from arq.connections import RedisSettings

        _pool = await create_pool(RedisSettings.from_dsn(get_settings().redis_url))
    return _pool


_running: set[asyncio.Task[None]] = set()   # strong references, so in-process jobs are not garbage-collected


async def enqueue(name: str, *args: Any, background: BackgroundTasks | None = None) -> None:
    """Queue a job. Without Redis it runs in this process: after the HTTP
    response when `background` is given, otherwise (WebSocket handlers, which
    have no BackgroundTasks) as a task on the running event loop."""
    if name not in JOBS:
        raise KeyError(name)
    if get_settings().redis_url:
        pool = await _arq_pool()
        await pool.enqueue_job(name, *args)
    elif background is not None:
        background.add_task(run_job, name, *args)
    else:
        task = asyncio.create_task(run_job(name, *args))
        _running.add(task)
        task.add_done_callback(_running.discard)
