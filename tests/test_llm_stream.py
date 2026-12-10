import asyncio
import json

import pytest

from core.llm import LLMError
from core.llm.client import ThinkFilter, parse_sse_line

from .fakes import sse_lines


def delta(text: str) -> str:
    return "data: " + json.dumps({"choices": [{"delta": {"content": text}}]})


def collect(client, role="chat"):
    async def run():
        return [piece async for piece in client.chat_stream(role, [{"role": "user", "content": "hi"}])]
    return asyncio.run(run())


def test_chunks_are_joined_and_done_stops_the_stream(make_client):
    lines = [": keep-alive comment", delta("Hello"), "", delta(", world."), "data: [DONE]", delta("never sent")]
    client, transport = make_client(lambda url, body: {"sse": lines})
    assert "".join(collect(client)) == "Hello, world."
    body = transport.calls[0][1]
    assert body["stream"] is True and body["stream_options"] == {"include_usage": True}


def test_think_blocks_are_removed_across_chunks(make_client):
    lines = [delta("<thi"), delta("nk>The user wants"), delta(" a greeting.</th"), delta("ink>\n\nHi "),
             delta("there<"), delta("b>!"), "data: [DONE]"]
    client, _ = make_client(lambda url, body: {"sse": lines})
    pieces = collect(client)
    assert "".join(pieces) == "Hi there<b>!"
    assert not any("think" in p or "greeting" in p for p in pieces)


def test_think_filter_unit():
    f = ThinkFilter()
    out = "".join(f.feed(x) for x in ["a<", "think>b</think", ">c<thinking"]) + f.flush()
    assert out == "ac<thinking"
    unfinished = ThinkFilter()
    assert unfinished.feed("x<think>never closed") == "x" and unfinished.flush() == ""


def test_falls_back_when_the_first_model_fails_before_any_token(make_client):
    def handler(url, body):
        if body["model"] == "broken:1b":
            return RuntimeError("connection refused")
        return {"sse": sse_lines("From the fallback.")}

    client, transport = make_client(handler, env={"LLM_CHAT_MODEL": "ollama/broken:1b"})
    assert "".join(collect(client)) == "From the fallback."
    assert [c[1]["model"] for c in transport.calls] == ["broken:1b", "qwen3.5:4b"]


def test_a_failure_after_the_first_token_is_not_retried(make_client):
    def handler(url, body):
        return {"sse": [delta("Half a sen"), RuntimeError("connection reset")]}

    client, transport = make_client(handler, env={"LLM_CHAT_MODEL": "ollama/flaky:1b"})
    with pytest.raises(LLMError, match="mid-reply"):
        collect(client)
    assert len(transport.calls) == 1          # no second model: part of the reply was already shown


def test_empty_stream_counts_as_a_failure(make_client):
    client, _ = make_client(lambda url, body: {"sse": [delta("<think>only thinking</think>"), "data: [DONE]"]})
    with pytest.raises(LLMError):
        collect(client)


def test_parse_sse_line():
    assert parse_sse_line("event: ping") == ("", None)
    assert parse_sse_line('data: {"choices": [], "usage": {"prompt_tokens": 3}}') == ("", {"prompt_tokens": 3})
    with pytest.raises(LLMError):
        parse_sse_line('data: {"error": {"message": "model not found"}}')


def test_reasoning_effort_is_sent_when_streaming(make_client):
    import dataclasses
    client, transport = make_client(lambda url, body: {"sse": [delta("Hi."), "data: [DONE]"]})
    roles = dict(client.config.roles)
    roles["chat"] = dataclasses.replace(roles["chat"], reasoning_effort="none")
    client.config = dataclasses.replace(client.config, roles=roles)
    assert "".join(collect(client)) == "Hi."
    assert transport.calls[0][1]["reasoning_effort"] == "none"
