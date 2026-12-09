from core.interviewer import (
    AdaptivePolicy, FixedPolicy, InterviewState, QuestionBank, SkillModel, should_follow_up, target_difficulty,
)
from core.rag.skills import load_skills

CATEGORIES = {s.id: s.category for s in load_skills()}


def model() -> SkillModel:
    return SkillModel.from_priors(
        required=[("python", 1.0), ("sql", 1.0), ("cloud", 0.5)],
        shown_in_resume=["python"],
        extra=["communication", "teamwork"],
    )


def test_bank_loads_and_uses_known_skills():
    bank = QuestionBank.load()
    assert len(bank.questions) >= 80
    assert bank.skills() <= set(CATEGORIES)


def test_update_moves_mastery_and_shrinks_uncertainty():
    m = model()
    before = m.skills["sql"].variance
    est = m.update("sql", 0.9, confidence=0.9)
    assert est.mastery > 0.45 and est.variance < before
    low_conf = model().update("sql", 0.9, confidence=0.1)
    assert low_conf.mastery < est.mastery     # noisy observation moves it less


def test_snapshot_round_trip():
    m = model()
    m.update("python", 0.8)
    assert SkillModel.from_snapshot(m.snapshot()).skills["python"].observations == 1


def test_mixed_round_opens_behavioural_then_technical():
    bank, m, state = QuestionBank.load(), model(), InterviewState(round_type="mixed", max_questions=6)
    policy = AdaptivePolicy(seed=1)
    first = policy.choose(m, bank, state, CATEGORIES)
    assert CATEGORIES[first.skill] == "behavioural"
    state.asked.append(first.question.id)
    state.asked_skills.append(first.skill)
    second = policy.choose(m, bank, state, CATEGORIES)
    assert CATEGORIES[second.skill] != "behavioural"
    assert second.skill in {"sql", "python"}      # weight 1.0 beats cloud's 0.5


def test_targets_uncertain_weak_skill_and_matching_difficulty():
    bank, m = QuestionBank.load(), model()
    state = InterviewState(round_type="technical")
    for _ in range(3):
        m.update("python", 0.9, confidence=0.9)   # python now well known and strong
    nxt = AdaptivePolicy(seed=0).choose(m, bank, state, CATEGORIES)
    assert nxt.skill == "sql"
    assert nxt.difficulty == target_difficulty(m.skills["sql"].mastery) == 2
    assert nxt.question.skill == "sql"


def test_stops_at_max_and_respects_per_skill_limit():
    bank, m = QuestionBank.load(), model()
    state = InterviewState(round_type="technical", max_questions=4)
    policy = AdaptivePolicy(seed=0, max_per_skill=1)
    seen = []
    while (nxt := policy.choose(m, bank, state, CATEGORIES)) is not None:
        seen.append(nxt.skill)
        state.asked.append(nxt.question.id if nxt.question else f"gen-{len(seen)}")
        state.asked_skills.append(nxt.skill)
    assert len(seen) == 4
    assert len(set(seen[:3])) == 3


def test_fixed_policy_baseline():
    bank, m = QuestionBank.load(), model()
    state = InterviewState(round_type="technical", max_questions=3)
    nxt = FixedPolicy().choose(m, bank, state, CATEGORIES)
    assert nxt.skill == "python" and nxt.difficulty == 2


def test_follow_up_limits():
    assert should_follow_up(True, 0, "mixed")
    assert not should_follow_up(True, 1, "mixed")
    assert not should_follow_up(True, 1, "stress")   # at most one follow-up per question, stress included
    assert not should_follow_up(False, 0, "stress")
