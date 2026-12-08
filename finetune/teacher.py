"""The teacher model (an API model, by default groq/openai/gpt-oss-120b),
called through core/llm with three additions for building training data:

- every response is cached on disk, keyed by the exact request, so a run can be
  stopped at any time and resumed without paying for a call twice;
- requests are paced to the provider's per-minute limits, and a daily budget
  stops the run cleanly ("come back tomorrow") instead of failing half-way;
- repeated samples of the same prompt get different `seed`s, so they are
  separate calls (and separate cache entries).

Nothing here falls back to another model: training data must come from the
teacher only.
"""
from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import os
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Iterator

from core.llm.client import LLMClient, LLMError, Transport, default_transport
from core.llm.config import ModelConfig, ModelRef, RoleConfig, load_config

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TEACHER = "groq/openai/gpt-oss-120b"
# Several models, each with its own free daily limit on Groq: each answer is scored once by
# each (kept only if they agree), and answer writing is spread over them. qwen/qwen3.8-27b
# also works but its free tier allows only 1,000 output tokens a minute (under 2 judge calls
# a minute), so it is left out of the default for speed: add it with --teachers.
DEFAULT_TEACHERS = ("groq/openai/gpt-oss-120b", "groq/openai/gpt-oss-20b")
# Extra request fields per teacher model. gpt-oss reasons before answering;
# low effort keeps the reasoning (and the daily token budget) small.
EXTRA_BODY = {"openai/gpt-oss-120b": {"reasoning_effort": "low"}, "openai/gpt-oss-20b": {"reasoning_effort": "low"}}
DEFAULT_CACHE = ROOT / "finetune" / "cache"

_sample: contextvars.ContextVar[int | None] = contextvars.ContextVar("teacher_sample", default=None)


class DailyLimitReached(BaseException):
    """The provider (or our own budget) says to stop for today; rerun later to resume.

    A BaseException on purpose: the app's model client catches every Exception
    from a transport and tries the next model, which would hide this."""


@contextmanager
def sample(index: int) -> Iterator[None]:
    """Calls made inside get `seed=index`: three samples of one prompt are three calls."""
    token = _sample.set(index)
    try:
        yield
    finally:
        _sample.reset(token)


