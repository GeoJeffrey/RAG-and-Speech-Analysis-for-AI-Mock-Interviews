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


# ── blind RQ1 sheets with both interviewer models mixed in ────────────────────
def _compare_csv(path):
    rows = [
        {"label": "base", "session": "0", "profile": "qa-automation-fresher", "skill": "sql", "question": "Base Q1?"},
        {"label": "base", "session": "0", "profile": "qa-automation-fresher", "skill": "python", "question": ""},
        {"label": "tuned", "session": "0", "profile": "qa-automation-fresher", "skill": "sql", "question": "Tuned Q1?"},
        {"label": "tuned", "session": "1", "profile": "data-analyst-fresher", "skill": "excel", "question": "Tuned Q2?"},
    ]
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    return path


def test_compare_questions_become_rq1_rows_without_failures(tmp_path):
    rows = qr.compare_rows(_compare_csv(tmp_path / "c.csv"), roles={"qa-automation-fresher": "QA Engineer"})
    assert [r["source"] for r in rows] == [qr.BASE, qr.TUNED, qr.TUNED]   # the empty question is left out
    assert rows[0]["role"] == "QA Engineer" and rows[2]["role"] == "data-analyst-fresher"
    assert len({qr.blind_item_id(r) for r in rows}) == 3


def test_blind_sheets_hide_the_source_and_mix_the_items(tmp_path):
    app_rows = [{"session_id": "s1", "turn_id": i, "role": "QA", "retrieval_mode": "hybrid", "skill": "sql",
                 "difficulty": 2, "question": f"App Q{i}?", "source": "generated" if i % 2 else "bank",
                 "grounding": "resume: SQL"} for i in range(10)]
    rows = app_rows + qr.compare_rows(_compare_csv(tmp_path / "c.csv"), roles={})
    sheets, key = qr.blind_sheets(rows, ["r1", "r2"])
    assert len(key) == 13 and {k["source"] for k in key} == {"generated", "bank", qr.TUNED, qr.BASE}
    for sheet in sheets.values():
        assert len(sheet) == 13
        assert set(sheet[0]) == set(qr.BLIND_COLUMNS)          # no source, retrieval mode or grounding
        assert not any("model:" in str(v) or "resume:" in str(v) for row in sheet for v in row.values())
    assert [r["item_id"] for r in sheets["r1"]] != [r["item_id"] for r in sheets["r2"]]   # rater-specific order
    assert [r["item_id"] for r in sheets["r1"]] != [k["item_id"] for k in key]            # not in source order


def test_report_joins_blind_ratings_with_the_key(tmp_path):
    rows = qr.compare_rows(_compare_csv(tmp_path / "c.csv"), roles={})
    sheets, key = qr.blind_sheets(rows, ["r1"])
    qr.write_rows(key, tmp_path / "key.csv", qr.KEY_COLUMNS)
    for r in sheets["r1"]:
        r["relevance_1to5"] = "5" if r["question"].startswith("Tuned") else "2"
    qr.write_rows(sheets["r1"], tmp_path / "r1.csv", qr.BLIND_COLUMNS, for_excel=True)
    joined = qr.join_key(qr.read_ratings([tmp_path / "r1.csv"]), tmp_path / "key.csv")
    s = qr.summarise(joined)
    assert s["by_source"][qr.TUNED]["relevance_1to5"]["mean"] == 5.0
    assert s["by_source"][qr.BASE]["relevance_1to5"]["mean"] == 2.0


def test_interviewer_switch_needs_the_interval_above_zero():
    def q(source, rel):
        return {"source": source, "relevance_1to5": rel}

    clear = [q(qr.TUNED, v) for v in (4, 5, 4, 5, 5, 4)] + [q(qr.BASE, v) for v in (2, 3, 2, 3, 2, 3)]
    d = qr.interviewer_decision(clear)
    assert d["diff"] > 0 and d["ci_low"] > 0 and d["switch"]
    noisy = [q(qr.TUNED, v) for v in (5, 1, 5, 1, 4)] + [q(qr.BASE, v) for v in (4, 2, 3, 3, 3)]
    d = qr.interviewer_decision(noisy)
    assert d["diff"] > 0 and d["ci_low"] <= 0 and not d["switch"]   # higher, but not clearly
    assert qr.interviewer_decision([q(qr.TUNED, 5)]) is None          # no base ratings yet
