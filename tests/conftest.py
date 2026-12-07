import asyncio
import json
import os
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

    async def stream(self, url, headers, body, timeout):
        """Stream the handler's reply as SSE: {"sse": [lines]} as given, a
        chat reply split into chunks, or an Exception raised before any line."""
        from tests.fakes import sse_lines

        self.calls.append((url, body, headers))
        result = self.handler(url, body)
        if isinstance(result, Exception):
            raise result
        lines = result["sse"] if "sse" in result else sse_lines(result["choices"][0]["message"]["content"])
        for line in lines:
            if isinstance(line, Exception):
                raise line
            yield line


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


@pytest.fixture
def api(tmp_path):
    """Fresh API app modules on a temp SQLite database and a temp storage dir
    (skipped when the API dependencies are not installed)."""
    pytest.importorskip("fastapi")
    pytest.importorskip("aiosqlite")
    api_dir = str(ROOT / "apps" / "api")
    if api_dir not in sys.path:
        sys.path.insert(0, api_dir)
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{tmp_path}/test.db"
    os.environ["STORAGE_DIR"] = str(tmp_path / "storage")
    os.environ["JWT_SECRET"] = "test-secret-" + "x" * 40
    os.environ["AUDIO_RETENTION_DAYS"] = "30"
    os.environ.pop("REDIS_URL", None)
    for mod in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[mod]

    from app import jobs, models
    from app.db import Base, SessionLocal, engine
    from app.services import retention
    from app.services.storage import storage

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    yield {"models": models, "SessionLocal": SessionLocal, "retention": retention, "storage": storage,
           "jobs": jobs, "engine": engine}
    asyncio.run(engine.dispose())
    os.environ.pop("AUDIO_RETENTION_DAYS", None)


@pytest.fixture(autouse=True)
def _no_real_speech_streaming(monkeypatch):
    """Tests never load real Whisper models for live transcription; the
    streaming tests use a fake engine instead (tests/fake_whisper.py)."""
    monkeypatch.setenv("WHISPER_STREAMING", "0")
    monkeypatch.setenv("WHISPER_MIN_SEGMENT_S", "3")   # the fake answers have 4 s pieces