def load_env() -> None:
    """Read the repo's .env (API keys) without overriding real environment variables."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(ROOT / ".env")


# ── budget ────────────────────────────────────────────────────────────────────
@dataclass
class Limits:
    # Groq free tier for openai/gpt-oss-120b (read from its rate-limit headers): 1,000 requests
    # a day and 8,000 tokens a minute. The daily token cap is not in the headers; the run stops
    # when Groq says so. Raise these in .env for a paid key.
    requests_per_minute: int = 30
    tokens_per_minute: int = 8_000
    tokens_per_day: int = 5_000_000
    requests_per_day: int = 1_000

    @classmethod
    def from_env(cls) -> "Limits":
        get = lambda name, default: int(os.getenv(name) or default)   # noqa: E731
        return cls(get("TEACHER_RPM", 30), get("TEACHER_TPM", 8_000), get("TEACHER_TPD", 5_000_000),
                   get("TEACHER_RPD", 1_000))


class Budget:
    """Paces calls under the per-minute limits and counts today's usage in
    `<cache>/budget.json`, so separate runs on the same day share one budget."""

    def __init__(self, limits: Limits, path: Path, clock=time.monotonic, sleep=asyncio.sleep) -> None:
        self.limits, self.path, self.clock, self.sleep = limits, path, clock, sleep
        self._window: list[list] = []   # [time, tokens] of calls in the last minute
        self._last: list | None = None   # the latest call's entry, corrected to real usage afterwards
        self._lock = asyncio.Lock()
        self.today = self._load()

    def _load(self) -> dict[str, int]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("date") == date.today().isoformat():
                return data
        except (OSError, ValueError):
            pass
        return {"date": date.today().isoformat(), "requests": 0, "tokens": 0}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.today), encoding="utf-8")

    async def before_call(self, estimated_tokens: int) -> None:
        async with self._lock:
            if self.today["date"] != date.today().isoformat():
                self.today = {"date": date.today().isoformat(), "requests": 0, "tokens": 0}
            if (self.today["tokens"] + estimated_tokens > self.limits.tokens_per_day
                    or self.today["requests"] + 1 > self.limits.requests_per_day):
                raise DailyLimitReached(f"today's teacher budget is used up ({self.today['tokens']:,} tokens, "
                                        f"{self.today['requests']} requests); run again tomorrow to resume")
            while True:
                now = self.clock()
                self._window = [(t, n) for t, n in self._window if now - t < 60]
                used = sum(n for _, n in self._window)
                if (len(self._window) < self.limits.requests_per_minute
                        and used + estimated_tokens <= self.limits.tokens_per_minute):
                    break
                oldest = min(t for t, _ in self._window)
                await self.sleep(max(0.5, 60 - (now - oldest)))
            self._last = [self.clock(), estimated_tokens]
            self._window.append(self._last)

    def after_call(self, tokens: int) -> None:
        if self._last is not None:   # pace by what the call really used, not its maximum
            self._last[1] = tokens
            self._last = None
        self.today["requests"] += 1
        self.today["tokens"] += tokens
        self._save()


def estimate_tokens(body: dict[str, Any]) -> int:
    """Rough prompt tokens (4 characters each) plus the expected output: the
    allowance, capped at 800. Groq counts what a call really uses (its 429
    messages report the actual request), and the pacing is corrected to the
    real usage after each call, so reserving a large max_tokens in full would
    only slow the run down."""
    chars = sum(len(m.get("content") or "") for m in body.get("messages", []))
    return chars // 4 + min(int(body.get("max_tokens") or 600), 800)


_RETRY_IN = re.compile(r"try again in (?:(\d+)h)?(?:(\d+)m)?(?:([\d.]+)s)?", re.I)
_DAILY = (("requests per day", "requests per day"), ("(rpd)", "requests per day"),
          ("tokens per day", "tokens per day"), ("(tpd)", "tokens per day"))


def daily_limit_kind(error: str) -> str | None:
    """'requests per day' or 'tokens per day' when a 429 is about a DAILY limit,
    else None (per-minute limits such as RPM, TPM, OTPM: wait, do not switch)."""
    low = error.lower()
    return next((kind for marker, kind in _DAILY if marker in low), None)


def retry_after_s(error: str) -> float | None:
    """Seconds to wait from a 429 message such as "Please try again in 7m12.5s"."""
    m = _RETRY_IN.search(error)
    if not m or not any(m.groups()):
        return None
    h, mins, s = (float(x) if x else 0.0 for x in m.groups())
    return h * 3600 + mins * 60 + s


# ── transport ─────────────────────────────────────────────────────────────────
class CachingTransport:
    """Wraps a transport: answers from the disk cache when it can, otherwise
    paces the call, sends it, and caches the reply.

    With several API keys (GROQ_API_KEY, GROQ_API_KEY_2, ...), it moves to the
    next key only when a DAILY limit is reached (from Groq's 429 body, or this
    key's own count of today's requests and tokens); per-minute limits wait for
    the retry time on the same key. Keys never reach the cache, logs or data:
    only the key's slot number (1, 2, ...) is recorded."""

    MAX_SHORT_WAIT_S = 120   # an unexplained 429 asking for longer than this is treated as a daily limit

    def __init__(self, inner: Transport, cache_dir: Path, budget: Budget | None = None,
                 sleep=asyncio.sleep, extra_body: dict[str, dict[str, Any]] | None = None,
                 keys: list[str] | None = None, budgets: list[Budget | None] | None = None,
                 label: str = "") -> None:
        self.inner, self.cache_dir, self.sleep = inner, cache_dir, sleep
        self.extra_body = extra_body or {}
        self.keys = list(keys or [])
        self.budgets = list(budgets) if budgets is not None else [budget]
        self.slot = 0                    # index into keys/budgets; reported as slot + 1
        self.last_slot = 1               # key slot of the latest reply (cached replies keep theirs)
        self.label = label
        self.example_counter = lambda: "?"   # set by the data builder, for the switch message
        self.hits = self.misses = 0

    @property
    def budget(self) -> Budget | None:
        return self.budgets[self.slot] if self.slot < len(self.budgets) else None

    def _key(self, url: str, body: dict[str, Any]) -> Path:
        digest = hashlib.sha256(json.dumps([url, body], sort_keys=True).encode("utf-8")).hexdigest()
        return self.cache_dir / digest[:2] / f"{digest}.json"

    def _headers(self, headers: dict[str, str]) -> dict[str, str]:
        if not self.keys:
            return headers
        return {**headers, "Authorization": f"Bearer {self.keys[self.slot]}"}

    def _switch(self, reason: str) -> bool:
        """Move to the next key if there is one; log one line (never the key)."""
        if self.slot + 1 >= max(len(self.keys), 1):
            return False
        self.slot += 1
        print(f"switched to Groq key {self.slot + 1} at example {self.example_counter()}, reason: {reason}"
              + (f" ({self.label})" if self.label else ""), flush=True)
        return True

    async def post(self, url: str, headers: dict[str, str], body: dict[str, Any], timeout: float) -> dict[str, Any]:
        index = _sample.get()
        body = {**body, **self.extra_body.get(body.get("model", ""), {})}
        if index is not None:
            body = {**body, "seed": index}
        path = self._key(url, body)
        if path.exists():
            self.hits += 1
            cached = json.loads(path.read_text(encoding="utf-8"))
            self.last_slot = cached.get("key_slot", 1)
            return cached["response"]
        for attempt in range(8):
            if self.budget is not None:
                try:
                    await self.budget.before_call(estimate_tokens(body))
                except DailyLimitReached as exc:   # this key's own count says today is used up
                    reason = "requests per day" if "requests" in str(exc) else "tokens per day"
                    if self._switch(reason):
                        continue
                    raise
            try:
                response = await self.inner.post(url, self._headers(headers), body, timeout)
                break
            except LLMError as exc:
                text = str(exc)
                if "HTTP 429" not in text:
                    raise
                kind = daily_limit_kind(text)
                wait = retry_after_s(text) or 2 ** attempt * 5
                if kind is None and wait > self.MAX_SHORT_WAIT_S:
                    kind = "daily limit (long wait)"
                if kind is not None:
                    if self._switch(kind):
                        continue
                    raise DailyLimitReached(f"every key has reached its daily limit ({kind})") from exc
                await self.sleep(wait)            # per-minute limit: same key, wait and retry
        else:
            raise LLMError("still rate limited after 8 tries")
        self.misses += 1
        self.last_slot = self.slot + 1
        usage = response.get("usage") or {}
        if self.budget is not None:
            self.budget.after_call(int(usage.get("total_tokens") or estimate_tokens(body)))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"request": body, "response": response, "key_slot": self.last_slot}),
                        encoding="utf-8")
        return response

    def stream(self, url, headers, body, timeout):   # not used for data building
        return self.inner.stream(url, headers, body, timeout)


