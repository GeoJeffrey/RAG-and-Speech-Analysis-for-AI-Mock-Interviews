import asyncio

import pytest

from core.interviewer import QuestionBank
from core.interviewer.qgen import (
    bank_examples, build_messages, check_question, clean_ack, generate_question, jaccard, near_duplicate,
    pick_type, verify_grounding,
)
from core.llm import LLMError
from core.llm.prompts import QGEN_VERSION

from .conftest import chat_reply

RESUME = "[Projects] Built a drone that detects ripe mangoes; trained a YOLOv8 model to 91% precision."
JD = "[Requirements] Experience deploying computer vision models on edge devices."
GOOD = "In your mango-detection project you used YOLOv8; how would you shrink the model to run on the drone itself?"
ASKED = ["Tell me about a team project you enjoyed and what your part in it was?"]


def make_args(**overrides):
    args = dict(role_title="ML Engineer", level="fresher", round_type="technical", skill_name="Machine learning",
                difficulty=3, question_type="technical", jd_context=JD, resume_context=RESUME,
                asked_questions=ASKED, examples=["How would you deploy a model with a strict latency budget?"])
    args.update(overrides)
    return args


# ── validation ──────────────────────────────────────────────────────────────
def test_check_question_accepts_a_good_question():
    assert check_question(GOOD, ASKED) is None


@pytest.mark.parametrize("question, reason", [
    ("Explain how you would shrink the YOLOv8 model for the drone.", 'ending with "?"'),
    ("Why YOLOv8 for this?", "too short"),
    ("How " + "really " * 60 + "?", "too long"),
    # Seen from qwen2.5:1.5b in a real run: two questions in one.
    ("How would you optimise the model for the Jetson Nano? What trade-offs would you consider on model size?",
     "more than one question"),
])
def test_check_question_rejects_format_problems(question, reason):
    assert reason in check_question(question, ASKED)


def test_near_duplicates_are_rejected_by_token_jaccard():
    paraphrase = "Tell me about a team project that you enjoyed, and what was your part in it?"
    assert jaccard(paraphrase, ASKED[0]) >= 0.6
    assert near_duplicate(paraphrase, ASKED) == ASKED[0]
    assert "repeats an earlier question" in check_question(paraphrase, ASKED)
    assert near_duplicate(GOOD, ASKED) is None


def test_grounding_is_kept_only_when_it_appears_in_the_resume_or_jd():
    assert verify_grounding("trained a YOLOv8 model", resume_text=RESUME, jd_text=JD) == \
        ("trained a YOLOv8 model", "resume")
    assert verify_grounding('"deploying computer vision models"', resume_text=RESUME, jd_text=JD) == \
        ("deploying computer vision models", "jd")
    assert verify_grounding("led a team of ten engineers", resume_text=RESUME, jd_text=JD) == ("", None)
    assert verify_grounding("", resume_text=RESUME, jd_text=JD) == ("", None)


def test_ack_type_and_examples_helpers():
    assert clean_ack("  Thanks,   that was clear. ") == "Thanks, that was clear."
    assert clean_ack("Great. What else?") == ""            # a second question is not allowed
    assert pick_type("situational", "behavioural") == "situational"
    assert pick_type("technical", "behavioural") == "behavioural"   # the policy decides the family
    assert pick_type("nonsense", "technical") == "technical"
    bank = QuestionBank.load().questions
    examples = bank_examples(bank, "sql", 3)
    hard_sql = {q.text for q in bank if q.skill == "sql" and q.difficulty == 3}
    assert len(examples) == 2 and set(examples) <= hard_sql   # the closest difficulty comes first
    assert bank_examples(bank, "sql", 3) == examples           # and the choice is stable


def test_prompt_lists_asked_questions_context_and_examples():
    messages = build_messages(**make_args(previous_answer="I trained it on 1,200 images."))
    user = messages[1]["content"]
    assert f"- {ASKED[0]}" in user
    assert RESUME in user and JD in user
    assert "3 (design and trade-offs)" in user and "Role: ML Engineer (fresher level)" in user
    assert "How would you deploy a model with a strict latency budget?" in user
    assert "I trained it on 1,200 images." in user
    empty = build_messages(**make_args(asked_questions=[], jd_context="", resume_context="none"))[1]["content"]
    assert "Questions already asked (do not repeat or paraphrase):\nnone" in empty
    assert "Resume lines about this skill:\nnone" in empty


# ── generation ──────────────────────────────────────────────────────────────
def test_generate_returns_validated_grounded_question(make_client):
    reply = {"ack": "Thanks.", "question": GOOD, "type": "technical", "grounding": "trained a YOLOv8 model"}
    client, transport = make_client(lambda url, body: chat_reply(reply))
    q = asyncio.run(generate_question(client, **make_args(previous_answer="I trained it on 1,200 images.")))
    assert q.question == GOOD and q.grounding == "trained a YOLOv8 model" and q.grounding_source == "resume"
    assert q.attempts == 1 and q.prompt_version == QGEN_VERSION and q.ack == "Thanks."
    assert len(transport.calls) == 1
    first = asyncio.run(generate_question(client, **make_args()))   # no previous answer: no acknowledgement
    assert first.ack == ""


def test_invented_grounding_is_cleared(make_client):
    reply = {"question": GOOD, "type": "technical", "grounding": "won a national robotics award"}
    client, _ = make_client(lambda url, body: chat_reply(reply))
    q = asyncio.run(generate_question(client, **make_args()))
    assert q.question == GOOD and q.grounding == "" and q.grounding_source is None


def test_retry_once_with_the_reason_then_succeed(make_client):
    replies = iter([{"question": ASKED[0]}, {"question": GOOD, "grounding": ""}])
    client, transport = make_client(lambda url, body: chat_reply(next(replies)))
    q = asyncio.run(generate_question(client, **make_args()))
    assert q.question == GOOD and q.attempts == 2
    retry = transport.calls[1][1]["messages"][-1]["content"]
    assert "rejected because it repeats an earlier question" in retry


def test_two_failed_checks_return_none_for_a_bank_fallback(make_client):
    client, transport = make_client(lambda url, body: chat_reply({"question": "Any questions"}))
    assert asyncio.run(generate_question(client, **make_args())) is None
    assert len(transport.calls) == 2


def test_model_errors_propagate_to_the_caller(make_client):
    client, _ = make_client(lambda url, body: RuntimeError("offline"))
    with pytest.raises(LLMError):
        asyncio.run(generate_question(client, **make_args()))


def test_uses_the_qgen_role(make_client):
    client, transport = make_client(lambda url, body: chat_reply({"question": GOOD}), env={"LLM_QGEN_MODEL": "ollama/tiny:1b"})
    asyncio.run(generate_question(client, **make_args()))
    assert transport.calls[0][1]["model"] == "tiny:1b"
    assert client.config.role("qgen").temperature == 0.7 and client.config.role("qgen").max_tokens == 300
