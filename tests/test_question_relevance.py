import asyncio
import csv
from datetime import datetime, timezone

import pytest

from eval import question_relevance as qr


def _row(session, turn, source, mode, rater, rel, spec):
    return {"session_id": session, "turn_id": str(turn), "source": source, "retrieval_mode": mode,
            "rater_id": rater, "relevance_1to5": str(rel), "specificity_1to5": str(spec)}


RATED = [
    # generated, hybrid: two questions, two raters each
    _row("s1", 1, "generated", "hybrid", "r1", 5, 4), _row("s1", 1, "generated", "hybrid", "r2", 4, 4),
    _row("s1", 2, "generated", "hybrid", "r1", 4, 5), _row("s1", 2, "generated", "hybrid", "r2", 4, 5),
    # bank, hybrid
    _row("s2", 3, "bank", "hybrid", "r1", 2, 1), _row("s2", 3, "bank", "hybrid", "r2", 3, 2),
    _row("s2", 4, "bank", "hybrid", "r1", 3, 2),
    # generated, no retrieval
    _row("s3", 5, "generated", "none", "r1", 3, 3),
    # not rated yet: ignored
    {**_row("s3", 6, "bank", "none", "", "", ""), "relevance_1to5": "", "specificity_1to5": ""},
]


def test_raters_are_averaged_per_question_before_grouping():
    questions = {(q["source"], q["relevance_1to5"]) for q in qr.per_question(RATED)}
    assert ("generated", 4.5) in questions and ("bank", 2.5) in questions
    assert len(qr.per_question(RATED)) == 5


def test_summary_per_source_and_retrieval_mode():
    s = qr.summarise(RATED)
    assert s["questions"] == 5
    gen, bank = s["by_source"]["generated"], s["by_source"]["bank"]
    assert gen["relevance_1to5"]["n"] == 3 and gen["relevance_1to5"]["mean"] == pytest.approx(3.833, abs=1e-3)
    assert bank["relevance_1to5"]["mean"] == 2.75 and bank["specificity_1to5"]["mean"] == 1.75
    r = gen["relevance_1to5"]
    assert r["ci_low"] <= r["mean"] <= r["ci_high"]
    assert set(s["by_retrieval_mode"]) == {"hybrid", "none"}
    assert s["by_source_and_retrieval"]["generated/none"]["relevance_1to5"] == \
        {"n": 1, "mean": 3.0, "ci_low": None, "ci_high": None}


def test_export_collects_main_questions_with_source_and_grounding(api, tmp_path):
    m = api["models"]

    async def flow():
        async with api["SessionLocal"]() as db:
            user = m.User(email="q@example.com", password_hash="x", consented_at=datetime.now(timezone.utc))
            db.add(user)
            await db.flush()
            s = m.InterviewSession(user_id=user.id, role_title="Backend Engineer", retrieval_mode="none")
            db.add(s)
            await db.flush()
            db.add_all([
                m.Turn(session_id=s.id, seq=1, skill="sql", question_type="technical", question_text="Q1?",
                       question_source="generated", grounding="Python, FastAPI"),
                m.Turn(session_id=s.id, seq=2, skill="sql", question_type="technical", question_text="Why?",
                       is_followup=True, question_source="generated"),
                m.Turn(session_id=s.id, seq=3, skill="python", question_type="technical", question_text="Q3?",
                       question_source="fallback", bank_question_id="py-2"),
            ])
            await db.commit()
        async with api["SessionLocal"]() as db:
            return await qr.collect(db)

    rows = asyncio.run(flow())
    out = tmp_path / "questions.csv"
    assert qr.write_csv(rows, out) == 2                       # the follow-up is left out
    with out.open(newline="", encoding="utf-8") as f:
        exported = list(csv.DictReader(f))
    assert list(exported[0]) == qr.COLUMNS
    assert [(r["question"], r["source"], r["grounding"]) for r in exported] == \
        [("Q1?", "generated", "Python, FastAPI"), ("Q3?", "fallback", "")]
    assert exported[0]["role"] == "Backend Engineer" and exported[0]["retrieval_mode"] == "none"
    assert exported[0]["relevance_1to5"] == "" and exported[0]["rater_id"] == ""
