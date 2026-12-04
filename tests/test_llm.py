import asyncio

import pytest
from pydantic import BaseModel

from core.llm.client import LLMError, strip_reasoning
from core.llm.config import load_config
from core.llm.jsonio import JSONExtractError, extract_json

from .conftest import chat_reply


class Answer(BaseModel):
    ok: bool
    n: int


def test_no_keys_means_local_only():
    cfg = load_config(env={})
    chat = cfg.available_candidates("chat")
    assert [str(ref) for _, ref in chat] == ["ollama/qwen3.5:4b"]
    assert cfg.describe()["judge"]["mode"] == "local"


def test_api_key_enables_fallback_and_env_override():
    cfg = load_config(env={"GROQ_API_KEY": "k", "LLM_JUDGE_MODEL": "groq/llama-3.3-70b-versatile"})
    judge = [str(ref) for _, ref in cfg.available_candidates("judge")]
    assert judge[0] == "groq/llama-3.3-70b-versatile"
    assert "ollama/qwen3.5:9b" in judge
    assert cfg.describe()["judge"]["mode"] == "api"


def test_ollama_base_url_from_env():
    cfg = load_config(env={"OLLAMA_BASE_URL": "http://ollama:11434/v1"})
    assert cfg.providers["ollama"].base_url == "http://ollama:11434/v1"


def test_falls_back_to_next_model_on_error(make_client):
    def handler(url, body):
        if body["model"] == "qwen3.5:4b":
            return RuntimeError("ollama not running")
        return chat_reply("hello")

    client, transport = make_client(handler, env={"GROQ_API_KEY": "k"})
    result = asyncio.run(client.chat("chat", [{"role": "user", "content": "hi"}]))
    assert result.text == "hello"
    assert result.model == "groq/llama-3.1-8b-instant"
    assert transport.calls[1][2]["Authorization"] == "Bearer k"
    assert "ollama/qwen3.5:4b" in result.attempts[0]


def test_all_models_fail_raises(make_client):
    client, _ = make_client(lambda url, body: RuntimeError("down"))
    with pytest.raises(LLMError):
        asyncio.run(client.chat("chat", [{"role": "user", "content": "hi"}]))


def test_chat_json_retries_once_with_error_feedback(make_client):
    replies = iter([chat_reply("sure! here you go"), chat_reply('```json\n{"ok": true, "n": 3}\n```')])
    client, transport = make_client(lambda url, body: next(replies))
    parsed, _ = asyncio.run(client.chat_json("chat", [{"role": "user", "content": "x"}], Answer))
    assert parsed == Answer(ok=True, n=3)
    second_messages = transport.calls[1][1]["messages"]
    assert "not valid" in second_messages[-1]["content"]
    assert transport.calls[0][1]["response_format"] == {"type": "json_object"}


def test_embed_checks_dimensions(make_client):
    client, _ = make_client(lambda url, body: {"data": [{"index": 0, "embedding": [0.1] * 3}]})
    with pytest.raises(LLMError, match="dims"):
        asyncio.run(client.embed(["a"]))


def test_embed_returns_vectors_in_order(make_client):
    def handler(url, body):
        assert url.endswith("/embeddings")
        return {"data": [{"index": 1, "embedding": [2.0] * 768}, {"index": 0, "embedding": [1.0] * 768}]}

    client, _ = make_client(handler)
    vectors = asyncio.run(client.embed(["a", "b"]))
    assert vectors[0][0] == 1.0 and vectors[1][0] == 2.0


def test_extract_json_variants():
    assert extract_json('{"a": 1}') == {"a": 1}
    assert extract_json('Here:\n```json\n{"a": {"b": "}"}}\n```') == {"a": {"b": "}"}}
    assert extract_json('blah {"a": [1, 2]} trailing') == {"a": [1, 2]}
    with pytest.raises(JSONExtractError):
        extract_json("no json here")


def test_strip_reasoning():
    assert strip_reasoning("<think>hmm let me see</think>\n{\"a\":1}") == '{"a":1}'
