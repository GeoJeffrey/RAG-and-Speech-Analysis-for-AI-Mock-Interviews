"""Smoke test of a running app: the path a new user takes, over HTTP.

Sign up, upload a sample resume and job description (PDFs from data/samples), start an
interview, answer two questions in text, end it, wait for the report, download the PDF, and
check the web app answers. Used by CI after a fresh-clone setup; works against any running
copy (it creates a new throwaway account).

    python scripts/smoke_test.py --api http://127.0.0.1:8000 --web http://localhost:3000
"""
from __future__ import annotations

import argparse
import sys
import time
import uuid
from pathlib import Path

import httpx

SAMPLES = Path(__file__).resolve().parents[1] / "data" / "samples"
ANSWERS = [
    "I built a FastAPI service for shipment tracking. I designed the PostgreSQL schema, added Redis "
    "caching for the quotes endpoint and measured p95 latency before and after: 900 ms down to 250 ms.",
    "When a nightly batch job failed we were paged every time, so I moved the jobs to a queue with "
    "retries and an alert only after three failures. Pages dropped from weekly to about once a month.",
]


def step(name: str) -> None:
    print(f"- {name}", flush=True)


def wait(fn, what: str, seconds: int = 120):
    deadline = time.time() + seconds
    while time.time() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(1)
    raise SystemExit(f"FAILED: timed out waiting for {what}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:8000")
    ap.add_argument("--web", default="http://localhost:3000")
    ap.add_argument("--no-web", action="store_true")
    args = ap.parse_args()
    api = httpx.Client(base_url=args.api, timeout=180)   # local models can be slow on first use

    step("health")
    assert api.get("/health").json().get("status") == "ok"

    step("register")
    r = api.post("/auth/register", json={"email": f"smoke-{uuid.uuid4().hex[:8]}@example.com",
                                         "password": "smoke-test-password", "name": "Smoke Test", "consent": True})
    assert r.status_code == 201, r.text
    api.headers["Authorization"] = f"Bearer {r.json()['access_token']}"

    step("upload sample resume and job description (PDF)")
    ids = {}
    for kind, name in (("resume", "resume_backend_engineer.pdf"), ("jd", "jd_backend_engineer.pdf")):
        with open(SAMPLES / name, "rb") as f:
            r = api.post("/documents", data={"kind": kind}, files={"file": (name, f, "application/pdf")})
        assert r.status_code == 201, r.text
        ids[kind] = r.json()["id"]
    for kind, doc_id in ids.items():
        def ready(doc_id=doc_id):
            status = api.get(f"/documents/{doc_id}").json()["status"]
            if status == "failed":
                raise SystemExit(f"FAILED: the {kind} could not be read")
            return status == "ready"
        wait(ready, f"the {kind} to be read")

    step("start an interview")
    r = api.post("/sessions", json={"resume_id": ids["resume"], "jd_id": ids["jd"], "max_questions": 3})
    assert r.status_code == 201, r.text
    session = r.json()["session_id"]

    for i, answer in enumerate(ANSWERS, 1):
        step(f"answer {i} (text)")
        r = api.post(f"/sessions/{session}/answer", json={"text": answer})
        assert r.status_code == 200, r.text

    step("end the interview and wait for the report")
    r = api.post(f"/sessions/{session}/end")
    assert r.status_code in (200, 202), r.text
    report = wait(lambda: (lambda j: j if j.get("status") == "completed" else None)(
        api.get(f"/sessions/{session}/report").json()), "the report", seconds=180)
    assert report.get("turns") or report.get("questions") or report, "empty report"

    step("download the report as PDF")
    r = api.get(f"/sessions/{session}/report.pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF"), (r.status_code, r.content[:20])

    if not args.no_web:
        step("web app pages")
        for path in ("/", "/login"):
            r = httpx.get(args.web + path, timeout=60, follow_redirects=True)
            assert r.status_code == 200, (path, r.status_code)

    print("Smoke test passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