def teacher_client(model: str = DEFAULT_TEACHER, *, cache_dir: Path = DEFAULT_CACHE, limits: Limits | None = None,
                   transport: Transport | None = None, use_budget: bool = True) -> LLMClient:
    """An LLMClient whose `judge`, `chat` and `qgen` roles all use the teacher
    model with no fallbacks, the app's judge settings, and the disk cache."""
    load_env()
    base: ModelConfig = load_config()
    ref = ModelRef.parse(model)
    if ref.provider not in base.providers:
        raise ValueError(f"unknown provider {ref.provider!r} in {model!r}")
    provider = base.providers[ref.provider]
    if provider.api_key_env and not provider.api_key(base.env):
        raise SystemExit(f"{provider.api_key_env} is not set. Add it to .env to use {model} as the teacher.")
    judge = base.role("judge")
    roles = {
        "judge": RoleConfig("judge", ref, (), temperature=judge.temperature, max_tokens=judge.max_tokens,
                            timeout_s=max(judge.timeout_s, 120)),
        "chat": RoleConfig("chat", ref, (), temperature=0.9, max_tokens=3_500, timeout_s=180),
        "qgen": RoleConfig("qgen", ref, (), temperature=0.7, max_tokens=300, timeout_s=120),
    }
    config = ModelConfig(providers=base.providers, roles=roles, env=base.env, pricing=base.pricing)
    keys = provider.api_keys(base.env) if provider.api_key_env else []
    slug = re.sub(r"[^A-Za-z0-9.]+", "-", model)
    budgets: list[Budget | None] = [
        # Limits are per model and per key; key 1 keeps the original file name.
        Budget(limits or Limits.from_env(), cache_dir / f"budget-{slug}{'' if i == 0 else f'-key{i + 1}'}.json")
        if use_budget and provider.api_key_env else None
        for i in range(max(len(keys), 1))]
    return LLMClient(config, transport=CachingTransport(transport or default_transport(), cache_dir,
                                                        extra_body=EXTRA_BODY, keys=keys, budgets=budgets,
                                                        label=ref.model))


def teacher_clients(models, **kwargs) -> list[LLMClient]:
    """One client per teacher model (each with its own budget and the shared cache)."""
    return [teacher_client(m, **kwargs) for m in models]
