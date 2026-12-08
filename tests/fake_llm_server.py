"""Tiny OpenAI-compatible model server for the browser (Playwright) test.

Serves POST /v1/chat/completions (plain or "stream": true, as server-sent
events) and POST /v1/embeddings with the same fake
replies as the API test (tests/fakes.py), plus GET /health. Standard library
only. Point the API at it with OLLAMA_BASE_URL=http://127.0.0.1:<port>/v1.

    python tests/fake_llm_server.py          # port from FAKE_LLM_PORT, default 11999
"""
from __future__ import annotations

import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    from .fakes import fake_model, fake_stream
except ImportError:   # run as a script: tests/ is on sys.path
    from fakes import fake_model, fake_stream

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
            if body.get("stream"):
                self._stream(fake_stream(self.path, body))
            else:
                self._send(200, fake_model(self.path, body))
        except Exception as exc:   # report, never crash the server
            self._send(400, {"error": str(exc)})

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
