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
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from .config import ModelConfig, ModelRef, Provider, load_config
from .jsonio import JSONExtractError, extract_json

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

# Reasoning models (e.g. Qwen3 family) may emit <think>...</think> before the answer.
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def strip_reasoning(text: str) -> str:
    return _THINK.sub("", text).strip()


class LLMError(RuntimeError):
    """Raised when every candidate model for a role failed."""


class Transport(Protocol):
    async def post(self, url: str, headers: dict[str, str], body: dict[str, Any], timeout: float) -> dict[str, Any]:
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


class HttpxTransport:
    def __init__(self) -> None:
        import httpx  # imported lazily so core/ has no hard dependency

        self._client = httpx.AsyncClient()

    async def post(self, url: str, headers: dict[str, str], body: dict[str, Any], timeout: float) -> dict[str, Any]:
        resp = await self._client.post(url, headers=headers, json=body, timeout=timeout)
        if resp.status_code >= 400:
            raise LLMError(f"HTTP {resp.status_code} from {url}: {resp.text[:300]}")
        return resp.json()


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


class LLMClient:
    def __init__(self, config: ModelConfig | None = None, transport: Transport | None = None) -> None:
        self.config = config or load_config()
        self.transport = transport or default_transport()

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
            started = time.perf_counter()
            try:
                data = await self.transport.post(
                    f"{provider.base_url}/chat/completions", self._headers(provider), body, cfg.timeout_s
                )
                text = strip_reasoning(data["choices"][0]["message"]["content"] or "")
            except Exception as exc:  # network, HTTP, malformed response
                log.warning("model %s failed for role %s: %s", ref, role, exc)
                errors.append(f"{ref}: {exc}")
                continue
            usage = data.get("usage") or {}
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
            try:
                data = await self.transport.post(
                    f"{provider.base_url}/embeddings", self._headers(provider), body, cfg.timeout_s
                )
                items = sorted(data["data"], key=lambda d: d.get("index", 0))
                vectors = [list(map(float, item["embedding"])) for item in items]
            except Exception as exc:
                errors.append(f"{ref}: {exc}")
                continue
            if cfg.dimensions and vectors and len(vectors[0]) != cfg.dimensions:
                errors.append(f"{ref}: returned {len(vectors[0])} dims, config expects {cfg.dimensions}")
                continue
            return vectors
        raise LLMError(f"All embedding models failed: {errors}")
