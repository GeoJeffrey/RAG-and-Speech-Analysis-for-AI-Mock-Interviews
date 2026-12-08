"""arq worker: runs ingestion, scoring and report jobs off the request path,
and the daily audio clean-up as a cron job.

Run:  arq workers.worker.WorkerSettings   (from the repo root, with apps/api on PYTHONPATH)
Scale by starting more worker processes; each claims jobs from Redis.
`max_jobs` defaults to 2 because a 6 GB laptop GPU can only serve a couple
of judge calls at once; raise it when the judge runs on an API.
"""
from __future__ import annotations

import os
from typing import Any

from arq import cron
from arq.connections import RedisSettings

from app.jobs import run_job


async def ingest_document(ctx: dict[str, Any], document_id: Any) -> None:
    await run_job("ingest_document", document_id)


async def score_turn(ctx: dict[str, Any], turn_id: int) -> None:
    await run_job("score_turn", turn_id)


async def build_report(ctx: dict[str, Any], session_id: Any) -> None:
    await run_job("build_report", session_id)


async def review_coding_attempt(ctx: dict[str, Any], attempt_id: Any) -> None:
    await run_job("review_coding_attempt", attempt_id)


async def estimate_emotion(ctx: dict[str, Any], turn_id: int) -> None:
    await run_job("estimate_emotion", turn_id)


async def delete_old_audio(ctx: dict[str, Any]) -> None:
    await run_job("delete_old_audio")


async def startup(ctx: dict[str, Any]) -> None:
    """With METRICS_ENABLED=1, serve this worker's model-call metrics for Prometheus
    on WORKER_METRICS_PORT (default 9101): the judge runs here, not in the API."""
    from app.settings import get_settings

    if get_settings().metrics_enabled:
        from prometheus_client import start_http_server

        from app.services import metrics

        metrics.enable()
        start_http_server(int(os.getenv("WORKER_METRICS_PORT", "9101")), registry=metrics.REGISTRY)


class WorkerSettings:
    on_startup = startup
    functions = [ingest_document, score_turn, build_report, review_coding_attempt, estimate_emotion]
    # Daily at 03:00 (worker time). With several workers, arq's cron job id
    # makes sure only one of them runs each day's clean-up.
    cron_jobs = [cron(delete_old_audio, hour={3}, minute={0})]
    redis_settings = RedisSettings.from_dsn(os.getenv("REDIS_URL", "redis://localhost:6379"))
    max_jobs = int(os.getenv("WORKER_MAX_JOBS", "2"))
    job_timeout = 600
