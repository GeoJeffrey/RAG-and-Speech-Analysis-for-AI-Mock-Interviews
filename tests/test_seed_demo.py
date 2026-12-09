"""The public demo: apps/api/seed_demo.py and the protected demo account (no models)."""
import asyncio
import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("aiosqlite")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "api"))


def test_fixture_evidence_is_quoted_from_the_answers():
    from core.scoring.judge import evidence_in_answer
    from core.scoring.rubrics import rubric_for
    from seed_demo import load_fixture

    data = load_fixture()
    assert len(data["turns"]) >= 5 and data["report"]["practice_next"] and len(data["history"]) >= 2
    for t in [*data["turns"], *(t for h in data["history"] for t in h["turns"])]:
        assert set(t["scores"]) == set(rubric_for(t["question_type"]).names), t["question"]
        for name, (score, evidence, reason) in t["scores"].items():
            assert 1 <= score <= 5 and reason
            assert not evidence or evidence_in_answer(evidence, t["answer"]), (name, evidence)
        if t.get("grounding"):
            source = data["resume"] if t["grounding_source"] == "resume" else data["jd"]
            assert t["grounding"] in source, t["grounding"]


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{tmp_path}/demo.db"
    os.environ["STORAGE_DIR"] = str(tmp_path / "storage")
    os.environ["JWT_SECRET"] = "test-secret-" + "x" * 40
    os.environ["DEMO_EMAIL"] = "Demo@Example.com"
    os.environ["DEMO_PASSWORD"] = "demo-pass-123"
    os.environ.pop("REDIS_URL", None)
    for mod in [m for m in sys.modules if m == "app" or m.startswith("app.") or m == "seed_demo"]:
        del sys.modules[mod]
    from app.settings import get_settings
    get_settings.cache_clear()

    from core.llm import LLMClient, load_config

    class _NoModels:   # every model call fails at once: the report narrative falls back, then the seed sets it
        async def post(self, url, headers, body, timeout):
            raise ConnectionError("no model server in tests")

        async def stream(self, url, headers, body, timeout):
            raise ConnectionError("no model server in tests")
            yield ""   # pragma: no cover

    import app.services.llm as llm_service
    llm_service.get_llm.cache_clear()
    monkeypatch.setattr(llm_service, "LLMClient", lambda cfg: LLMClient(load_config(env={}), transport=_NoModels()))
    import app.main  # noqa: F401  (registers every model on Base before create_all)
    from app.db import Base, engine

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    yield
    for k in ("DEMO_EMAIL", "DEMO_PASSWORD"):
        os.environ.pop(k, None)
    get_settings.cache_clear()


def test_seed_creates_a_finished_interview_the_app_can_show(app_env):
    import httpx

    import seed_demo
    from app.main import app

    first = asyncio.run(seed_demo.seed())
    assert first.startswith("created demo account demo@example.com")
    assert "already exists" in asyncio.run(seed_demo.seed())            # safe on every start

    async def flow():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            r = await c.post("/auth/login", json={"email": "demo@example.com", "password": "demo-pass-123"})
            assert r.status_code == 200, r.text
            h = {"Authorization": f"Bearer {r.json()['access_token']}"}
            sessions = (await c.get("/sessions", headers=h)).json()   # newest first
            assert len(sessions) == 4 and all(s["status"] == "completed" for s in sessions)
            scores = [s["overall_score"] for s in reversed(sessions)]
            assert scores == sorted(scores), scores                             # the dashboard shows a rising trend
            sid = sessions[0]["id"]
            report = (await c.get(f"/sessions/{sid}/report", headers=h)).json()
            assert report["status"] == "completed" and 0 < report["overall"] < 100
            body = report["report"]
            assert body["summary"].startswith("Your strongest answers were about work you had measured")
            assert len(body["practice_next"]) == 3 and set(body["criteria"]) >= {"relevance", "depth"}
            assert body["speech"]["avg_wpm"] and body["skills"]
            assert len(report["turns"]) == 6 and any(t["is_followup"] for t in report["turns"])
            assert all(t["criteria"] and t["signals"] for t in report["turns"])
            verified = [c for t in report["turns"] for c in t["criteria"] if c["evidence"]]
            assert verified
            overalls = [t["overall"] for t in report["turns"] if not t["is_followup"]]
            assert len(set(overalls)) == len(overalls) and max(overalls) - min(overalls) >= 30   # varied answers
            hedged = [t for t in report["turns"] if t["signals"]["hedges"]]
            assert hedged and hedged[0]["signals"]["fillers"]                   # counted from the transcript
            pdf = await c.get(f"/sessions/{sid}/report.pdf", headers=h)
            assert pdf.status_code == 200 and pdf.content[:5] == b"%PDF-"
            progress = (await c.get("/progress", headers=h)).json()
            assert progress["skills"]                                    # skill history for the dashboard
            plan = (await c.get("/practice", headers=h)).json()
            assert plan["items"]                                         # weak skills are on the practice plan
            docs = (await c.get("/documents", headers=h)).json()
            assert {d["kind"] for d in docs} == {"resume", "jd"} and all(d["status"] == "ready" for d in docs)
            # The shared account cannot be deleted by visitors.
            assert (await c.delete("/me/data", headers=h)).status_code == 403
            return sid

    sid = asyncio.run(flow())
    again = asyncio.run(seed_demo.seed(reset=True))                      # undo visitors' changes
    assert again.startswith("created demo account")

    async def after_reset():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            r = await c.post("/auth/login", json={"email": "demo@example.com", "password": "demo-pass-123"})
            h = {"Authorization": f"Bearer {r.json()['access_token']}"}
            sessions = (await c.get("/sessions", headers=h)).json()
            assert len(sessions) == 4 and sessions[0]["id"] != sid

    asyncio.run(after_reset())


