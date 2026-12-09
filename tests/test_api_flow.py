"""End-to-end API test: auth, data isolation, ingestion, a full interview and
the report, on SQLite with a fake model server. Skipped when the API
dependencies are not installed (pip install -r apps/api/requirements.txt)."""
import asyncio
import os
import sys
import uuid
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
pytest.importorskip("aiosqlite")

from .fakes import fake_model, fake_stream  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "api"))

RESUME = """# Asha Kumar
## Skills
Python, FastAPI, PostgreSQL, Docker, React
## Experience
Built a REST API in FastAPI serving 5,000 users; added caching that cut latency by 40%.
"""
JD = """Backend Engineer
Requirements: Python, REST APIs, SQL, system design.
Nice to have: AWS.
Good communication."""


CALLS: list[tuple[str, dict]] = []   # every request the API made to the fake model


class _Transport:
    async def post(self, url, headers, body, timeout):
        CALLS.append((url, body))
        return fake_model(url, body)

    async def stream(self, url, headers, body, timeout):
        CALLS.append((url, body))
        for line in fake_stream(url, body):
            yield line


@pytest.fixture
def client(tmp_path, monkeypatch):
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{tmp_path}/test.db"
    os.environ["STORAGE_DIR"] = str(tmp_path / "storage")
    os.environ["JWT_SECRET"] = "test-secret-" + "x" * 40
    os.environ.pop("REDIS_URL", None)
    for mod in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[mod]

    from core.llm import LLMClient, load_config

    import app.services.llm as llm_service
    llm_service.get_llm.cache_clear()
    CALLS.clear()
    monkeypatch.setattr(llm_service, "LLMClient", lambda cfg: LLMClient(load_config(env={}), transport=_Transport()))

    import httpx
    from app.db import Base, engine
    from app.main import app

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    transport = httpx.ASGITransport(app=app)
    return lambda: httpx.AsyncClient(transport=transport, base_url="http://test")


async def _register(c, email):
    r = await c.post("/auth/register", json={"email": email, "password": "password123", "consent": True})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_full_interview_flow_and_isolation(client):
    async def flow():
        async with client() as c:
            a = await _register(c, "a@example.com")
            b = await _register(c, "b@example.com")
            assert (await c.get("/me")).status_code == 401

            resume = (await c.post("/documents/text", headers=a, json={"kind": "resume", "text": RESUME})).json()
            jd = (await c.post("/documents/text", headers=a, json={"kind": "jd", "text": JD})).json()
            doc = (await c.get(f"/documents/{resume['id']}", headers=a)).json()
            assert doc["status"] == "ready", doc
            assert any(s["id"] == "python" for s in doc["skills"])

            # Another user cannot see or use A's documents.
            assert (await c.get(f"/documents/{resume['id']}", headers=b)).status_code == 404
            assert (await c.post("/sessions", headers=b, json={"resume_id": resume["id"], "jd_id": jd["id"]})).status_code == 404
            # Uploaded files are not publicly served.
            assert (await c.get("/uploads/anything.pdf")).status_code == 404

            start = await c.post("/sessions", headers=a, json={"resume_id": resume["id"], "jd_id": jd["id"],
                                                               "max_questions": 3, "round_type": "mixed"})
            assert start.status_code == 201, start.text
            body = start.json()
            sid = body["session_id"]
            assert body["first_turn"]["question_type"] == "behavioural"
            assert {m["id"] for m in body["skill_gap"]["missing"]} == {"cloud"}   # AWS is the only gap

            answer = ("In my last internship I built a FastAPI service for 5,000 users. I profiled slow "
                      "endpoints, added Redis caching and cut latency by 40 percent, then wrote tests for it.")
            done, steps = False, 0
            while not done:
                r = await c.post(f"/sessions/{sid}/answer", headers=a, json={"text": answer})
                assert r.status_code == 200, r.text
                done, steps = r.json()["done"], steps + 1
                assert steps <= 6
            assert (await c.post(f"/sessions/{sid}/answer", headers=a, json={"text": answer})).status_code == 409

            report = (await c.get(f"/sessions/{sid}/report", headers=a)).json()
            assert report["status"] == "completed"
            assert report["overall"] == 75.0
            assert (report["retrieval_mode"], report["judge_mode"]) == ("hybrid", "rubric")   # defaults
            assert all(t["score_status"] == "ok" for t in report["turns"])
            # A practice item may only name a skill that was asked in this session (the canned model
            # reply names "SQL", which was not, so the plain per-skill version is used instead).
            from app.services.interview import skill_names
            asked = {skill_names().get(t["skill"], t["skill"]) for t in report["turns"]}
            assert report["report"]["practice_next"], "expected a practice plan"
            assert {i["skill"] for i in report["report"]["practice_next"]} <= asked
            assert (await c.get(f"/sessions/{sid}/report", headers=b)).status_code == 404

            progress = (await c.get("/progress", headers=a)).json()
            assert progress["skills"] and progress["sessions"][0]["overall"] == 75.0

            assert (await c.delete("/me/data", headers=a)).status_code == 204
            assert (await c.get("/me", headers=a)).status_code == 401

    asyncio.run(flow())


