"""Prometheus metrics (METRICS_ENABLED=1; docs/SCALING.md).

GET /metrics serves, in the Prometheus text format:
  http_requests_total{method,route,status}        requests, by route template (/sessions/{session_id})
  http_request_duration_seconds{method,route}      latency histogram
  http_errors_total{route,kind}                    5xx answers and unhandled exceptions
  rate_limited_total{route}                        429s from the token-bucket limiter
  llm_request_duration_seconds{role,provider,ok}   model-call latency (every attempt)
  llm_requests_total{role,provider,ok}
  interview_active_sessions                        sessions in progress (read from the database at scrape time)
  scoring_queue_depth                              answers waiting to be scored (database), or arq's queue with Redis
  arq_queue_length                                 jobs waiting in Redis (only with REDIS_URL)

Off by default: while METRICS_ENABLED=0 nothing is recorded and /metrics answers 404.
The worker exposes its own model-call metrics on WORKER_METRICS_PORT (workers/worker.py).
"""
from __future__ import annotations

import time

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

try:
    from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest
    from prometheus_client import CONTENT_TYPE_LATEST
except ImportError:          # pragma: no cover - listed in requirements.txt
    CollectorRegistry = None  # type: ignore[assignment,misc]

ENABLED = False
REGISTRY = CollectorRegistry() if CollectorRegistry else None
CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"

if REGISTRY is not None:
    CONTENT_TYPE = CONTENT_TYPE_LATEST
    REQUESTS = Counter("http_requests_total", "HTTP requests", ["method", "route", "status"], registry=REGISTRY)
    LATENCY = Histogram("http_request_duration_seconds", "HTTP request latency", ["method", "route"],
                        buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30), registry=REGISTRY)
    ERRORS = Counter("http_errors_total", "5xx answers and unhandled exceptions", ["route", "kind"], registry=REGISTRY)
    LIMITED = Counter("rate_limited_total", "Requests refused by the rate limiter", ["route"], registry=REGISTRY)
    LLM_LATENCY = Histogram("llm_request_duration_seconds", "Model-call latency", ["role", "provider", "ok"],
                            buckets=(0.1, 0.25, 0.5, 1, 2, 4, 8, 15, 30, 60, 120), registry=REGISTRY)
    LLM_CALLS = Counter("llm_requests_total", "Model calls", ["role", "provider", "ok"], registry=REGISTRY)
    ACTIVE = Gauge("interview_active_sessions", "Interviews in progress", registry=REGISTRY)
    QUEUE = Gauge("scoring_queue_depth", "Answers waiting to be scored", registry=REGISTRY)
    ARQ_QUEUE = Gauge("arq_queue_length", "Jobs waiting in Redis", registry=REGISTRY)


def enable() -> None:
    global ENABLED
    if REGISTRY is None:
        raise RuntimeError("METRICS_ENABLED=1 needs prometheus_client: pip install -r apps/api/requirements.txt")
    ENABLED = True


def route_of(request: Request) -> str:
    """The route template, so /sessions/<uuid> is one series, not one per session."""
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    return path or "unmatched"


class MetricsMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if request.url.path == "/metrics":
            return await call_next(request)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            route = route_of(request)
            ERRORS.labels(route, "exception").inc()
            REQUESTS.labels(request.method, route, "500").inc()
            LATENCY.labels(request.method, route).observe(time.perf_counter() - started)
            raise
        route = route_of(request)
        REQUESTS.labels(request.method, route, str(response.status_code)).inc()
        LATENCY.labels(request.method, route).observe(time.perf_counter() - started)
        if response.status_code >= 500:
            ERRORS.labels(route, "5xx").inc()
        return response


def rate_limited(path: str) -> None:
    if ENABLED:
        LIMITED.labels(path).inc()


def observe_llm(role: str, provider: str, ok: bool, latency_ms: int) -> None:
    if ENABLED:
        LLM_CALLS.labels(role, provider, str(ok).lower()).inc()
        LLM_LATENCY.labels(role, provider, str(ok).lower()).observe(latency_ms / 1000.0)


async def refresh_gauges(db, redis_url: str | None) -> None:
    """Active sessions and the scoring backlog, read at scrape time."""
    from sqlalchemy import func, select

    from ..models import InterviewSession, Turn

    ACTIVE.set(await db.scalar(select(func.count()).select_from(InterviewSession)
                                .where(InterviewSession.status == "active")) or 0)
    pending = await db.scalar(select(func.count()).select_from(Turn)
                              .where(Turn.score_status == "pending", Turn.answer_text.is_not(None))) or 0
    QUEUE.set(pending)
    if redis_url:
        try:
            import redis.asyncio as redis

            r = redis.from_url(redis_url)
            ARQ_QUEUE.set(await r.zcard("arq:queue"))
            await r.aclose()
        except Exception:
            ARQ_QUEUE.set(float("nan"))


def render() -> bytes:
    return generate_latest(REGISTRY)