def test_other_accounts_can_still_be_deleted(app_env):
    import httpx

    from app.main import app

    async def flow():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            r = await c.post("/auth/register", json={"email": "someone@example.com", "password": "password123",
                                                     "consent": True})
            h = {"Authorization": f"Bearer {r.json()['access_token']}"}
            assert (await c.delete("/me/data", headers=h)).status_code == 204

    asyncio.run(flow())


def test_short_postgres_urls_get_the_async_driver(monkeypatch):
    from app.settings import get_settings

    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@db.example.com:5432/app")
    get_settings.cache_clear()
    try:
        assert get_settings().database_url == "postgresql+asyncpg://u:p@db.example.com:5432/app"
    finally:
        get_settings.cache_clear()


def test_render_blueprint_points_at_real_files_and_uses_groq():
    import yaml

    bp = yaml.safe_load((ROOT / "render.yaml").read_text(encoding="utf-8"))
    api, web = bp["services"]
    assert (ROOT / api["dockerfilePath"]).exists() and api["dockerCommand"] == "sh start.sh"
    assert (ROOT / "apps" / "api" / "start.sh").exists() and (ROOT / web["rootDir"] / "package.json").exists()
    env = {e["key"]: e for e in api["envVars"]}
    assert all(env[f"LLM_{r}_MODEL"]["value"].startswith("groq/") for r in ("CHAT", "QGEN", "JUDGE"))
    assert env["GROQ_API_KEY"]["sync"] is False and "value" not in env["GROQ_API_KEY"]   # never in the repo
    assert env["DATABASE_URL"]["fromDatabase"]["name"] == bp["databases"][0]["name"]
    assert any(e["key"] == "NEXT_PUBLIC_API_URL" for e in web["envVars"])


def test_seed_script_runs_on_its_own(tmp_path):
    """As start.sh runs it: a fresh SQLite database, then a second run that skips, then --reset.
    No model is reachable (no Groq key, no Ollama), so nothing is loaded or called."""
    import subprocess

    env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{tmp_path}/standalone.db",
           "JWT_SECRET": "test-secret-" + "x" * 40, "DEMO_EMAIL": "demo@example.com", "GROQ_API_KEY": "",
           "OLLAMA_BASE_URL": "http://127.0.0.1:9/v1", "PYTHONIOENCODING": "utf-8"}
    script = ROOT / "apps" / "api" / "seed_demo.py"
    run = lambda *a: subprocess.run([sys.executable, str(script), *a], env=env, capture_output=True,  # noqa: E731
                                    text=True, timeout=180, cwd=tmp_path)
    first = run()
    assert first.returncode == 0, first.stderr[-2000:]
    assert "created demo account demo@example.com" in first.stdout
    assert "already exists" in run().stdout
    assert "created demo account" in run("--reset").stdout
