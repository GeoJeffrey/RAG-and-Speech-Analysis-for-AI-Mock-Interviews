"""eval/rating_sheets.py: blind sheets, the key, checking filled sheets, merging."""
import asyncio
import csv
import os
import sys
from pathlib import Path

import pytest

from eval.rating_sheets import (
    RATING_COLUMNS, check_sheet, export_sheets, inter_rater, item_id, read_csv, sheet_rows, write_csv,
)

ITEMS = [
    {"item_id": item_id("s1", 1), "session_id": "s1", "turn_id": 1, "seq": 1, "is_followup": False,
     "question_type": "technical", "question": "What is a thread?", "answer": "A unit of execution inside a process.",
     "question_source": "generated", "retrieval_mode": "hybrid", "judge_mode": "rubric", "policy": "adaptive",
     "round_type": "mixed", "started_at": "2026-12-08T10:00:00"},
    {"item_id": item_id("s1", 2), "session_id": "s1", "turn_id": 2, "seq": 2, "is_followup": False,
     "question_type": "behavioural", "question": "Tell me about a conflict.", "answer": "In my project, um, we disagreed...",
     "question_source": "bank", "retrieval_mode": "none", "judge_mode": "rubric", "policy": "adaptive",
     "round_type": "mixed", "started_at": "2026-12-08T10:00:00"},
]


def _filled(path: Path, score=lambda row: "3") -> list[dict]:
    rows = read_csv(path)
    for r in rows:
        r["score"] = score(r)
    return rows


def test_sheets_are_blind_shuffled_per_rater_and_cover_every_criterion(tmp_path):
    counts = export_sheets(ITEMS, ["r1", "r2"], tmp_path)
    assert counts == {"r1": 10, "r2": 10}                       # 5 criteria x 2 answers each
    r1 = read_csv(tmp_path / "r1.csv")
    assert set(r1[0]) == {"rater_id", "item_id", "question_type", "question", "answer", "criterion",
                          "what_it_means", "anchors", "score", "comment"}
    assert not any(k in r1[0] for k in ("question_source", "retrieval_mode", "study_condition", "overall", "session_id"))
    assert all(r["score"] == "" and r["rater_id"] == "r1" for r in r1)
    assert "1 = " in r1[0]["anchors"] and r1[0]["what_it_means"]
    key = read_csv(tmp_path / "key.csv")
    assert {k["item_id"] for k in key} == {i["item_id"] for i in ITEMS} and key[0]["question_source"]
    many = [{**ITEMS[0], "item_id": f"i{n}"} for n in range(10)]
    orders = [[r["item_id"] for r in sheet_rows(many, rater)][::5] for rater in ("a", "b", "c", "d")]
    assert len({tuple(o) for o in orders}) > 1                   # raters see different orders
    assert item_id("s1", 1) == item_id("s1", 1) and item_id("s1", 1) != item_id("s1", 2)


def test_complete_sheets_merge_into_the_ratings_format(tmp_path):
    export_sheets(ITEMS, ["r1", "r2"], tmp_path)
    key = {k["item_id"]: k for k in read_csv(tmp_path / "key.csv")}
    rows1, p1 = check_sheet(_filled(tmp_path / "r1.csv"), key, "r1.csv")
    rows2, p2 = check_sheet(_filled(tmp_path / "r2.csv", lambda r: "4"), key, "r2.csv")
    assert p1 == [] and p2 == [] and len(rows1) == len(rows2) == 10
    assert set(rows1[0]) == set(RATING_COLUMNS) and rows1[0]["score"] == "3"
    out = tmp_path / "wed1.csv"
    write_csv(rows1 + rows2, out, RATING_COLUMNS)
    from eval.run_eval import load_gold                          # the eval scripts read it as is

    items, ratings = load_gold(out)
    assert set(items) == set(key) and all(set(v.values()) == {3.0, 4.0} for v in ratings.values())
    assert inter_rater(rows1 + rows2)["mae"] == 1.0


def test_problems_are_reported_by_line_and_block_the_import(tmp_path):
    export_sheets(ITEMS, ["r1"], tmp_path)
    key = {k["item_id"]: k for k in read_csv(tmp_path / "key.csv")}
    rows = _filled(tmp_path / "r1.csv")
    rows[0]["score"] = "6"
    rows[1]["score"] = "3.5"
    rows[2]["score"] = "good"
    rows[3]["score"] = ""
    rows[4]["criterion"] = "charisma"
    _, problems = check_sheet(rows, key, "r1.csv")
    text = "\n".join(problems)
    assert "r1.csv:2:" in text and "whole number from 1 to 5" in text
    assert "r1.csv:4: score 'good' is not a number" in text
    assert "r1.csv:5: no score" in text and "charisma" in text
    assert "rows are missing" in text
    good, problems = check_sheet(rows, key, "r1.csv", allow_incomplete=True)
    assert len(good) == 5 and not any("no score" in p for p in problems)


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/t.db")
    monkeypatch.setenv("JWT_SECRET", "test-secret-" + "x" * 40)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))
    for mod in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[mod]
    pytest.importorskip("aiosqlite")
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.db import Base

    engine = create_async_engine(os.environ["DATABASE_URL"])
    return engine, async_sessionmaker(engine, expire_on_commit=False), Base


def test_export_collects_answered_turns_of_completed_interviews(db):
    from app.models import InterviewSession, Turn, User

    from eval.rating_sheets import collect

    engine, Session, Base = db

    async def run():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with Session() as s:
            user = User(email="p1@example.com")
            s.add(user)
            await s.flush()
            done = InterviewSession(user_id=user.id, status="completed", round_type="mixed", max_questions=3)
            active = InterviewSession(user_id=user.id, status="active", round_type="mixed", max_questions=3)
            s.add_all([done, active])
            await s.flush()
            s.add_all([
                Turn(session_id=done.id, seq=1, skill="python", question_type="technical",
                     question_text="Q1?", answer_text="An answer."),
                Turn(session_id=done.id, seq=2, skill="python", question_type="technical",
                     question_text="Q2?", answer_text=None),                    # not answered
                Turn(session_id=active.id, seq=1, skill="python", question_type="technical",
                     question_text="Q3?", answer_text="Not finished yet."),     # interview not completed
            ])
            await s.commit()
            items = await collect(s)
        await engine.dispose()
        return items

    items = asyncio.run(run())
    assert [i["question"] for i in items] == ["Q1?"]
    assert items[0]["item_id"].startswith("i") and items[0]["retrieval_mode"]
