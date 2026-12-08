"""eval/simulate.py: candidates, the interview loop, the metrics and the report (fake models)."""
import asyncio
import csv
import random

import pytest

from core.interviewer.policy import AdaptivePolicy, FixedPolicy, QuestionBank
from core.rag.skills import load_skills
from eval import simulate as sim


@pytest.fixture(scope="module")
def setting():
    bank = sim.simulation_bank()
    skills = load_skills()
    categories = {s.id: s.category for s in skills}
    names = {s.id: s.name for s in skills}
    return bank, categories, names


def fake_calls(noise: float = 0.05, seed: int = 0):
    """A candidate who answers at their ability; a judge who scores it with a little noise."""
    rng = random.Random(seed)
    last = {}

    async def answer(cand, skill, question):
        last["ability"] = cand.ability[skill]
        return f"answer about {skill}"

    async def score(skill, question, reply):
        return min(1.0, max(0.0, last["ability"] + rng.uniform(-noise, noise))), None

    return answer, score


def test_candidates_are_reproducible_with_two_weak_skills(setting):
    bank, categories, _ = setting
    pool = sim.simulation_skills(bank, categories)
    assert pool and all(categories[s] != "behavioural" for s in pool)
    a = sim.make_candidates(5, pool, seed=3)
    assert a == sim.make_candidates(5, pool, seed=3)
    for c in a:
        assert len(c.skills) == 5 and len(c.weak) == 2 and c.weak <= set(c.skills)
        assert all(sim.WEAK_RANGE[0] <= c.ability[s] <= sim.WEAK_RANGE[1] for s in c.weak)
        assert all(sim.STRONG_RANGE[0] <= c.ability[s] <= sim.STRONG_RANGE[1] for s in set(c.skills) - c.weak)


def test_weak_identified_needs_a_clear_gap():
    weak = frozenset({"a", "b"})
    assert sim.weak_identified({"a": 0.2, "b": 0.3, "c": 0.8}, weak)
    assert not sim.weak_identified({"a": 0.2, "b": 0.9, "c": 0.8}, weak)
    assert not sim.weak_identified({"a": 0.45, "b": 0.45, "c": 0.45}, weak)   # the prior: a tie is not a find


def test_questions_needed_counts_from_when_it_stays_found():
    weak = frozenset({"a"})
    trace = [{"n": 1, "estimates": {"a": 0.3, "b": 0.5}},
             {"n": 2, "estimates": {"a": 0.6, "b": 0.5}},     # lost again
             {"n": 3, "estimates": {"a": 0.3, "b": 0.6}},
             {"n": 4, "estimates": {"a": 0.3, "b": 0.7}}]
    assert sim.questions_needed(trace, weak) == 3
    assert sim.questions_needed(trace[:2], weak) is None


def test_both_policies_run_and_adaptive_finds_the_weak_skills(setting):
    bank, categories, names = setting
    cands = sim.make_candidates(6, sim.simulation_skills(bank, categories), seed=1)
    rows = []
    for c in cands:
        for label, policy in (("adaptive", AdaptivePolicy(seed=c.run)), ("fixed", FixedPolicy())):
            answer, score = fake_calls(seed=c.run)
            trace = asyncio.run(sim.run_interview(policy, c, answer, score, bank, categories, names, 8))
            assert 1 <= len(trace) <= 8
            rows.append(sim.summarise_run(label, c, trace, 8))
    fixed = [r for r in rows if r["policy"] == "fixed"]
    adaptive = [r for r in rows if r["policy"] == "adaptive"]
    assert all(r["questions_asked"] == 5 for r in fixed)            # every skill once
    assert all(r["questions_asked"] == 8 for r in adaptive)
    assert all(r["found"] for r in adaptive)                        # accurate answers: the weak skills show
    for r in rows:
        assert len(r["curve"]) == 9 and r["curve"][-1] == r["final_error"]
        assert r["curve"][-1] < r["curve"][0]                       # answers improve on the prior


def test_failed_scores_do_not_update_the_estimates(setting):
    bank, categories, names = setting
    cand = sim.make_candidates(1, sim.simulation_skills(bank, categories))[0]

    async def answer(c, skill, q):
        return "x"

    async def score(skill, q, reply):
        return None, None

    trace = asyncio.run(sim.run_interview(FixedPolicy(), cand, answer, score, bank, categories, names, 8))
    assert all(row["score"] is None for row in trace)
    assert sim.error_after(trace, cand, len(trace)) == sim.error_after(trace, cand, 0)


def test_answer_prompt_describes_the_level_without_numbers():
    cand = sim.Candidate(0, ("sql",), {"sql": 0.2}, frozenset({"sql"}))
    msgs = sim.answer_messages(cand, "SQL", 0.2, "How do you index a table?")
    assert "hardly at all" in msgs[0]["content"] and "0.2" not in msgs[0]["content"]
    assert msgs[1]["content"] == "How do you index a table?"
    assert sim.level_text(0.85).startswith("well") and sim.level_text(0.5).startswith("only the basics")


def test_report_writes_markdown_csv_and_marks_partial_runs(setting, tmp_path):
    bank, categories, names = setting
    cands = sim.make_candidates(4, sim.simulation_skills(bank, categories))
    rows = []
    for c in cands:
        for label, policy in (("adaptive", AdaptivePolicy(seed=c.run)), ("fixed", FixedPolicy())):
            answer, score = fake_calls(seed=c.run)
            rows.append(sim.summarise_run(label, c, asyncio.run(
                sim.run_interview(policy, c, answer, score, bank, categories, names, 8)), 8))
    text = sim.report(rows, 8, runs_wanted=30, answerer="fake", judge="fake", out=tmp_path, chart=False)
    assert "4 runs per policy (partial: 30 wanted" in text and "| adaptive |" in text and "| fixed |" in text
    assert "Adaptive minus fixed" in text
    with (tmp_path / "simulate.csv").open(encoding="utf-8") as f:
        got = list(csv.DictReader(f))
    assert len(got) == 8 and "error_after_8" in got[0]


