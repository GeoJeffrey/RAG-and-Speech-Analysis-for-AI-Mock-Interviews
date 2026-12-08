from __future__ import annotations

import asyncio
import logging
import sys
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

# Make the shared `core` package importable when running from apps/api.
ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from .db import Base, engine  # noqa: E402
from .jobs import run_periodically  # noqa: E402
from .services import tracing  # noqa: E402
from .routers import auth, coding, documents, emotion, live, me, practice, progress, sessions, study, system  # noqa: E402
from .settings import get_settings  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.storage_dir.mkdir(parents=True, exist_ok=True)
    if not settings.is_postgres:
        # Quick local runs on SQLite create tables directly; Postgres uses Alembic migrations.
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    # Daily audio clean-up. With Redis the arq worker runs it as a cron job;
    # without Redis, run it here: once now, then every 24 h.
    retention = None if settings.redis_url else asyncio.create_task(run_periodically("delete_old_audio"))
    yield
    if retention is not None:
        retention.cancel()
        with suppress(asyncio.CancelledError):
            await retention
    with suppress(asyncio.TimeoutError):   # finish writing model-call traces
        await asyncio.wait_for(tracing.flush(), timeout=10)
    await engine.dispose()


settings = get_settings()
app = FastAPI(title=settings.app_name, version="2.0.0", lifespan=lifespan)
# Optional middleware (off by default), added before CORS so CORS stays outermost and a 429
# still carries the CORS headers the browser needs to read it.
if settings.rate_limit_redis:
    from .services.ratelimit import Limit, RateLimitMiddleware, TokenBucketLimiter

    app.add_middleware(RateLimitMiddleware, secret=settings.jwt_secret, limiter=TokenBucketLimiter(
        user=Limit(settings.rate_limit_user_per_minute, settings.rate_limit_user_burst),
        ip=Limit(settings.rate_limit_ip_per_minute, settings.rate_limit_ip_burst),
        redis_url=settings.redis_url))
if settings.metrics_enabled:
    from .services import metrics

    metrics.enable()
    app.add_middleware(metrics.MetricsMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
    # The web app is on another origin: let it read the file name of downloads (the report PDF).
    expose_headers=["Content-Disposition", "Retry-After"],
)
for r in (system.router, auth.public, auth.router, me.router, study.router, documents.router, sessions.router, live.router,
          progress.router, practice.router, coding.router, emotion.router):
    app.include_router(r)
