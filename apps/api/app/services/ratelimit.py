"""Token-bucket rate limiting for the whole API (RATE_LIMIT_REDIS=1; docs/SCALING.md).

Every request takes one token from two buckets: one per client IP and, when it
carries a valid access token, one per user. A bucket holds up to `burst`
tokens and refills at `per_minute / 60` tokens a second. An empty bucket
answers 429 with a Retry-After header (seconds until a token is back).

With REDIS_URL set, buckets live in Redis and are updated by one Lua script
(atomic, so every API replica shares the same limits). Without Redis, or if
Redis stops answering, buckets are kept in this process's memory (per replica).

Off by default: while RATE_LIMIT_REDIS=0 the middleware is not installed and
only the existing per-endpoint limits (app/security.py) apply.
"""
from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass
from typing import Any

import jwt
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

log = logging.getLogger(__name__)

EXEMPT = ("/health", "/metrics")

# KEYS[1] bucket; ARGV: capacity, refill per second, now (s), cost. Returns {allowed, retry_after_ms}.
LUA = """
local capacity = tonumber(ARGV[1])
local rate = tonumber(ARGV[2])
local now = tonumber(ARGV[3])
local cost = tonumber(ARGV[4])
local state = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(state[1]) or capacity
local ts = tonumber(state[2]) or now
tokens = math.min(capacity, tokens + math.max(0, now - ts) * rate)
local allowed = 0
local retry = 0
if tokens >= cost then
  tokens = tokens - cost
  allowed = 1
else
  retry = math.ceil((cost - tokens) / rate * 1000)
end
redis.call('HSET', KEYS[1], 'tokens', tokens, 'ts', now)
redis.call('PEXPIRE', KEYS[1], math.ceil(capacity / rate * 1000) + 1000)
return {allowed, retry}
"""


@dataclass(frozen=True)
class Limit:
    per_minute: float
    burst: int

    @property
    def rate(self) -> float:
        return self.per_minute / 60.0


class MemoryBuckets:
    """The same token bucket in process memory (one API replica, or Redis down)."""

    def __init__(self, clock=time.monotonic) -> None:
        self.clock = clock
        self.state: dict[str, tuple[float, float]] = {}

    async def take(self, key: str, limit: Limit, cost: float = 1.0) -> tuple[bool, float]:
        now = self.clock()
        tokens, ts = self.state.get(key, (float(limit.burst), now))
        tokens = min(limit.burst, tokens + max(0.0, now - ts) * limit.rate)
        if tokens >= cost:
            self.state[key] = (tokens - cost, now)
            return True, 0.0
        self.state[key] = (tokens, now)
        return False, (cost - tokens) / limit.rate

    def __len__(self) -> int:
        return len(self.state)


class RedisBuckets:
    def __init__(self, url: str, prefix: str = "ratelimit:") -> None:
        import redis.asyncio as redis

        self.redis = redis.from_url(url)
        self.script = self.redis.register_script(LUA)
        self.prefix = prefix

    async def take(self, key: str, limit: Limit, cost: float = 1.0) -> tuple[bool, float]:
        allowed, retry_ms = await self.script(keys=[self.prefix + key],
                                              args=[limit.burst, limit.rate, time.time(), cost])
        return bool(int(allowed)), int(retry_ms) / 1000.0


class TokenBucketLimiter:
    def __init__(self, user: Limit, ip: Limit, redis_url: str | None = None) -> None:
        self.user, self.ip = user, ip
        self.memory = MemoryBuckets()
        self.redis = RedisBuckets(redis_url) if redis_url else None
        self.backend = "redis" if self.redis else "memory"

    async def _take(self, key: str, limit: Limit) -> tuple[bool, float]:
        if self.redis is not None:
            try:
                return await self.redis.take(key, limit)
            except Exception as exc:     # Redis down: keep limiting, per replica
                log.warning("rate limiter: Redis failed (%s); using memory", exc)
        return await self.memory.take(key, limit)

    async def check(self, ip: str, user_id: str | None) -> float | None:
        """None when allowed, else seconds to wait."""
        ok, wait = await self._take(f"ip:{ip}", self.ip)
        if not ok:
            return wait
        if user_id:
            ok, wait = await self._take(f"user:{user_id}", self.user)
            if not ok:
                return wait
        return None


def user_from_request(request: Request, secret: str) -> str | None:
    """The user id of a valid access token, without a database read (None otherwise)."""
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        return None
    try:
        payload: dict[str, Any] = jwt.decode(auth[7:], secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    return str(payload.get("sub")) if payload.get("type") == "access" else None


def too_many(retry_after_s: float) -> Response:
    seconds = max(1, math.ceil(retry_after_s))
    return JSONResponse({"detail": f"Too many requests. Try again in {seconds} s."}, status_code=429,
                        headers={"Retry-After": str(seconds)})


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, limiter: TokenBucketLimiter, secret: str) -> None:
        super().__init__(app)
        self.limiter, self.secret = limiter, secret

    async def dispatch(self, request: Request, call_next):
        if request.method == "OPTIONS" or request.url.path.startswith(EXEMPT):
            return await call_next(request)
        ip = request.client.host if request.client else "unknown"
        wait = await self.limiter.check(ip, user_from_request(request, self.secret))
        if wait is not None:
            from . import metrics

            metrics.rate_limited(request.url.path)
            return too_many(wait)
        return await call_next(request)
