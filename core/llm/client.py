"""One client for every model call.

All supported providers (Ollama, Groq, OpenAI, Gemini, Anthropic) expose an
OpenAI-compatible `/chat/completions` and `/embeddings` API, so a single small
HTTP client covers them. Calls name a ROLE; the config decides which model
serves it, and the client falls through to the next candidate on failure.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from .config import ModelConfig, ModelRef, Provider, load_config
from .jsonio import JSONExtractError, extract_json

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

# Reasoning models (e.g. Qwen3 family) may emit <think>...</think> before the answer.
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def strip_reasoning(text: str) -> str:
    return _THINK.sub("", text).strip()


class ThinkFilter:
    """Removes <think>...</think> from streamed text, even when a tag is split
    across chunks: a possible partial tag at the end of a chunk is held back
    until the next chunk shows whether it is one."""

    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self) -> None:
        self._buf = ""
        self._inside = False

    @staticmethod
    def _partial_tail(text: str, tag: str) -> int:
        """Length of the longest end of `text` that is a start of `tag`."""
        low = text.lower()
        for k in range(min(len(tag) - 1, len(text)), 0, -1):
            if low.endswith(tag[:k]):
                return k
        return 0

    def feed(self, chunk: str) -> str:
        self._buf += chunk
        out: list[str] = []
        while True:
            low = self._buf.lower()
            if self._inside:
                i = low.find(self.CLOSE)
                if i < 0:
                    self._buf = self._buf[len(self._buf) - self._partial_tail(self._buf, self.CLOSE):]
                    break
                self._buf, self._inside = self._buf[i + len(self.CLOSE):], False
            else:
                i = low.find(self.OPEN)
                if i < 0:
                    keep = self._partial_tail(self._buf, self.OPEN)
                    out.append(self._buf[: len(self._buf) - keep])
                    self._buf = self._buf[len(self._buf) - keep:]
                    break
                out.append(self._buf[:i])
                self._buf, self._inside = self._buf[i + len(self.OPEN):], True
        return "".join(out)

    def flush(self) -> str:
        rest = "" if self._inside else self._buf
        self._buf = ""
        return rest


class _StreamDone(Exception):
    pass


def parse_sse_line(line: str) -> tuple[str, dict[str, Any] | None]:
    """One line of an OpenAI-compatible SSE stream -> (text delta, usage or None).
    Raises _StreamDone at "data: [DONE]"; non-data lines give ("", None)."""
    line = line.strip()
    if not line.startswith("data:"):
        return "", None
    payload = line[5:].strip()
    if payload == "[DONE]":
        raise _StreamDone
    data = json.loads(payload)
    if "error" in data:
        raise LLMError(f"stream error: {data['error']}")
    choices = data.get("choices") or []
    delta = (choices[0].get("delta") or {}).get("content") if choices else None
    return delta or "", data.get("usage")


class LLMError(RuntimeError):
    """Raised when every candidate model for a role failed."""


class Transport(Protocol):
    async def post(self, url: str, headers: dict[str, str], body: dict[str, Any], timeout: float) -> dict[str, Any]:
        ...

    def stream(self, url: str, headers: dict[str, str], body: dict[str, Any],
               timeout: float) -> AsyncIterator[str]:
        """POST and yield the response body line by line (server-sent events)."""
        ...


class UrllibTransport:
    """Dependency-free transport (stdlib), used when httpx is not installed."""

    async def post(self, url: str, headers: dict[str, str], body: dict[str, Any], timeout: float) -> dict[str, Any]:
        def _send() -> dict[str, Any]:
            req = urllib.request.Request(
                url,
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json", **headers},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")[:300]
                raise LLMError(f"HTTP {exc.code} from {url}: {detail}") from exc

        return await asyncio.to_thread(_send)

    async def stream(self, url: str, headers: dict[str, str], body: dict[str, Any],
                     timeout: float) -> AsyncIterator[str]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[Any] = asyncio.Queue()
        end = object()

        def _read() -> None:
            req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                         headers={"Content-Type": "application/json", **headers})
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    for raw in resp:
                        loop.call_soon_threadsafe(queue.put_nowait, raw.decode("utf-8", "replace"))
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")[:300]
                loop.call_soon_threadsafe(queue.put_nowait, LLMError(f"HTTP {exc.code} from {url}: {detail}"))
            except Exception as exc:
                loop.call_soon_threadsafe(queue.put_nowait, exc)
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, end)

        reader = asyncio.ensure_future(asyncio.to_thread(_read))
        try:
            while (item := await queue.get()) is not end:
                if isinstance(item, BaseException):
                    raise item
                yield item
        finally:
            reader.cancel()


class HttpxTransport:
    def __init__(self) -> None:
        import httpx  # imported lazily so core/ has no hard dependency

        self._client = httpx.AsyncClient()

    async def post(self, url: str, headers: dict[str, str], body: dict[str, Any], timeout: float) -> dict[str, Any]:
        resp = await self._client.post(url, headers=headers, json=body, timeout=timeout)
        if resp.status_code >= 400:
            raise LLMError(f"HTTP {resp.status_code} from {url}: {resp.text[:300]}")
        return resp.json()

    async def stream(self, url: str, headers: dict[str, str], body: dict[str, Any],
                     timeout: float) -> AsyncIterator[str]:
        async with self._client.stream("POST", url, headers=headers, json=body, timeout=timeout) as resp:
            if resp.status_code >= 400:
                detail = (await resp.aread()).decode("utf-8", "replace")[:300]
                raise LLMError(f"HTTP {resp.status_code} from {url}: {detail}")
            async for line in resp.aiter_lines():
                yield line


def default_transport() -> Transport:
    try:
        return HttpxTransport()
    except ImportError:
        return UrllibTransport()


@dataclass
class ChatResult:
    text: str
    model: str
    role: str
    latency_ms: int
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    attempts: list[str] = field(default_factory=list)


@dataclass
class CallRecord:
    """One attempt at one model, reported to LLMClient.on_call (tracing, cost)."""
    role: str
    model: str                      # "provider/model"
    provider: str
    prompt_tokens: int | None
    completion_tokens: int | None
    latency_ms: int
    ok: bool
    error: str | None = None
    local: bool = False             # served by a provider without an API key (costs nothing)
    stream: bool = False


class LLMClient:
    def __init__(self, config: ModelConfig | None = None, transport: Transport | None = None,
                 on_call: Callable[[CallRecord], Awaitable[None]] | None = None) -> None:
        self.config = config or load_config()
        self.transport = transport or default_transport()
        # Optional async hook called after every model attempt (failed ones included).
        self.on_call = on_call

    async def _report(self, provider: Provider, ref: ModelRef, role: str, started: float, *, ok: bool,
                      usage: dict[str, Any] | None = None, error: str | None = None, stream: bool = False) -> None:
        if self.on_call is None:
            return
        usage = usage or {}
        record = CallRecord(
            role=role, model=str(ref), provider=provider.name,
            prompt_tokens=usage.get("prompt_tokens"), completion_tokens=usage.get("completion_tokens"),
            latency_ms=int((time.perf_counter() - started) * 1000), ok=ok, error=(error or None) and error[:500],
            local=provider.api_key_env is None, stream=stream,
        )
        try:
            await self.on_call(record)
        except Exception as exc:   # tracing must never break a model call
            log.warning("on_call hook failed: %s", exc)

    # ── internals ───────────────────────────────────────────────────────────
    def _headers(self, provider: Provider) -> dict[str, str]:
        key = provider.api_key(self.config.env)
        return {"Authorization": f"Bearer {key}"} if key else {}

    def _candidates(self, role: str) -> list[tuple[Provider, ModelRef]]:
        candidates = self.config.available_candidates(role)
        if not candidates:
            raise LLMError(
                f"No usable model for role {role!r}: every configured provider needs an API key "
                "that is not set. Add a local Ollama model to config/models.yaml or set a key."
            )
        return candidates

    # ── chat ────────────────────────────────────────────────────────────────
    async def chat(
        self,
        role: str,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
    ) -> ChatResult:
        cfg = self.config.role(role)
        errors: list[str] = []
        for provider, ref in self._candidates(role):
            body: dict[str, Any] = {
                "model": ref.model,
                "messages": messages,
                "temperature": cfg.temperature if temperature is None else temperature,
                "max_tokens": max_tokens or cfg.max_tokens,
                "stream": False,
            }
            if json_mode and provider.json_mode:
                body["response_format"] = {"type": "json_object"}
            if cfg.reasoning_effort:
                body["reasoning_effort"] = cfg.reasoning_effort
            started = time.perf_counter()
            try:
                data = await self.transport.post(
                    f"{provider.base_url}/chat/completions", self._headers(provider), body, cfg.timeout_s
                )
                text = strip_reasoning(data["choices"][0]["message"]["content"] or "")
            except Exception as exc:  # network, HTTP, malformed response
                log.warning("model %s failed for role %s: %s", ref, role, exc)
                errors.append(f"{ref}: {exc}")
                await self._report(provider, ref, role, started, ok=False, error=str(exc))
                continue
            usage = data.get("usage") or {}
            await self._report(provider, ref, role, started, ok=True, usage=usage)
            return ChatResult(
                text=text,
                model=str(ref),
                role=role,
                latency_ms=int((time.perf_counter() - started) * 1000),
                prompt_tokens=usage.get("prompt_tokens"),
                completion_tokens=usage.get("completion_tokens"),
                attempts=errors,
            )
        raise LLMError(f"All models failed for role {role!r}: {errors}")

    async def chat_stream(
        self,
        role: str,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> AsyncIterator[str]:
        """Stream the reply as text deltas (reasoning blocks removed). Falls
        through to the next candidate only if a model fails before its first
        token; a failure mid-reply raises LLMError, because the caller has
        already shown part of it."""
        cfg = self.config.role(role)
        errors: list[str] = []
        for provider, ref in self._candidates(role):
            body: dict[str, Any] = {
                "model": ref.model,
                "messages": messages,
                "temperature": cfg.temperature if temperature is None else temperature,
                "max_tokens": max_tokens or cfg.max_tokens,
                "stream": True,
                "stream_options": {"include_usage": True},
            }
            if cfg.reasoning_effort:   # same as chat(): "none" keeps a reasoning model from thinking before the first word
                body["reasoning_effort"] = cfg.reasoning_effort
            think, sent, leading = ThinkFilter(), False, True
            started, usage = time.perf_counter(), None
            try:
                async for line in self.transport.stream(
                    f"{provider.base_url}/chat/completions", self._headers(provider), body, cfg.timeout_s
                ):
                    try:
                        delta, chunk_usage = parse_sse_line(line)
                    except _StreamDone:
                        break
                    usage = chunk_usage or usage
                    piece = think.feed(delta)
                    if leading:   # drop whitespace left where a <think> block was
                        piece = piece.lstrip()
                        leading = not piece
                    if piece:
                        sent = True
                        yield piece
                tail = think.flush()
                if leading:
                    tail = tail.lstrip()
                if tail:
                    sent = True
                    yield tail
                if not sent:
                    raise LLMError("empty reply")
                await self._report(provider, ref, role, started, ok=True, usage=usage, stream=True)
                return
            except Exception as exc:
                await self._report(provider, ref, role, started, ok=False, usage=usage, error=str(exc), stream=True)
                if sent:
                    raise LLMError(f"model {ref} failed mid-reply for role {role!r}: {exc}") from exc
                log.warning("model %s failed for role %s (stream): %s", ref, role, exc)
                errors.append(f"{ref}: {exc}")
        raise LLMError(f"All models failed for role {role!r}: {errors}")

    async def chat_json(
        self,
        role: str,
        messages: list[dict[str, str]],
        schema: type[T],
        *,
        retries: int = 1,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[T, ChatResult]:
        """Chat and parse the reply into `schema`. On invalid JSON, retry once
        with the validation error shown to the model."""
        convo = list(messages)
        last_error: Exception | None = None
        for _ in range(retries + 1):
            result = await self.chat(
                role, convo, temperature=temperature, max_tokens=max_tokens, json_mode=True
            )
            try:
                return schema.model_validate(extract_json(result.text)), result
            except (JSONExtractError, ValidationError) as exc:
                last_error = exc
                convo = convo + [
                    {"role": "assistant", "content": result.text},
                    {
                        "role": "user",
                        "content": "That reply was not valid. Error: "
                        f"{str(exc)[:500]}\nReply again with ONLY a JSON object matching the schema.",
                    },
                ]
        raise LLMError(f"Model output for role {role!r} never matched {schema.__name__}: {last_error}")

    # ── embeddings ──────────────────────────────────────────────────────────
    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        cfg = self.config.role("embed")
        errors: list[str] = []
        for provider, ref in self._candidates("embed"):
            body: dict[str, Any] = {"model": ref.model, "input": texts}
            started = time.perf_counter()
            try:
                data = await self.transport.post(
                    f"{provider.base_url}/embeddings", self._headers(provider), body, cfg.timeout_s
                )
                items = sorted(data["data"], key=lambda d: d.get("index", 0))
                vectors = [list(map(float, item["embedding"])) for item in items]
            except Exception as exc:
                errors.append(f"{ref}: {exc}")
                await self._report(provider, ref, "embed", started, ok=False, error=str(exc))
                continue
            if cfg.dimensions and vectors and len(vectors[0]) != cfg.dimensions:
                errors.append(f"{ref}: returned {len(vectors[0])} dims, config expects {cfg.dimensions}")
                await self._report(provider, ref, "embed", started, ok=False, error=errors[-1])
                continue
            await self._report(provider, ref, "embed", started, ok=True, usage=data.get("usage"))
            return vectors
        raise LLMError(f"All embedding models failed: {errors}")
