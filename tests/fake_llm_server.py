"""Tiny OpenAI-compatible model server for the browser (Playwright) test.

Serves POST /v1/chat/completions (plain or "stream": true, as server-sent
events) and POST /v1/embeddings with the same fake
replies as the API test (tests/fakes.py), plus GET /health. Point the API at
it with OLLAMA_BASE_URL=http://127.0.0.1:<port>/v1.

With FAKE_LLM_DEMO=1 (only for the screenshots and README GIFs) the replies come
from the demo interview instead (tests/fake_demo.py), and GET /demo/answer?q=...
gives the capture specs the answer to type for the question on screen, and
GET /demo/documents the resume and job description to paste.

    python tests/fake_llm_server.py          # port from FAKE_LLM_PORT, default 11999
"""
from __future__ import annotations

import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

try:
    from .fakes import fake_model, fake_stream, sse_lines
except ImportError:   # run as a script: tests/ is on sys.path
    from fakes import fake_model, fake_stream, sse_lines

DEMO = os.getenv("FAKE_LLM_DEMO") == "1"
if DEMO:
    try:
        from . import fake_demo
    except ImportError:
        import fake_demo

ROUTES = ("/v1/chat/completions", "/v1/embeddings")


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, payload: dict) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _stream(self, lines: list[str]) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        for line in lines:
            self.wfile.write(line.encode() + b"\n")
            self.wfile.flush()
        self.close_connection = True

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/health":
            self._send(200, {"status": "ok"})
        elif DEMO and self.path == "/demo/documents":
            self._send(200, {"resume": fake_demo.demo()["data"]["resume"].strip(), "jd": fake_demo.demo()["data"]["jd"].strip()})
        elif DEMO and self.path.startswith("/demo/answer"):
            q = parse_qs(urlparse(self.path).query).get("q", [""])[0]
            self._send(200, fake_demo.answer_for(q))
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        delay_ms = int(os.getenv("FAKE_LLM_DELAY_MS", "0"))   # simulate model latency (load tests)
        if delay_ms > 0:
            time.sleep(delay_ms / 1000)
        if self.path not in ROUTES:
            self._send(404, {"error": f"unknown path {self.path}"})
            return
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            if DEMO and self._demo(body):
                return
            if body.get("stream"):
                self._stream(fake_stream(self.path, body))
            else:
                self._send(200, fake_model(self.path, body))
        except Exception as exc:   # report, never crash the server
            self._send(400, {"error": str(exc)})

    def _demo(self, body: dict) -> bool:
        """Answer from the demo interview; False when it has no reply for this request."""
        if self.path != "/v1/chat/completions":
            return False
        messages = body["messages"]
        system, user = messages[0]["content"], messages[-1]["content"]
        if body.get("stream") and "acknowledges what they said" in system:
            self._stream(sse_lines(fake_demo.ack(user)))
            return True
        content = fake_demo.reply(system, user, messages[1]["content"] if len(messages) > 1 else user)
        if content is None:
            return False
        text = json.dumps(content)
        if body.get("stream"):
            self._stream(sse_lines(text))
        else:
            self._send(200, {"choices": [{"message": {"content": text}}],
                             "usage": {"prompt_tokens": 400, "completion_tokens": 120}})
        return True

    def log_message(self, fmt: str, *args) -> None:
        if os.getenv("FAKE_LLM_VERBOSE"):
            super().log_message(fmt, *args)


def make_server(port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main() -> None:
    port = int(os.getenv("FAKE_LLM_PORT", "11999"))
    server = make_server(port)
    print(f"fake LLM server on http://127.0.0.1:{port}/v1", file=sys.stderr, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
