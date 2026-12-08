"""Model-call tracing: every model attempt becomes a model_calls row with
tokens, latency and cost, attributed to the user, session and turn it was
made for. Optionally each call is also sent to Langfuse as a generation.

Attribution uses a context variable, so code deep in core/ needs no ids:
wrap work in `with attributed(session_id=..., turn_id=...)`. Tasks started
inside inherit the ids (asyncio copies the context).
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import os
import uuid
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

from core.llm import CallRecord

log = logging.getLogger(__name__)

_context: ContextVar[dict[str, Any]] = ContextVar("model_call_context", default={})
_pending: set[asyncio.Task[None]] = set()


@contextlib.contextmanager
def attributed(**ids: Any) -> Iterator[None]:
    """Attribute model calls made inside to these ids (user_id, session_id, turn_id);
    ids not given are kept from the enclosing context."""
    token = _context.set({**_context.get(), **{k: v for k, v in ids.items() if v is not None}})
    try:
        yield
    finally:
        _context.reset(token)


def current() -> dict[str, Any]:
    return dict(_context.get())


def _spawn(coro: Any) -> None:
    task = asyncio.create_task(coro)
    _pending.add(task)   # strong reference until done
    task.add_done_callback(_pending.discard)


async def record_call(rec: CallRecord) -> None:
    """LLMClient.on_call hook: store the call in the background and return at
    once, so tracing never slows a model call down. Never raises."""
    from . import metrics
    from .llm import get_llm

    metrics.observe_llm(rec.role, rec.provider, rec.ok, rec.latency_ms)   # no-op unless METRICS_ENABLED=1
    ctx = current()
    cost = get_llm().config.cost_usd(rec.model, rec.prompt_tokens, rec.completion_tokens)
    _spawn(_write(rec, ctx, cost))
    if langfuse_configured():
        _spawn(send_to_langfuse(rec, ctx, cost))


async def _write(rec: CallRecord, ctx: dict[str, Any], cost: float | None, attempts: int = 180) -> None:
    """Insert the row, retrying: the call may have been made inside a request whose
    transaction still holds SQLite's single write lock, or refers to a session or
    turn that is not committed yet. Both clear once that request commits; with slow
    local models that can take minutes on SQLite, so retries go on for about six minutes."""
    from ..db import SessionLocal
    from ..models import ModelCall

    delay = 0.1
    for attempt in range(attempts):
        try:
            async with SessionLocal() as db:
                db.add(ModelCall(
                    user_id=ctx.get("user_id"), session_id=ctx.get("session_id"), turn_id=ctx.get("turn_id"),
                    role=rec.role, model=rec.model, provider=rec.provider, prompt_tokens=rec.prompt_tokens,
                    completion_tokens=rec.completion_tokens, latency_ms=rec.latency_ms, cost_usd=cost,
                    ok=rec.ok, error=rec.error,
                ))
                await db.commit()
            return
        except Exception as exc:
            if attempt == attempts - 1:   # e.g. the session was rolled back or deleted
                log.warning("could not record a %s model call: %s", rec.role, exc)
                return
            await asyncio.sleep(delay)
            delay = min(2.0, delay * 1.5)


async def flush() -> None:
    """Wait until every pending trace write has finished (tests, shutdown)."""
    while _pending:
        await asyncio.gather(*list(_pending), return_exceptions=True)


# ── Langfuse (optional) ──────────────────────────────────────────────────────
def langfuse_configured() -> bool:
    return all(os.getenv(k) for k in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_HOST"))


def langfuse_events(rec: CallRecord, ctx: dict[str, Any], cost: float | None,
                    now: datetime | None = None) -> list[dict[str, Any]]:
    """The call as Langfuse ingestion events: the session's trace (upserted)
    and one generation for this model call."""
    end = now or datetime.now(timezone.utc)
    start = end - timedelta(milliseconds=rec.latency_ms)
    trace_id = str(ctx.get("session_id") or ctx.get("user_id") or "no-session")
    stamp = end.isoformat()
    usage = {"input": rec.prompt_tokens, "output": rec.completion_tokens, "unit": "TOKENS"}
    generation = {
        "id": str(uuid.uuid4()), "traceId": trace_id, "name": rec.role, "model": rec.model,
        "startTime": start.isoformat(), "endTime": stamp, "usage": usage,
        "metadata": {"provider": rec.provider, "turn_id": ctx.get("turn_id"), "stream": rec.stream,
                     "cost_usd": cost},
        "level": "DEFAULT" if rec.ok else "ERROR", "statusMessage": rec.error,
    }
    trace = {"id": trace_id, "name": "interview" if ctx.get("session_id") else "documents",
             "userId": str(ctx["user_id"]) if ctx.get("user_id") else None,
             "sessionId": str(ctx["session_id"]) if ctx.get("session_id") else None}
    return [
        {"id": str(uuid.uuid4()), "type": "trace-create", "timestamp": stamp, "body": trace},
        {"id": str(uuid.uuid4()), "type": "generation-create", "timestamp": stamp, "body": generation},
    ]


async def send_to_langfuse(rec: CallRecord, ctx: dict[str, Any], cost: float | None) -> None:
    """Post to Langfuse's public ingestion API (no SDK needed); failures are only logged."""
    try:
        import httpx

        auth = base64.b64encode(f"{os.environ['LANGFUSE_PUBLIC_KEY']}:{os.environ['LANGFUSE_SECRET_KEY']}".encode())
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(
                os.environ["LANGFUSE_HOST"].rstrip("/") + "/api/public/ingestion",
                json={"batch": langfuse_events(rec, ctx, cost)},
                headers={"Authorization": f"Basic {auth.decode()}"},
            )
        if resp.status_code >= 300:
            log.warning("Langfuse ingestion returned HTTP %s: %s", resp.status_code, resp.text[:200])
    except Exception as exc:
        log.warning("could not send a trace to Langfuse: %s", exc)


