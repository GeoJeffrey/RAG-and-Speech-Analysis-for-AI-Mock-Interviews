import asyncio
import itertools

from core.llm.prompts import JUDGE_PLAIN_VERSION
from core.scoring import rubric_for, score_answer, score_answer_plain
from core.scoring.judge import evidence_in_answer, overall_from_criteria, overall_from_plain

from .conftest import chat_reply

ANSWER = ("In my final year project I led a team of three to build a drone that detects mangoes. "
          "I trained a YOLOv8 model and we reached 91% precision on the test set.")


def judge_payload(score: int, evidence: str = "I trained a YOLOv8 model") -> dict:
    rubric = rubric_for("behavioural")
    return {
        "criteria": [{"name": c.name, "score": score, "evidence": evidence, "reason": "ok"} for c in rubric.criteria],
        "model_answer_hint": "Use STAR.",
        "feedback": "Good specifics.",
    }


def test_rubrics_load_and_alias():
    assert rubric_for("technical").names[1] == "correctness"
    assert rubric_for("stress").id == "behavioural"
    assert "Anchors" in rubric_for("situational").as_prompt_text()


def test_overall_mapping():
    r = rubric_for("behavioural")
    assert overall_from_criteria(r, {c.name: 5 for c in r.criteria}) == 100.0
    assert overall_from_criteria(r, {c.name: 1 for c in r.criteria}) == 0.0
    assert overall_from_criteria(r, {}) is None


def test_median_of_samples_and_confidence(make_client):
    scores = itertools.cycle([3, 4, 5])
    client, transport = make_client(lambda url, body: chat_reply(judge_payload(next(scores))))
    result = asyncio.run(score_answer(client, rubric_for("behavioural"), "Tell me about a project.", ANSWER, samples=3))
    assert result.status == "ok"
    assert len(transport.calls) == 3
    assert all(c.score == 4.0 for c in result.criteria.values())
    assert 0 < result.confidence < 1
    assert result.overall == 75.0
    assert result.criteria["specificity"].evidence_verified


def test_invented_evidence_is_dropped(make_client):
    client, _ = make_client(lambda url, body: chat_reply(judge_payload(5, evidence="I managed a budget of 2 crore")))
    result = asyncio.run(score_answer(client, rubric_for("behavioural"), "Q?", ANSWER, samples=1))
    crit = result.criteria["specificity"]
    assert crit.evidence == "" and not crit.evidence_verified


def test_failure_is_not_zero(make_client):
    client, _ = make_client(lambda url, body: RuntimeError("model offline"))
    result = asyncio.run(score_answer(client, rubric_for("technical"), "Q?", ANSWER, samples=2))
    assert result.status == "failed"
    assert result.overall is None
    assert "model offline" in result.error


def test_empty_answer_scores_lowest_without_calling_model(make_client):
    client, transport = make_client(lambda url, body: chat_reply(judge_payload(5)))
    result = asyncio.run(score_answer(client, rubric_for("technical"), "Q?", "  ", samples=3))
    assert result.status == "no_answer" and result.overall == 0.0
    assert transport.calls == []


def test_evidence_matching_ignores_case_and_punctuation():
    assert evidence_in_answer("i trained a YOLOv8 model", "...I trained a YOLOv8-model!")
    assert not evidence_in_answer("", "anything")


# ── plain baseline judge ────────────────────────────────────────────────────
def test_plain_judge_single_overall_score(make_client):
    client, transport = make_client(lambda url, body: chat_reply({"score": 7, "feedback": "Clear and concrete."}))
    result = asyncio.run(score_answer_plain(client, "Tell me about a project.", ANSWER, role_title="ML engineer"))
    assert result.status == "ok"
    assert len(transport.calls) == 1                        # one sample, no repeats
    assert list(result.criteria) == ["overall"]
    crit = result.criteria["overall"]
    assert crit.score == 7.0 and crit.samples == 1 and crit.evidence == "" and not crit.evidence_verified
    assert result.overall == 66.7                           # (7 - 1) / 9 * 100
    assert result.confidence is None
    assert result.feedback == "Clear and concrete."
    assert result.prompt_version == JUDGE_PLAIN_VERSION
    # No rubric in the prompt.
    system = transport.calls[0][1]["messages"][0]["content"]
    assert "rubric" not in system.lower() and "1 (very poor) to 10" in system


def test_plain_overall_mapping():
    assert overall_from_plain(1) == 0.0
    assert overall_from_plain(10) == 100.0


def test_plain_judge_failure_is_not_zero(make_client):
    client, _ = make_client(lambda url, body: RuntimeError("model offline"))
    result = asyncio.run(score_answer_plain(client, "Q?", ANSWER))
    assert result.status == "failed"
    assert result.overall is None and result.criteria == {}
    assert "model offline" in result.error


def test_plain_judge_out_of_range_score_fails(make_client):
    client, _ = make_client(lambda url, body: chat_reply({"score": 42}))
    result = asyncio.run(score_answer_plain(client, "Q?", ANSWER))
    assert result.status == "failed" and result.overall is None
