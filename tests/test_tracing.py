import asyncio
import json
from types import SimpleNamespace

import pytest

from core.llm import CallRecord, load_config

from .conftest import chat_reply
from .fakes import sse_lines


def run(coro):
    return asyncio.run(coro)


# ── client hook ──────────────────────────────────────────────────────────────
def test_on_call_reports_every_attempt_with_tokens_and_latency(make_client):
    def handler(url, body):
        if body["model"] == "down:1b":
            return RuntimeError("connection refused")
        return chat_reply("hello")    # usage: 10 prompt / 5 completion tokens

    client, _ = make_client(handler, env={"LLM_CHAT_MODEL": "ollama/down:1b"})
    seen: list[CallRecord] = []

    async def hook(rec):
        seen.append(rec)

    client.on_call = hook
    assert run(client.chat("chat", [{"role": "user", "content": "hi"}])).text == "hello"
    assert [(r.model, r.ok) for r in seen] == [("ollama/down:1b", False), ("ollama/qwen3.5:4b", True)]
    ok = seen[1]
    assert (ok.role, ok.provider, ok.prompt_tokens, ok.completion_tokens, ok.local) == ("chat", "ollama", 10, 5, True)
    assert ok.latency_ms >= 0 and "connection refused" in seen[0].error


def test_on_call_for_streams_and_embeddings(make_client):
    def handler(url, body):
        if url.endswith("/embeddings"):
            return {"data": [{"index": 0, "embedding": [0.0] * 768}], "usage": {"prompt_tokens": 7}}
        return {"sse": sse_lines("Streamed reply.", usage={"prompt_tokens": 42, "completion_tokens": 3})}

    client, _ = make_client(handler)
    seen: list[CallRecord] = []

    async def hook(rec):
        seen.append(rec)

    client.on_call = hook

    async def go():
        "".join([p async for p in client.chat_stream("chat", [{"role": "user", "content": "x"}])])
        await client.embed(["text"])

    run(go())
    stream, embed = seen
    assert (stream.stream, stream.prompt_tokens, stream.completion_tokens, stream.ok) == (True, 42, 3, True)
    assert (embed.role, embed.prompt_tokens) == ("embed", 7)


def test_a_failing_hook_never_breaks_the_call(make_client):
    client, _ = make_client(lambda url, body: chat_reply("fine"))

    async def broken(rec):
        raise RuntimeError("tracing database down")

    client.on_call = broken
    assert run(client.chat("chat", [{"role": "user", "content": "hi"}])).text == "fine"


# ── pricing ──────────────────────────────────────────────────────────────────
def test_cost_maths():
    cfg = load_config(env={"USD_TO_INR": "84"})
    assert cfg.usd_to_inr == 84.0
    assert cfg.cost_usd("ollama/qwen3.5:9b", 10_000, 10_000) == 0.0           # local: free
    # groq/llama-3.3-70b-versatile: $0.59 per M input, $0.79 per M output
    assert cfg.cost_usd("groq/llama-3.3-70b-versatile", 2_000, 1_000) == pytest.approx((2_000 * 0.59 + 1_000 * 0.79) / 1e6)
    assert cfg.cost_usd("openai/some-unpriced-model", 100, 100) is None      # unknown, not 0
    assert cfg.cost_usd("groq/llama-3.1-8b-instant", None, None) == 0.0


# ── summaries (pure) ─────────────────────────────────────────────────────────
pytest.importorskip("fastapi")


def tracing_module():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))
    from app.services import tracing
    return tracing


def test_percentiles_and_latency_summary():
    t = tracing_module()
    assert t.percentile([], 50) is None
    assert t.percentile([100, 200, 300, 400], 50) == 250
    assert t.percentile([100, 200, 300, 400, 1000], 95) == pytest.approx(880)
    s = t.latency_summary([1200, 2400, None, 3600], [800, 900, None, 1000])
    assert s == {"turns": 3, "median_ms": 2400, "p95_ms": 3480, "first_word_median_ms": 900, "first_word_p95_ms": 990}


def test_usage_summary_sums_tokens_and_known_costs():
    t = tracing_module()
    call = lambda role, p, c, cost, ok=True, lat=100: SimpleNamespace(role=role, prompt_tokens=p, completion_tokens=c,
                                                                      cost_usd=cost, ok=ok, latency_ms=lat)
    rows = [call("chat", 100, 20, 0.0), call("judge", 1000, 200, 0.001), call("judge", 500, None, None, ok=False)]
    s = t.usage_summary(rows, usd_to_inr=85)
    assert (s["calls"], s["failed_calls"], s["prompt_tokens"], s["completion_tokens"]) == (3, 1, 1600, 220)
    assert s["cost_usd"] == 0.001 and s["cost_inr"] == 0.085 and s["cost_complete"] is False
    assert s["by_role"]["judge"]["calls"] == 2 and s["by_role"]["chat"]["tokens"] == 120


def test_langfuse_events_shape():
    t = tracing_module()
    rec = CallRecord(role="judge", model="groq/llama-3.3-70b-versatile", provider="groq", prompt_tokens=900,
                     completion_tokens=120, latency_ms=1500, ok=False, error="HTTP 500")
    trace, gen = t.langfuse_events(rec, {"session_id": "s-1", "user_id": "u-1", "turn_id": 7}, 0.0006)
    assert trace["type"] == "trace-create" and trace["body"]["id"] == "s-1" and trace["body"]["sessionId"] == "s-1"
    body = gen["body"]
    assert gen["type"] == "generation-create" and body["traceId"] == "s-1" and body["name"] == "judge"
    assert body["usage"] == {"input": 900, "output": 120, "unit": "TOKENS"}
    assert body["level"] == "ERROR" and body["metadata"]["turn_id"] == 7
    json.dumps([trace, gen])   # serialisable as sent


def test_langfuse_is_off_without_keys(monkeypatch):
    t = tracing_module()
    for k in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_HOST"):
        monkeypatch.delenv(k, raising=False)
    assert not t.langfuse_configured()
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk"), monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk")
    monkeypatch.setenv("LANGFUSE_HOST", "https://cloud.langfuse.com")
    assert t.langfuse_configured()
