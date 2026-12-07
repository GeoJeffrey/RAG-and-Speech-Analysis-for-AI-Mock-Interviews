"""Password hashing (stdlib scrypt), JWT tokens, current-user dependency and
a small rate limiter. The user always comes from the token, never the body."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from .db import get_db
from .models import User
from .settings import get_settings

_SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 64}
_bearer = HTTPBearer(auto_error=False)


# ── passwords ────────────────────────────────────────────────────────────────
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def verify_password(password: str, stored: str | None) -> bool:
    if not stored or not stored.startswith("scrypt$"):
        return False
    _, salt_b64, digest_b64 = stored.split("$")
    digest = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt_b64), **_SCRYPT)
    return hmac.compare_digest(digest, base64.b64decode(digest_b64))


# ── tokens ───────────────────────────────────────────────────────────────────
def _encode(user_id: uuid.UUID, kind: str, lifetime: timedelta) -> str:
    now = datetime.now(timezone.utc)
    payload = {"sub": str(user_id), "type": kind, "iat": now, "exp": now + lifetime}
    return jwt.encode(payload, get_settings().jwt_secret, algorithm="HS256")


def issue_tokens(user_id: uuid.UUID) -> dict[str, str]:
    s = get_settings()
    return {
        "access_token": _encode(user_id, "access", timedelta(minutes=s.access_token_minutes)),
        "refresh_token": _encode(user_id, "refresh", timedelta(days=s.refresh_token_days)),
        "token_type": "bearer",
    }


def decode_token(token: str, expected_type: str) -> uuid.UUID:
    try:
        payload = jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token") from exc
    if payload.get("type") != expected_type:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong token type")
    return uuid.UUID(payload["sub"])


async def current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: AsyncSession = Depends(get_db),
) -> User:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")
    user = await db.get(User, decode_token(creds.credentials, "access"))
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Account no longer exists")
    return user


# ── rate limiting ────────────────────────────────────────────────────────────
class RateLimiter:
    """Sliding-window limiter kept in process memory. Good for one API replica;
    with several replicas, move the counters to Redis."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, limit: int, window_s: float = 60.0) -> None:
        now = time.monotonic()
        q = self._hits[key]
        while q and now - q[0] > window_s:
            q.popleft()
        if len(q) >= limit:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many requests, slow down a little")
        q.append(now)


limiter = RateLimiter()


def llm_rate_limit(user: User = Depends(current_user)) -> User:
    limiter.check(f"llm:{user.id}", get_settings().llm_rate_per_minute)
    return user


def auth_rate_limit(request: Request) -> None:
    host = request.client.host if request.client else "unknown"
    limiter.check(f"auth:{host}", get_settings().auth_rate_per_minute)