def test_line_chart_is_a_png(setting, tmp_path):
    pytest.importorskip("matplotlib")
    bank, categories, names = setting
    c = sim.make_candidates(2, sim.simulation_skills(bank, categories))
    by = {"adaptive": [], "fixed": []}
    for cand in c:
        for label, policy in (("adaptive", AdaptivePolicy(seed=cand.run)), ("fixed", FixedPolicy())):
            answer, score = fake_calls()
            by[label].append(sim.summarise_run(label, cand, asyncio.run(
                sim.run_interview(policy, cand, answer, score, bank, categories, names, 8)), 8))
    sim.line_chart(by, 8, tmp_path / "c.png")
    assert (tmp_path / "c.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_bootstrap_interval_contains_the_mean():
    mean, lo, hi = sim.mean_ci([0.1, 0.2, 0.3, 0.4, 0.5])
    assert lo < mean < hi
    assert sim.paired_diff_ci([1.0, 1.0], [0.0, 0.0])[0] == 1.0


# ── the harder setting ────────────────────────────────────────────────────────
def _hard(setting, n=6, seed=2):
    bank, categories, _ = setting
    return sim.make_candidates(n, sim.simulation_skills(bank, categories), n_skills=10, n_weak=3, seed=seed,
                               mismatched=(2, 3))


def test_hard_candidates_claim_some_weak_skills(setting):
    for c in _hard(setting):
        assert len(c.skills) == 10 and len(c.weak) == 3
        assert 2 <= len(c.claimed & c.weak) <= 3                      # claimed strong, actually weak
        assert c.claimed <= set(c.skills)
    # The original setting draws exactly as before (so its cached calls are reused).
    bank, categories, _ = setting
    pool = sim.simulation_skills(bank, categories)
    assert all(c.claimed == frozenset() for c in sim.make_candidates(4, pool))


def test_claimed_skills_start_higher_in_the_skill_model(setting):
    c = _hard(setting, n=1)[0]
    prior = sim.prior_estimates(c)
    assert all(prior[s] == 0.6 for s in c.claimed) and all(prior[s] == 0.45 for s in set(c.skills) - c.claimed)


def test_found_share_and_questions_to_find_all():
    weak = frozenset({"a", "b"})
    cand = sim.Candidate(0, ("a", "b", "c"), {"a": 0.2, "b": 0.3, "c": 0.8}, weak)
    assert sim.found_share({"a": 0.3, "b": 0.6, "c": 0.7}, weak, {"a", "b"}) == 0.5
    assert sim.found_share({"a": 0.3, "b": 0.45, "c": 0.7}, weak, {"a"}) == 0.5     # b unasked: its prior is no finding
    trace = [{"n": 1, "skill": "a", "estimates": {"a": 0.3, "b": 0.45, "c": 0.45}},
             {"n": 2, "skill": "b", "estimates": {"a": 0.3, "b": 0.55, "c": 0.45}},
             {"n": 3, "skill": "b", "estimates": {"a": 0.3, "b": 0.35, "c": 0.7}}]
    assert sim.questions_to_find_all(trace, cand) == 3
    assert sim.questions_to_find_all(trace[:2], cand) is None


def test_hard_setting_runs_both_policies_and_reports(setting, tmp_path):
    bank, categories, names = setting
    rows = []
    for c in _hard(setting, n=5):
        for label, policy in (("adaptive", AdaptivePolicy(seed=c.run)), ("fixed", FixedPolicy())):
            answer, score = fake_calls(seed=c.run)
            trace = asyncio.run(sim.run_interview(policy, c, answer, score, bank, categories, names, 8))
            assert len(trace) == 8                              # the budget is used up: 10 skills, 8 questions
            if label == "fixed":
                assert len({r["skill"] for r in trace}) == 8    # two skills are never asked
            r = sim.summarise_run(label, c, trace, 8)
            assert 0 <= r["weak_found_share"] <= 1 and len(r["found_curve"]) == 9
            assert r["found_curve"][0] == 0.0                   # nothing is below 0.5 before the first answer
            rows.append(r)
    text = sim.report_hard(rows, 8, runs_wanted=30, answerer="fake", judge="fake", out=tmp_path, chart=False)
    assert "5 runs per policy (partial" in text and "Claimed-but-weak found" in text and "Adaptive minus fixed" in text
    with (tmp_path / "simulate_hard.csv").open(encoding="utf-8") as f:
        got = list(csv.DictReader(f))
    assert len(got) == 10 and "found_after_8" in got[0] and "error_after_8" in got[0]
    pytest.importorskip("matplotlib")
    by = {p: [r for r in rows if r["policy"] == p] for p in ("adaptive", "fixed")}
    sim.hard_chart(by, 8, tmp_path / "h.png")
    assert (tmp_path / "h.png").read_bytes()[:4] == b"\x89PNG"


def test_simulation_bank_is_pinned_to_the_original_files():
    pinned = sim.simulation_bank()
    assert len(pinned.questions) == 93                   # the bank the results were produced with
    assert {q.id for q in pinned.questions} <= {q.id for q in QuestionBank.load().questions}
