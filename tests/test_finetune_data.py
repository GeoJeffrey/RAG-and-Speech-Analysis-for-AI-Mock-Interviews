"""finetune/: building and checking judge training data, and the teacher's
cache and budget. No model is called and nothing is downloaded."""
import asyncio
import json

import pytest

from core.scoring.judge import JudgeOutput, build_messages
from core.scoring.rubrics import rubric_for
from finetune import judge_data as jd
from finetune.teacher import Budget, CachingTransport, DailyLimitReached, Limits, retry_after_s, sample

RUBRIC = rubric_for("technical")
PROFILE = jd.load_profiles()[0]
QUESTION = jd.QuestionItem("py-1", "What is the difference between a list and a tuple in Python?",
                           "technical", "python", "bank", PROFILE.id)
ANSWER = "A list is mutable so I can append items, a tuple is immutable and I use it for fixed records like coordinates."


def _out(scores, evidence="a tuple is immutable", hint="Mention hashability.", feedback="Good contrast."):
    return JudgeOutput(criteria=[{"name": n, "score": s, "evidence": evidence, "reason": f"{n} reason"}
                                 for n, s in zip(RUBRIC.names, scores)],
                       model_answer_hint=hint, feedback=feedback)


# ── inputs ──
def test_profiles_and_job_context():
    profiles = jd.load_profiles()
    assert len(profiles) == 8 and len({p.id for p in profiles}) == 8
    ctx = jd.jd_context(PROFILE, QUESTION.text)
    assert "Python" in ctx and len(ctx) <= 600


def test_answer_specs_cover_every_level_and_never_ask_for_a_wrong_excellent_answer():
    specs = jd.answer_specs("py-1", 10)
    assert sorted(lvl for lvl, _ in specs) == [1, 1, 2, 2, 3, 3, 4, 4, 5, 5]
    assert len({s for _, s in specs}) >= 8                                  # varied styles
    assert all(style not in jd.WEAK_ONLY for lvl, style in specs if lvl >= 4)
    assert jd.answer_specs("py-1", 10) == specs                             # reproducible
    assert {lvl for lvl, _ in jd.answer_specs("x", 7)} == {1, 2, 3, 4, 5}


def test_written_answers_keep_our_levels_and_drop_empty_ones():
    specs = [(1, "short"), (5, "structured")]
    out = jd.AnswerSet(answers=[{"level": 3, "style": "x", "answer": "  I   do not know  really "},
                                {"level": 5, "style": "y", "answer": "ok"}])
    assert jd.usable_answers(out, specs) == [(1, "short", "I do not know really")]


# ── agreement and targets ──
def test_agreement_needs_every_sample_within_one_point():
    assert jd.agreement(RUBRIC, [_out([3, 3, 4, 3, 3]), _out([3, 4, 4, 3, 2]), _out([4, 3, 3, 3, 3])])[0]
    ok, spread = jd.agreement(RUBRIC, [_out([1, 3, 3, 3, 3]), _out([3, 3, 3, 3, 3]), _out([3, 3, 3, 3, 3])])
    assert not ok and spread[RUBRIC.names[0]] == 2
    assert not jd.agreement(RUBRIC, [_out([3] * 5), _out([3] * 5)])[0]            # a sample missing


def test_target_is_the_median_with_a_verified_quote_in_the_apps_json():
    outputs = [_out([2, 4, 3, 3, 3]), _out([3, 4, 3, 4, 3], evidence="invented praise"), _out([3, 5, 4, 3, 3])]
    target = jd.training_target(RUBRIC, ANSWER, outputs)
    assert [c["name"] for c in target["criteria"]] == RUBRIC.names
    assert [c["score"] for c in target["criteria"]] == [3, 4, 3, 3, 3]
    assert all(c["evidence"] in ("", "a tuple is immutable") for c in target["criteria"])
    assert target["feedback"] and target["model_answer_hint"]
    JudgeOutput.model_validate(target)                                           # parses like the app does


def test_a_training_example_is_the_apps_prompt_and_passes_the_checks():
    target = jd.training_target(RUBRIC, ANSWER, [_out([3] * 5)] * 3)
    ex = jd.training_example(RUBRIC, QUESTION, PROFILE, ANSWER, target, {"target_level": 3})
    expected = build_messages(RUBRIC, QUESTION.text, ANSWER, role_title=PROFILE.role,
                              jd_context=jd.jd_context(PROFILE, QUESTION.text))
    assert ex["messages"][:2] == expected
    assert jd.check_example(ex, RUBRIC) == []
    assert ex["meta"]["question_id"] == "py-1" and ex["meta"]["target_level"] == 3


@pytest.mark.parametrize("break_it, problem", [
    (lambda t: t["criteria"].pop(), "criteria"),
    (lambda t: t["criteria"][0].update(score=7), "score"),
    (lambda t: t["criteria"][0].update(evidence="words the candidate never said"), "evidence"),
    (lambda t: t.update(feedback=""), "feedback"),
])
def test_format_check_catches_bad_targets(break_it, problem):
    target = jd.training_target(RUBRIC, ANSWER, [_out([3] * 5)] * 3)
    break_it(target)
    ex = jd.training_example(RUBRIC, QUESTION, PROFILE, ANSWER, target, {})
    assert any(problem in p for p in jd.check_example(ex, RUBRIC))
    ex["messages"][2]["content"] = "not json"
    assert any("JSON" in p for p in jd.check_example(ex, RUBRIC))