def test_experiment_arms_no_retrieval_and_plain_judge(client):
    """retrieval_mode="none" + judge_mode="plain": the interview runs to the
    report, no resume/JD context reaches the model, and every score row
    records the arm that produced it."""
    async def flow():
        async with client() as c:
            a = await _register(c, "arms@example.com")
            resume = (await c.post("/documents/text", headers=a, json={"kind": "resume", "text": RESUME})).json()
            jd = (await c.post("/documents/text", headers=a, json={"kind": "jd", "text": JD})).json()
            start = await c.post("/sessions", headers=a, json={
                "resume_id": resume["id"], "jd_id": jd["id"], "max_questions": 3,
                "retrieval_mode": "none", "judge_mode": "plain"})
            assert start.status_code == 201, start.text
            sid = start.json()["session_id"]
            state = (await c.get(f"/sessions/{sid}", headers=a)).json()
            assert (state["retrieval_mode"], state["judge_mode"]) == ("none", "plain")
            assert (await c.post("/sessions", headers=a, json={
                "resume_id": resume["id"], "jd_id": jd["id"], "judge_mode": "fancy"})).status_code == 422

            answer = "I designed the schema, wrote the FastAPI endpoints and added tests for the caching layer."
            done, steps = False, 0
            while not done:
                r = await c.post(f"/sessions/{sid}/answer", headers=a, json={"text": answer})
                assert r.status_code == 200, r.text
                done, steps = r.json()["done"], steps + 1
                assert steps <= 6

            report = (await c.get(f"/sessions/{sid}/report", headers=a)).json()
            assert report["status"] == "completed"
            assert (report["retrieval_mode"], report["judge_mode"]) == ("none", "plain")
            assert report["overall"] == 66.7                          # fake plain judge says 7/10
            for t in report["turns"]:
                assert t["score_status"] == "ok"
                assert [(x["name"], x["score"]) for x in t["criteria"]] == [("overall", 7.0)]

        chats = [body for url, body in CALLS if url.endswith("/chat/completions")]
        writing = [b["messages"][1]["content"] for b in chats if _is_qgen(b)]
        phrasing = [b for b in chats if "Write what you say next" in b["messages"][0]["content"]]
        judging = [b for b in chats if "1 (very poor) to 10" in b["messages"][0]["content"]]
        assert writing and judging
        assert all("Job description lines about this skill:\nnone\n" in p and
                   "Resume lines about this skill:\nnone\n" in p for p in writing)
        assert all(b["messages"][-1]["content"].endswith("Relevant resume lines: none") for b in phrasing)
        assert all("Relevant job requirements: not provided" in b["messages"][-1]["content"] for b in judging)
        assert all(t["grounding"] is None for t in report["turns"])   # nothing to ground in
        assert not any("assessor" in b["messages"][0]["content"] for b in chats)   # rubric judge never ran

        from sqlalchemy import select

        from app.db import SessionLocal
        from app.models import TurnScore
        async with SessionLocal() as db:
            rows = (await db.execute(select(TurnScore))).scalars().all()
        assert rows and {(r.judge_mode, r.retrieval_mode) for r in rows} == {("plain", "none")}

    asyncio.run(flow())


def _is_qgen(body: dict) -> bool:
    return "You write interview questions" in body["messages"][0]["content"]


async def _run_interview(c, headers: dict, **create) -> tuple[str, dict, dict]:
    """Paste a resume and JD, run a whole session, return (id, state, report)."""
    resume = (await c.post("/documents/text", headers=headers, json={"kind": "resume", "text": RESUME})).json()
    jd = (await c.post("/documents/text", headers=headers, json={"kind": "jd", "text": JD})).json()
    start = await c.post("/sessions", headers=headers,
                         json={"resume_id": resume["id"], "jd_id": jd["id"], "max_questions": 4, **create})
    assert start.status_code == 201, start.text
    sid = start.json()["session_id"]
    answer = "I designed the schema, wrote the FastAPI endpoints and added tests for the caching layer."
    done, steps = False, 0
    while not done:
        r = await c.post(f"/sessions/{sid}/answer", headers=headers, json={"text": answer})
        assert r.status_code == 200, r.text
        done, steps = r.json()["done"], steps + 1
        assert steps <= 8
    state = (await c.get(f"/sessions/{sid}", headers=headers)).json()
    report = (await c.get(f"/sessions/{sid}/report", headers=headers)).json()
    assert report["status"] == "completed"
    return sid, state, report


