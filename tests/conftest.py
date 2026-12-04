import json
import sys
from pathlib import Path
from typing import Any, Callable

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.llm.client import LLMClient  # noqa: E402
from core.llm.config import load_config  # noqa: E402


class FakeTransport:
    """Records requests and answers from a handler(url, body) -> dict | Exception."""

    def __init__(self, handler: Callable[[str, dict[str, Any]], Any]) -> None:
        self.handler = handler
        self.calls: list[tuple[str, dict[str, Any], dict[str, str]]] = []

    async def post(self, url, headers, body, timeout):
        self.calls.append((url, body, headers))
        result = self.handler(url, body)
        if isinstance(result, Exception):
            raise result
        return result


def chat_reply(content: str | dict) -> dict:
    if isinstance(content, dict):
        content = json.dumps(content)
    return {"choices": [{"message": {"content": content}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


@pytest.fixture
def make_client():
    def _make(handler, env: dict[str, str] | None = None) -> tuple[LLMClient, FakeTransport]:
        transport = FakeTransport(handler)
        config = load_config(env=env or {})
        return LLMClient(config=config, transport=transport), transport

    return _make
