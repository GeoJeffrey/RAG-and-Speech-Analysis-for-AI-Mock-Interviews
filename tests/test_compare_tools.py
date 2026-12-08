"""eval/chat_compare.py and eval/retrieval_compare.py: the maths and decisions (no models)."""
from eval.chat_compare import decide, sessions, summarise
from eval.retrieval_compare import rank_metrics
from finetune import profiles as pf


def test_held_out_sessions_cover_both_profiles_and_every_round():
    plan = sessions(20)
    assert len(plan) == 20 and {s["profile"].id for s in plan} == set(pf.HELD_OUT)
    assert {s["round"] for s in plan} == {"mixed", "technical", "hr", "stress", "panel"}
    assert all(1 <= len(s["skills"]) <= 4 for s in plan)


def test_summary_and_switch_decision():
    rows = [{"question": "Q one?", "words": 10, "single_part": True, "grounded": True, "relevance": 4},
            {"question": "Q two? And?", "words": 30, "single_part": False, "grounded": False, "relevance": 2},
            {"question": None}]
    s = summarise(rows)
    assert s == {"questions": 2, "writer_failures": 1, "mean_words": 20.0, "single_part_rate": 0.5,
                 "grounding_rate": 0.5, "mean_relevance": 3.0}
    base = {"mean_relevance": 3.0, "single_part_rate": 0.8, "first_token_s": 0.50}
    assert decide(base, {"mean_relevance": 3.5, "single_part_rate": 0.9, "first_token_s": 0.59})[0]
    assert not decide(base, {"mean_relevance": 3.5, "single_part_rate": 0.9, "first_token_s": 0.61})[0]   # >20% slower
    assert not decide(base, {"mean_relevance": 3.0, "single_part_rate": 0.9, "first_token_s": 0.40})[0]   # not more relevant
    assert not decide(base, {"mean_relevance": 3.5, "single_part_rate": 0.8, "first_token_s": 0.40})[0]   # single-part tie


def test_recall_and_mrr():
    ranked = [["a", "b", "c"], ["x", "y", "z", "w", "v", "target"], ["q"]]
    m = rank_metrics(ranked, ["a", "target", "missing"])
    assert m == {"recall@5": round(1 / 3, 3), "mrr": round((1 + 1 / 6) / 3, 3), "queries": 3}


def test_bootstrap_interval_and_paired_difference():
    from eval.retrieval_compare import bootstrap_ci, per_query

    pq = per_query([["a", "b"], ["x", "c"], ["z"]], ["a", "c", "q"])
    assert pq["recall@5"] == [1.0, 1.0, 0.0] and pq["mrr"] == [1.0, 0.5, 0.0]
    lo, hi = bootstrap_ci([1.0] * 10)
    assert lo == hi == 1.0
    lo, hi = bootstrap_ci([0.0, 1.0] * 50)
    assert 0.35 < lo < 0.5 < hi < 0.65
    lo, hi = bootstrap_ci([1.0] * 20, [0.0] * 20)          # paired difference
    assert lo == hi == 1.0


def test_embedding_switch_needs_wins_on_both_sets():
    from eval.retrieval_compare import wins_on_both

    def res(r1, m1, r2, m2):
        return {"profiles/hybrid": {"recall@5": r1, "mrr": m1}, "generated/hybrid": {"recall@5": r2, "mrr": m2}}

    base = res(0.8, 0.6, 0.7, 0.6)
    assert wins_on_both({"b": base, "t": res(0.9, 0.7, 0.8, 0.7)}, "b", "t")[0]
    ok, why = wins_on_both({"b": base, "t": res(0.6, 0.6, 0.8, 0.7)}, "b", "t")
    assert not ok and "recall@5 on profiles" in why