def test_generated_questions_are_grounded_and_recorded(client):
    """question_source="generated" (the default): every question is written by
    the qgen model, grounded in a real resume/JD line, and stored as such."""
    async def flow():
        async with client() as c:
            a = await _register(c, "gen@example.com")
            sid, state, report = await _run_interview(c, a, role_title="Backend Engineer")

        assert state["question_source"] == report["question_source"] == "generated"
        assert report["overall"] == 75.0
        assert [t["question_source"] for t in report["turns"]] == ["generated"] * 4
        for t in report["turns"]:
            assert t["grounding"] and t["grounding_source"] in ("resume", "jd")
            source = RESUME if t["grounding_source"] == "resume" else JD
            assert t["grounding"].split(",")[0] in source                 # a real line, not invented
            assert t["grounding"] in t["question"]
        assert all(t["question"].endswith("?") for t in report["turns"])
        assert len({t["question"] for t in report["turns"]}) == 4         # no repeats
        assert report["turns"][1]["question"].startswith("Thanks for walking me through that.")

        writing = [b["messages"][1]["content"] for url, b in CALLS if url.endswith("/chat/completions") and _is_qgen(b)]
        assert len(writing) == 4                                          # one call per question
        assert "Role: Backend Engineer (fresher level)" in writing[0]
        assert "Questions already asked (do not repeat or paraphrase):\nnone" in writing[0]
        assert report["turns"][0]["question"] in writing[1]               # later prompts list earlier questions
        assert not any("Write what you say next" in b["messages"][0]["content"] for _, b in CALLS
                       if "messages" in b)                                # acknowledgement merged into qgen

        from sqlalchemy import select

        from app.db import SessionLocal
        from app.models import Turn
        async with SessionLocal() as db:
            turns = (await db.execute(select(Turn).where(Turn.session_id == uuid.UUID(sid)))).scalars().all()
        assert {t.qgen_prompt_version for t in turns} == {"qgen/v2"}
        assert all(t.bank_question_id is None for t in turns)

    asyncio.run(flow())


def test_junk_generated_questions_fall_back_to_the_bank(client):
    """When the model's questions fail validation twice, the session still
    completes, on bank questions marked "fallback"."""
    async def flow():
        async with client() as c:
            a = await _register(c, "junk@example.com")
            _, _, report = await _run_interview(c, a, role_title="Junk role")
            bank_only = await _run_interview(c, a, role_title="Backend Engineer", question_source="bank")

        assert report["question_source"] == "generated"
        assert [t["question_source"] for t in report["turns"]] == ["fallback"] * 4
        assert all(t["grounding"] is None for t in report["turns"])
        writing = [b for url, b in CALLS if url.endswith("/chat/completions") and _is_qgen(b)]
        assert len(writing) == 8                                          # each question: first try + one retry
        assert "That question was rejected because" in writing[1]["messages"][-1]["content"]

        assert bank_only[1]["question_source"] == "bank"
        assert [t["question_source"] for t in bank_only[2]["turns"]] == ["bank"] * 4
        assert len(writing) == 8                                          # the bank arm never calls qgen

    asyncio.run(flow())


def test_auth_rules(client):
    async def flow():
        async with client() as c:
            r = await c.post("/auth/register", json={"email": "x@example.com", "password": "password123", "consent": False})
            assert r.status_code == 400
            await _register(c, "y@example.com")
            assert (await c.post("/auth/register", json={"email": "Y@example.com", "password": "password123",
                                                         "consent": True})).status_code == 409
            assert (await c.post("/auth/login", json={"email": "y@example.com", "password": "wrong-pass"})).status_code == 401
            ok = await c.post("/auth/login", json={"email": "y@example.com", "password": "password123"})
            refreshed = await c.post("/auth/refresh", json={"refresh_token": ok.json()["refresh_token"]})
            assert refreshed.status_code == 200
            # An access token cannot be used as a refresh token.
            assert (await c.post("/auth/refresh", json={"refresh_token": ok.json()["access_token"]})).status_code == 401

    asyncio.run(flow())