def _example(qid, scores=(3, 3, 3, 3, 3)):
    target = jd.training_target(RUBRIC, ANSWER, [_out(list(scores))] * 3)
    q = jd.QuestionItem(qid, QUESTION.text, "technical", "python", "bank", PROFILE.id)
    return jd.training_example(RUBRIC, q, PROFILE, ANSWER, target, {})


def test_split_keeps_each_question_on_one_side():
    examples = [_example(f"q{i}") for i in range(30) for _ in range(4)]
    train, val = jd.split_by_question(examples, 0.1)
    assert len(train) + len(val) == 120 and len(val) == 12
    assert not {e["meta"]["question_id"] for e in train} & {e["meta"]["question_id"] for e in val}


def test_score_distribution_per_criterion():
    dist = jd.score_distribution([_example("a", (1, 2, 3, 4, 5)), _example("b", (1, 1, 1, 1, 1))])
    assert dist[RUBRIC.names[0]] == {1: 2, 2: 0, 3: 0, 4: 0, 5: 0}
    assert dist[RUBRIC.names[4]] == {1: 1, 2: 0, 3: 0, 4: 0, 5: 1}


def test_human_rated_answers_are_detected(tmp_path):
    (tmp_path / "wednesday_r1.csv").write_text("item_id,answer,score\ng1,\"" + ANSWER.upper() + "\",3\n", encoding="utf-8")
    gold = jd.gold_answers([tmp_path])
    assert jd.gold_overlap([_example("leak")], gold) == ["leak"]
    assert jd.gold_overlap([_example("fine")], jd.gold_answers([tmp_path / "missing"])) == []
    # the repo's own human-rated sample is picked up by default
    assert jd.gold_answers()


# ── teacher: cache, seeds, budget, rate limits ──
class _FakeTransport:
    def __init__(self, replies):
        self.replies, self.bodies = list(replies), []

    async def post(self, url, headers, body, timeout):
        self.bodies.append(body)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def _reply(text="{}", tokens=100):
    return {"choices": [{"message": {"content": text}}], "usage": {"total_tokens": tokens}}


def test_calls_are_cached_and_samples_get_their_own_seed(tmp_path):
    inner = _FakeTransport([_reply("a"), _reply("b")])
    t = CachingTransport(inner, tmp_path)
    body = {"model": "m", "messages": [{"role": "user", "content": "hi"}]}

    async def run():
        with sample(0):
            first = await t.post("u", {}, body, 1)
        with sample(1):
            second = await t.post("u", {}, body, 1)
        with sample(0):
            again = await t.post("u", {}, body, 1)
        return first, second, again

    first, second, again = asyncio.run(run())
    assert [b["seed"] for b in inner.bodies] == [0, 1]
    assert again == first and second != first and t.hits == 1 and t.misses == 2


def test_budget_stops_for_the_day_and_is_shared_between_runs(tmp_path):
    limits = Limits(requests_per_minute=100, tokens_per_minute=10**6, tokens_per_day=1_000, requests_per_day=100)
    b = Budget(limits, tmp_path / "budget.json")
    asyncio.run(b.before_call(600))
    b.after_call(600)
    again = Budget(limits, tmp_path / "budget.json")                     # a new run on the same day
    assert again.today["tokens"] == 600
    with pytest.raises(DailyLimitReached):
        asyncio.run(again.before_call(600))


def test_per_minute_limit_waits_instead_of_failing(tmp_path):
    now = [0.0]
    waits = []

    async def fake_sleep(s):
        waits.append(s)
        now[0] += s

    b = Budget(Limits(requests_per_minute=2, tokens_per_minute=10**6, tokens_per_day=10**9, requests_per_day=10**6),
               tmp_path / "b.json", clock=lambda: now[0], sleep=fake_sleep)

    async def run():
        for _ in range(3):
            await b.before_call(10)

    asyncio.run(run())
    assert waits and sum(waits) >= 59


def test_rate_limit_replies(tmp_path):
    from core.llm.client import LLMError

    assert retry_after_s("Rate limit reached ... Please try again in 7m12.5s.") == pytest.approx(432.5)
    assert retry_after_s("Please try again in 2.25s") == pytest.approx(2.25)
    assert retry_after_s("no hint") is None
    slept = []

    async def fake_sleep(s):
        slept.append(s)

    short = _FakeTransport([LLMError("HTTP 429 from u: Please try again in 1.5s"), _reply()])
    asyncio.run(CachingTransport(short, tmp_path / "a", sleep=fake_sleep).post("u", {}, {"x": 1}, 1))
    assert slept == [1.5]
    long = _FakeTransport([LLMError("HTTP 429 from u: tokens per day (TPD): Please try again in 41m3s")])
    with pytest.raises(DailyLimitReached):
        asyncio.run(CachingTransport(long, tmp_path / "b", sleep=fake_sleep).post("u", {}, {"x": 2}, 1))


def test_teacher_specific_fields_are_sent_and_part_of_the_cache_key(tmp_path):
    inner = _FakeTransport([_reply("a")])
    t = CachingTransport(inner, tmp_path, extra_body={"big": {"reasoning_effort": "low"}})
    asyncio.run(t.post("u", {}, {"model": "big", "messages": []}, 1))
    asyncio.run(t.post("u", {}, {"model": "big", "messages": []}, 1))     # cached: no second call
    assert inner.bodies == [{"model": "big", "messages": [], "reasoning_effort": "low"}]
