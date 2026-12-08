"""eval/speech_ablation.py: features, the delivery line, the prompt and the paired agreement (fake judge)."""
import asyncio
import csv

import pytest

from core.scoring.rubrics import rubric_for
from eval import speech_ablation as sa

GOLD = sa.ROOT / "eval" / "gold" / "sample_gold.csv"


def test_loads_the_sample_gold_file_with_mean_human_scores():
    items, human = sa.load_gold(GOLD)
    assert len(items) == 2 and all({"question", "answer", "question_type"} <= set(it) for it in items.values())
    assert all(1 <= v <= 5 for v in human.values())
    assert sa.default_key(sa.ROOT / "eval" / "ratings" / "wed1.csv") == sa.SHEETS_DIR / "wed1" / "key.csv"


def test_text_features_measure_fillers_and_take_gold_columns():
    f = sa.text_features("Um, so, like, I used, uh, an index.", {"wpm": "140"})
    assert f["filler_rate_pct"] > 0 and f["wpm"] == 140.0
    assert set(sa.text_features("I used an index.", {})) == {"filler_rate_pct"}


def test_delivery_line_names_only_measured_features():
    line = sa.delivery_line({"wpm": 138.4, "filler_rate_pct": 4.2, "long_pause_count": 2, "mean_pause_s": 0.93,
                             "pitch_variation_st": 3.14})
    assert line == ("Delivery (measured from the audio): speaking rate 138 words/min; fillers 4.2% of words; "
                    "2 pauses over 2 s; mean pause 0.9 s; pitch variation 3.1 semitones.")
    assert sa.delivery_line({"filler_rate_pct": 1.0}).startswith("Delivery (from the transcript): fillers 1.0%")
    assert sa.delivery_line({}) == ""


def test_messages_are_the_apps_with_the_line_after_the_transcript():
    from core.scoring.judge import build_messages

    rubric = rubric_for("technical")
    plain = sa.messages_for(rubric, "Q?", "My answer.")
    assert plain == build_messages(rubric, "Q?", "My answer.")
    withd = sa.messages_for(rubric, "Q?", "My answer.", "Delivery (from the transcript): fillers 2.0% of words.")
    assert withd[0] == plain[0]
    assert withd[1]["content"] == plain[1]["content"] + "\nDelivery (from the transcript): fillers 2.0% of words."


def _fake(shift_with: float):
    """A judge that scores 3 without the delivery line and 3 + shift with it."""
    async def score(qtype, question, answer, delivery):
        v = 3 + (shift_with if delivery else 0)
        return {"relevance": v, "depth": v}
    return score


def _gold(tmp_path, n=6, human=4):
    path = tmp_path / "gold.csv"
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["item_id", "question_type", "question", "answer", "rater_id", "criterion", "score"])
        for i in range(n):
            for crit in ("relevance", "depth", "specificity"):
                for rater in ("r1", "r2"):
                    w.writerow([f"g{i}", "technical", f"Q{i}?", "Um, I, uh, used an index.", rater, crit, human])
    return path


def test_with_features_closer_to_humans_shows_in_qwk_and_mae(tmp_path):
    items, human = sa.load_gold(_gold(tmp_path))
    feats = {i: sa.text_features(it["answer"], it) for i, it in items.items()}
    rows = asyncio.run(sa.score_all(items, human, feats, _fake(+1)))
    assert len(rows) == 12                                        # specificity is not a judge criterion: left out
    assert all(r["score_without"] == 3 and r["score_with"] == 4 and r["human"] == 4 for r in rows)
    by_item = {}
    for r in rows:
        by_item.setdefault(r["item_id"], []).append((r["score_without"], r["score_with"], r["human"]))
    d = sa.paired_difference(by_item)
    assert d["mae_diff"] == -1.0 and d["mae_ci"] == (-1.0, -1.0)
    text = sa.report(rows, gold=tmp_path / "gold.csv", judge="fake", feature_source="text", items_wanted=6,
                     out=tmp_path)
    assert "| with speech features | " in text and "| -1.0 [-1.0, -1.0] |" in text
    assert (tmp_path / "speech_ablation.csv").exists()


def test_partial_runs_keep_what_was_scored(tmp_path):
    from finetune.teacher import DailyLimitReached

    items, human = sa.load_gold(_gold(tmp_path))
    calls = {"n": 0}

    async def score(qtype, question, answer, delivery):
        calls["n"] += 1
        if calls["n"] > 4:
            raise DailyLimitReached("limit")
        return {"relevance": 3}

    rows: list = []
    with pytest.raises(DailyLimitReached):
        asyncio.run(sa.score_all(items, human, {}, score, rows))
    assert {r["item_id"] for r in rows} == {"g0", "g1", "g2", "g3"}   # no delivery line: one call per item
    text = sa.report(rows, gold=tmp_path / "gold.csv", judge="fake", feature_source="text", items_wanted=6,
                     out=tmp_path)
    assert "4 items of 6; partial" in text