def test_practice_plan_schedules_weak_skills_and_focused_sessions(client):
    """A weak skill from an interview goes on the plan, due in 1 day; "Practise this" starts a
    3-question session on that skill only; passing it moves the review to 3 days."""
    async def flow():
        from datetime import datetime, timedelta, timezone

        from sqlalchemy import select

        from app.db import SessionLocal
        from app.models import InterviewSession, PracticeItem
        from app.services import practice

        async with client() as c:
            a = await _register(c, "practice@example.com")
            b = await _register(c, "practice-other@example.com")
            assert (await c.get("/practice", headers=a)).json()["items"] == []
            sid, _, report = await _run_interview(c, a, role_title="Backend Engineer")

            # The fake judge scores every answer 4/5, so nothing is weak yet: make SQL weak, as if
            # the answers had been poor, and rebuild the plan the way the report job does.
            async with SessionLocal() as db:
                s = await db.get(InterviewSession, uuid.UUID(sid))
                state = dict(s.skill_state)
                skill = next(k for k, v in state.items() if v["observations"] and k != "communication")
                state[skill] = {**state[skill], "mastery": 0.3}
                s.skill_state = state
                await practice.after_session(db, s)
                await db.commit()

            plan = (await c.get("/practice", headers=a)).json()
            assert [i["skill"] for i in plan["items"]] == [skill]
            item = plan["items"][0]
            assert (item["review"], item["reviews_total"], item["interval_days"], item["due"]) == (1, 4, 1, False)
            due = datetime.fromisoformat(item["due_at"])
            assert timedelta(hours=23) < due - datetime.now(timezone.utc) <= timedelta(days=1)
            assert (await c.get("/practice", headers=b)).json()["items"] == []        # per user
            assert (await c.post(f"/practice/{skill}/start", headers=b)).status_code == 404
            assert (await c.post("/practice/not_a_skill/start", headers=a)).status_code == 404

            # "Practise this": 3 questions, all on that skill, at an easy level for a weak skill.
            r = await c.post(f"/practice/{skill}/start", headers=a)
            assert r.status_code == 201, r.text
            psid = r.json()["session_id"]
            assert r.json()["first_turn"]["skill"] == skill
            answer = "I wrote the query with a join on the user id, added an index and checked the plan."
            done, steps = False, 0
            while not done:
                r = await c.post(f"/sessions/{psid}/answer", headers=a, json={"text": answer})
                assert r.status_code == 200, r.text
                done, steps = r.json()["done"], steps + 1
                assert steps <= 6
            state = (await c.get(f"/sessions/{psid}", headers=a)).json()
            assert {t["skill"] for t in state["turns"]} == {skill}
            assert len([t for t in state["turns"] if not t["is_followup"]]) == 3
            assert (await c.get(f"/sessions/{psid}/report", headers=a)).json()["status"] == "completed"

            # Good answers (4/5) lift the estimate past the pass mark: the next review is in 3 days.
            item = (await c.get("/practice", headers=a)).json()["items"][0]
            assert (item["review"], item["interval_days"], item["reviews_done"]) == (2, 3, 1)
            assert item["mastery"] >= practice.PASS_AT
            async with SessionLocal() as db:
                row = await db.scalar(select(PracticeItem).where(PracticeItem.skill == skill))
                assert str(row.last_session_id) == psid and str(row.source_session_id) == sid


def test_report_pdf_download(client):
    """GET /sessions/{id}/report.pdf: the finished report as a PDF, only for its owner;
    409 while the interview is still running."""
    async def flow():
        async with client() as c:
            a = await _register(c, "pdf@example.com")
            b = await _register(c, "other-pdf@example.com")
            sid, _, report = await _run_interview(c, a, role_title="Backend Engineer")
            r = await c.get(f"/sessions/{sid}/report.pdf", headers=a)
            assert r.status_code == 200, r.text
            assert r.headers["content-type"] == "application/pdf"
            assert r.headers["content-disposition"].startswith('attachment; filename="interview-report-')
            assert r.content[:5] == b"%PDF-" and len(r.content) > 2000
            # The web app is on another origin: the browser shows it the file name only if CORS exposes it.
            cors = await c.get(f"/sessions/{sid}/report.pdf", headers={**a, "Origin": "http://localhost:3000"})
            assert "content-disposition" in cors.headers.get("access-control-expose-headers", "").lower()
            assert (await c.get(f"/sessions/{sid}/report.pdf", headers=b)).status_code == 404
            assert (await c.get(f"/sessions/{sid}/report.pdf")).status_code == 401

            resume = (await c.post("/documents/text", headers=a, json={"kind": "resume", "text": RESUME})).json()
            jd = (await c.post("/documents/text", headers=a, json={"kind": "jd", "text": JD})).json()
            running = (await c.post("/sessions", headers=a, json={"resume_id": resume["id"], "jd_id": jd["id"],
                                                                  "max_questions": 3})).json()["session_id"]
            assert (await c.get(f"/sessions/{running}/report.pdf", headers=a)).status_code == 409

    asyncio.run(flow())
