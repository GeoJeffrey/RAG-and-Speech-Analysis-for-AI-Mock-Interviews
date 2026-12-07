"""Study mode: participants accept the consent text before their first interview."""
import os
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("aiosqlite")

from .fakes import fake_model, fake_stream  # noqa: E402
from .test_api_flow import JD, RESUME  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "api"))


class _Transport:
    async def post(self, url, headers, body, timeout):
        return fake_model(url, body)

    async def stream(self, url, headers, body, timeout):
        for line in fake_stream(url, body):
            yield line


def _client(tmp_path, monkeypatch, study: bool):
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{tmp_path}/test.db"
    os.environ["STORAGE_DIR"] = str(tmp_path / "storage")
    os.environ["JWT_SECRET"] = "test-secret-" + "x" * 40
    os.environ.pop("REDIS_URL", None)
    monkeypatch.setenv("STUDY_MODE", "1" if study else "0")
    for mod in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[mod]
    from core.llm import LLMClient, load_config

    import app.services.llm as llm_service
    llm_service.get_llm.cache_clear()
    monkeypatch.setattr(llm_service, "LLMClient", lambda cfg: LLMClient(load_config(env={}), transport=_Transport()))
    from fastapi.testclient import TestClient

    from app.main import app
    return TestClient(app)


def _participant(tc, email):
    token = tc.post("/auth/register", json={"email": email, "password": "password123", "consent": True}).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    ids = []
    for kind, text in (("resume", RESUME), ("jd", JD)):
        doc = tc.post("/documents/text", headers=headers, json={"kind": kind, "text": text}).json()
        for _ in range(50):
            if tc.get(f"/documents/{doc['id']}", headers=headers).json()["status"] == "ready":
                break
            time.sleep(0.1)
        ids.append(doc["id"])
    return headers, {"resume_id": ids[0], "jd_id": ids[1], "max_questions": 3}


def test_in_study_mode_an_interview_needs_consent_to_the_current_version(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch, study=True) as tc:
        headers, body = _participant(tc, "p1@example.com")
        study = tc.get("/study", headers=headers).json()
        assert study["enabled"] and not study["consented"] and study["consent_version"] == "study-v1"
        assert "What is recorded" in study["consent_text"]

        r = tc.post("/sessions", headers=headers, json=body)
        assert r.status_code == 403 and r.json()["detail"] == "consent_required"

        assert tc.post("/study/consent", headers=headers, json={"version": "study-v1", "agree": False}).status_code == 400
        assert tc.post("/study/consent", headers=headers, json={"version": "old", "agree": True}).status_code == 409
        ok = tc.post("/study/consent", headers=headers, json={"version": "study-v1", "agree": True})
        assert ok.status_code == 200 and ok.json()["consented"]
        assert tc.get("/me", headers=headers).json()["study_consent_version"] == "study-v1"

        assert tc.post("/sessions", headers=headers, json=body).status_code == 201


def test_without_study_mode_nothing_changes(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch, study=False) as tc:
        headers, body = _participant(tc, "p2@example.com")
        assert tc.get("/study", headers=headers).json()["enabled"] is False
        assert tc.post("/sessions", headers=headers, json=body).status_code == 201


def test_a_new_consent_version_asks_again(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch, study=True) as tc:
        headers, body = _participant(tc, "p3@example.com")
        tc.post("/study/consent", headers=headers, json={"version": "study-v1", "agree": True})
        from app.settings import get_settings

        monkeypatch.setattr(get_settings(), "consent_version", "study-v2")
        assert tc.get("/study", headers=headers).json()["consented"] is False
        assert tc.post("/sessions", headers=headers, json=body).status_code == 403


# ── balanced assignment ──
def test_conditions_cross_the_factors():
    from app.services.study import as_switches, conditions, parse_factors

    cs = conditions(parse_factors("question_source,retrieval_mode"))
    assert cs == ["question_source=generated;retrieval_mode=hybrid", "question_source=generated;retrieval_mode=none",
                  "question_source=bank;retrieval_mode=hybrid", "question_source=bank;retrieval_mode=none"]
    assert as_switches(cs[3]) == {"question_source": "bank", "retrieval_mode": "none"}
    with pytest.raises(ValueError):
        parse_factors("colour")


def test_assignment_stays_balanced_and_fills_gaps_after_a_withdrawal():
    from collections import Counter

    from app.services.study import conditions, next_condition

    cs = conditions(["question_source", "retrieval_mode"])
    counts: Counter = Counter()
    order = []
    for _ in range(12):
        c = next_condition(counts, cs)
        counts[c] += 1
        order.append(c)
    assert set(counts.values()) == {3}                                  # 12 participants, 4 conditions
    assert all(len(set(order[i:i + 4])) == 4 for i in range(0, 12, 4))  # every block of 4 covers all
    assert order[:4] != cs                                              # not simply the fixed order
    counts[order[5]] -= 1                                               # someone withdrew
    assert next_condition(counts, cs) == order[5]                       # the gap is filled first


def test_participants_get_balanced_conditions_and_keep_theirs(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch, study=True) as tc:
        seen = []
        for n in range(4):
            headers, body = _participant(tc, f"s{n}@example.com")
            tc.post("/study/consent", headers=headers, json={"version": "study-v1", "agree": True})
            # The browser asks for other switches; the assigned condition wins.
            r = tc.post("/sessions", headers=headers, json={**body, "retrieval_mode": "none", "question_source": "bank"})
            assert r.status_code == 201
            sid = r.json()["session_id"]
            seen.append(sid)
            if n == 0:   # a second interview keeps the participant's condition
                again = tc.post("/sessions", headers=headers, json=body).json()["session_id"]
                seen.append(again)
        import asyncio

        from sqlalchemy import select

        from app.db import SessionLocal
        from app.models import InterviewSession

        async def rows():
            async with SessionLocal() as db:
                return {str(s.id): s for s in (await db.execute(select(InterviewSession))).scalars().all()}

        sessions = tc.portal.call(rows)
        conds = [sessions[s].study_condition for s in seen]
        assert conds[0] == conds[1]                                     # same participant, same condition
        assert len(set(conds[1:])) == 4                                 # 4 participants, 4 conditions
        for s in seen:
            sw = dict(p.split("=") for p in sessions[s].study_condition.split(";"))
            assert sessions[s].question_source == sw["question_source"]
            assert sessions[s].retrieval_mode == sw["retrieval_mode"]
        assert "condition" not in tc.get("/study", headers=headers).json()   # participants are not told
