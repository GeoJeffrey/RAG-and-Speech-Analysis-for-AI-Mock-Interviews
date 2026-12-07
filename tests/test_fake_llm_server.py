"""The fake model server used by the Playwright test answers like a real
OpenAI-compatible endpoint, through the project's own LLM client."""
import asyncio
import threading
import urllib.request

from core.llm import LLMClient, load_config
from core.scoring import rubric_for, score_answer

from .fake_llm_server import make_server


def test_fake_server_serves_chat_and_embeddings():
    server = make_server(0)   # any free port
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with urllib.request.urlopen(f"{base}/health", timeout=5) as r:
            assert r.status == 200

        client = LLMClient(load_config(env={"OLLAMA_BASE_URL": f"{base}/v1"}))

        async def calls():
            vectors = await client.embed(["python fastapi", "sql indexes"])
            result = await score_answer(client, rubric_for("technical"), "What is an index?",
                                        "An index is a sorted structure that speeds up lookups.", samples=1)
            return vectors, result

        vectors, result = asyncio.run(calls())
        assert len(vectors) == 2 and len(vectors[0]) == 768
        assert result.status == "ok" and result.overall == 75.0
    finally:
        server.shutdown()
        server.server_close()


def test_both_transports_stream_from_the_fake_server():
    from core.llm.client import HttpxTransport, UrllibTransport

    from .fakes import ACK_REPLY

    server = make_server(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}/v1"
    messages = [{"role": "system", "content": "Reply with ONE short, natural sentence that acknowledges what they said"},
                {"role": "user", "content": "..."}]
    try:
        for transport in (HttpxTransport(), UrllibTransport()):
            client = LLMClient(load_config(env={"OLLAMA_BASE_URL": base}), transport=transport)

            async def run():
                return [p async for p in client.chat_stream("chat", messages)]

            pieces = asyncio.run(run())
            assert "".join(pieces) == ACK_REPLY and len(pieces) > 1, type(transport).__name__
    finally:
        server.shutdown()
        server.server_close()
