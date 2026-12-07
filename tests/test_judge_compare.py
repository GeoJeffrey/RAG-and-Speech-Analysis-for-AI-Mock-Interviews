"""eval/judge_compare.py: reading human ratings and the agreement maths (no models)."""
from eval.judge_compare import agreement, load_ratings, render, same_score_rate


def test_ratings_are_averaged_over_raters(tmp_path):
    p = tmp_path / "r.csv"
    p.write_text("item_id,question_type,question,answer,rater_id,criterion,score\n"
                 "a,technical,Q?,Some answer,r1,Clarity,3\n"
                 "a,technical,Q?,Some answer,r2,clarity,4\n"
                 "b,behavioural,Q2?,Other answer,r1,structure,2\n", encoding="utf-8")
    items, human = load_ratings([p])
    assert set(items) == {"a", "b"} and items["b"]["question_type"] == "behavioural"
    assert human == {("a", "clarity"): 3.5, ("b", "structure"): 2.0}


def test_agreement_per_criterion_and_pooled():
    human = {("a", "x"): 1, ("b", "x"): 3, ("c", "x"): 5, ("a", "y"): 2, ("b", "y"): 4, ("c", "y"): 4}
    perfect = {k: int(v) for k, v in human.items()}
    out = agreement(perfect, human)
    assert out["x"] == {"n": 3, "qwk": 1.0, "spearman": 1.0, "mae": 0.0}
    assert out["all"]["n"] == 6 and list(out)[-1] == "all"
    flat = {k: 3 for k in human}                                   # one score for everything
    assert agreement(flat, human)["x"]["spearman"] is None          # undefined, not a fake number
    assert agreement(flat, human)["all"]["mae"] > 0


def test_same_score_rate_and_report():
    assert same_score_rate({"a": {"x": 1, "y": 1}, "b": {"x": 2, "y": 3}}) == 0.5
    summaries = [{"label": "j", "model": "ollama/m", "agreement": {"all": {"n": 2, "qwk": 0.5, "spearman": 1.0, "mae": 0.5}},
                  "valid_json": 1.0, "same_score": 0.5, "seconds_per_answer": 2.0, "vram_gb": 2.1},
                 {"label": "api", "model": "groq/x", "skipped": "GROQ_API_KEY not set"}]
    md, rows = render(summaries, [], 2)
    assert "| j | `ollama/m` | 0.5 | 1.0 | 0.5 | 100% | 50% | 2.0 | 2.1 GB |" in md
    assert "skipped: GROQ_API_KEY not set" in md and rows[1][:3] == ["j", "ollama/m", "all"]