# ── summaries for the report and settings page ───────────────────────────────
def percentile(values: list[float], q: float) -> float | None:
    """Linear-interpolated percentile (q in 0..100); None for no values."""
    xs = sorted(v for v in values if v is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * q / 100
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def usage_summary(calls: list[Any], usd_to_inr: float) -> dict[str, Any]:
    """Tokens and cost of a list of ModelCall rows. cost_complete is False when
    some API model had no price (its calls are left out of the cost)."""
    known = [c.cost_usd for c in calls if c.cost_usd is not None]
    cost = sum(known)
    by_role: dict[str, dict[str, Any]] = {}
    for c in calls:
        r = by_role.setdefault(c.role, {"calls": 0, "tokens": 0, "latency_ms_median": None, "_lat": []})
        r["calls"] += 1
        r["tokens"] += (c.prompt_tokens or 0) + (c.completion_tokens or 0)
        r["_lat"].append(c.latency_ms)
    for r in by_role.values():
        lat = r.pop("_lat")
        r["latency_ms_median"] = round(percentile(lat, 50)) if lat else None
    return {
        "calls": len(calls),
        "failed_calls": sum(1 for c in calls if not c.ok),
        "prompt_tokens": sum(c.prompt_tokens or 0 for c in calls),
        "completion_tokens": sum(c.completion_tokens or 0 for c in calls),
        "cost_usd": round(cost, 6),
        "cost_inr": round(cost * usd_to_inr, 4),
        "cost_complete": len(known) == len(calls),
        "by_role": by_role,
    }


def latency_summary(turn_ms: list[int | None], first_say_ms: list[int | None]) -> dict[str, Any]:
    """Median and p95 of how long the interviewer took to reply to an answer."""
    def ms(v: float | None) -> int | None:
        return None if v is None else round(v)
    return {
        "turns": sum(1 for v in turn_ms if v is not None),
        "median_ms": ms(percentile(turn_ms, 50)), "p95_ms": ms(percentile(turn_ms, 95)),
        "first_word_median_ms": ms(percentile(first_say_ms, 50)), "first_word_p95_ms": ms(percentile(first_say_ms, 95)),
    }
