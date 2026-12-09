"""Regression tests for the bugs found in the first real v1 interviews (9 Dec 2026).

Each test uses the exact text or numbers seen in that data."""
import asyncio

import pytest

from core.interviewer.qgen import check_question, clean_question, generate_question
from core.scoring import rubric_for, score_answer
from core.scoring.judge import implausible

from .conftest import chat_reply

REPEATED = ("Describe a time you had to write documentation that other people relied on. "
            "Describe a time you had to write documentation that other people relied on.")
PREAMBLE = ("I understand. Let me see if I can connect the dots from your resume to the question. "
            "Describe a time you had to write documentation that other people relied on.")
LEAKED = ("Storing passwords securely is crucial to protect against unauthorized access and ensure data integrity. "
          "I believe using a combination of hashing and salting is more effective. "
          "How should passwords be stored, and why is plain hashing not enough?")
GOOD = "How should passwords be stored, and why is plain hashing not enough?"
SECOND = ("Describe a time you had to write documentation that other people relied on?")


# ── 3: broken question text ─────────────────────────────────────────────────
def test_repeated_sentence_is_removed():
    cleaned = clean_question(REPEATED)
    assert cleaned == "Describe a time you had to write documentation that other people relied on."
    assert check_question(REPEATED, []) == "it repeats a sentence; say it once"   # and is caught if not cleaned first


def test_chatty_preamble_is_stripped():
    cleaned = clean_question(PREAMBLE)
    assert cleaned == "Describe a time you had to write documentation that other people relied on."
    assert "it starts with a chatty preface" in check_question(PREAMBLE, [])


def test_an_answer_leaked_into_the_question_is_rejected():
    assert "states facts or opinions" in check_question(clean_question(LEAKED), [])
    assert check_question(GOOD, []) is None


def test_a_lead_in_that_ties_to_the_resume_is_allowed():
    q = "In your mango-detection project you used YOLOv8. How would you shrink the model to run on the drone?"
    assert check_question(q, []) is None


@pytest.mark.parametrize("bad", [REPEATED, PREAMBLE, LEAKED])
def test_generation_retries_once_then_falls_back_to_the_bank(make_client, bad):
    client, transport = make_client(lambda url, body: chat_reply({"question": bad}))
    args = dict(role_title="SRE", level="fresher", round_type="technical", skill_name="Security", difficulty=2,
                question_type="technical", jd_context="[Requirements] secrets", resume_context="[Skills] Python",
                asked_questions=[], examples=[])
    # Repeated and preamble texts clean up to an imperative without "?", so all three are rejected twice.
    assert asyncio.run(generate_question(client, **args)) is None   # the caller then asks a bank question
    assert len(transport.calls) == 2
    assert "rejected because" in transport.calls[1][1]["messages"][-1]["content"]


def test_a_cleaned_preamble_question_is_used_when_it_is_a_real_question(make_client):
    reply = {"question": "I understand. Let me think. How would you rotate a leaked database password?"}
    client, transport = make_client(lambda url, body: chat_reply(reply))
    args = dict(role_title="SRE", level="fresher", round_type="technical", skill_name="Security", difficulty=2,
                question_type="technical", jd_context="[Requirements] secrets", resume_context="[Skills] Python",
                asked_questions=[], examples=[])
    q = asyncio.run(generate_question(client, **args))
    assert q is not None and q.question == "How would you rotate a leaked database password?" and q.attempts == 1


# ── 5 and 6: judge output that is not an assessment ─────────────────────────
ANSWER = ("So, merge combines data frames using common columns or keys, similar to a SQL join. Concat stacks "
          "data frames along an axis, and join combines on the index. I use merge when two tables share an id.")


def _payload(score: int) -> dict:
    return {"criteria": [{"name": c.name, "score": score, "evidence": "", "reason": "x"}
                         for c in rubric_for("technical").criteria], "feedback": "f", "model_answer_hint": "h"}


def test_all_minimum_scores_for_a_real_answer_are_not_a_score(make_client):
    client, transport = make_client(lambda url, body: chat_reply(_payload(1)))
    result = asyncio.run(score_answer(client, rubric_for("technical"),
                                      "What is the difference between merge, join and concat in pandas?", ANSWER,
                                      samples=1))
    assert result.status == "failed" and result.overall is None and not result.criteria   # null, never 0
    assert "implausible" in (result.error or "")
    assert len(transport.calls) == 2                                                      # one warmer retry


def test_a_plausible_second_attempt_is_used(make_client):
    replies = iter([_payload(1), _payload(4)])
    client, _ = make_client(lambda url, body: chat_reply(next(replies)))
    result = asyncio.run(score_answer(client, rubric_for("technical"), "Q?", ANSWER, samples=1))
    assert result.status == "ok" and result.overall == 75.0


def test_an_unparseable_judge_reply_is_failed_not_zero(make_client):
    client, _ = make_client(lambda url, body: chat_reply("not json at all"))
    result = asyncio.run(score_answer(client, rubric_for("technical"), "Q?", ANSWER, samples=1))
    assert result.status == "failed" and result.overall is None


def test_implausible_only_flags_substantive_answers():
    from core.scoring.judge import CriterionScore
    ones = {"a": CriterionScore("a", 1.0, 0.0, "", "", False, 1)}
    assert implausible(ones, ANSWER)
    assert not implausible(ones, "I do not know.")          # a short answer may really deserve the minimum
    assert not implausible({"a": CriterionScore("a", 2.0, 0.0, "", "", False, 1)}, ANSWER)


# ── 7 and 8: report text ────────────────────────────────────────────────────
def test_report_narrative_checks():
    pytest.importorskip("fastapi")
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))
    from app.services.interview import (
        HOW_TO, NO_ANSWERS_TEXT, _narrative_problem, _PracticeItem, _ReportOut, fallback_narrative,
    )

    third = _ReportOut(summary="The candidate demonstrated strong communication skills.", strengths=[], practice_next=[])
    assert "the candidate" in _narrative_problem(third, {"security"})
    assessor = _ReportOut(summary="You did fine.", practice_next=[
        _PracticeItem(skill="Security", why="You were vague.", how="Provide feedback on password hashing.")])
    assert "assessor" in _narrative_problem(assessor, {"security"})
    wrong_skill = _ReportOut(summary="You did fine.", practice_next=[
        _PracticeItem(skill="Testing", why="You were vague.", how="Write one test.")])
    assert "not in the results" in _narrative_problem(wrong_skill, {"security"})
    good = _ReportOut(summary="You explained hashing clearly.", practice_next=[
        _PracticeItem(skill="Security", why="You skipped salting.", how="Write two sentences on why salts exist.")])
    assert _narrative_problem(good, {"security"}) is None

    blocks = {"security": {"name": "Security", "lines": ["x"], "criteria": {"correctness": [2.0], "clarity": [4.0]}},
              "testing": {"name": "Testing", "lines": ["y"], "criteria": {"depth": [4.5], "clarity": [4.5]}}}
    plain = fallback_narrative(63.0, blocks)
    text = " ".join([plain["summary"], *plain["strengths"], *[f"{i['why']} {i['how']}" for i in plain["practice_next"]]])
    assert "candidate" not in text.lower() and plain["practice_next"][0]["skill"] == "Security"
    assert plain["practice_next"][0]["how"] == HOW_TO["correctness"]          # something the user can do
    assert all(i["skill"] != "Testing" for i in plain["practice_next"])        # 4.5/5 needs no practice
    assert "You did not answer any questions" in NO_ANSWERS_TEXT


def test_an_empty_session_gets_no_invented_summary(api):
    """The panel session with no answers said "strong communication skills" (it was invented)."""
    from app.services import interview
    from app.db import SessionLocal
    from app.models import Document, InterviewSession, User

    async def flow():
        async with SessionLocal() as db:
            user = User(email="x@example.com", password_hash="x", name="X")
            db.add(user)
            await db.flush()
            doc = Document(user_id=user.id, kind="resume", filename="r.txt", markdown="Python", status="ready")
            jd = Document(user_id=user.id, kind="jd", filename="j.txt", markdown="Python", status="ready")
            db.add_all([doc, jd])
            await db.flush()
            s = InterviewSession(user_id=user.id, resume_id=doc.id, jd_id=jd.id, role_title="SRE", round_type="panel",
                                 max_questions=4, policy="adaptive", status="scoring", skill_state={})
            db.add(s)
            await db.commit()
            await interview.build_report(db, s.id)
            await db.refresh(s)
            return s.report, s.overall_score

    report, overall = asyncio.run(flow())
    assert overall is None and report["answered"] == 0 and report["scored"] == 0
    assert report["summary"] == interview.NO_ANSWERS_TEXT
    assert report["strengths"] == [] and report["practice_next"] == []


# ── 4 and P2-10: follow-ups ─────────────────────────────────────────────────
def _quick_check(api, make_client, monkeypatch, replies, answer, used=()):
    from app.services import interview
    it = iter(replies)
    client, transport = make_client(lambda url, body: chat_reply(next(it)))
    monkeypatch.setattr(interview, "get_llm", lambda: client)
    out = asyncio.run(interview.quick_check("technical", "How do you store passwords?", answer,
                                            asked=["How do you store passwords?"], used=list(used)))
    return out, transport


def test_a_long_specific_answer_never_gets_a_follow_up(api, make_client, monkeypatch):
    long_answer = "I hash passwords with Argon2id and a per-user salt. " * 8   # 70+ words
    out, transport = _quick_check(api, make_client, monkeypatch,
                                  [{"needs_followup": True, "followup_question": "Why?"}], long_answer)
    assert out.needs_followup is False and len(transport.calls) == 0       # not even asked


def test_a_vague_answer_gets_one_validated_follow_up(api, make_client, monkeypatch):
    out, _ = _quick_check(api, make_client, monkeypatch, [
        {"needs_followup": True, "followup_question": "What did you personally change in the login code after that?"}],
        "We just used a secure method.")
    assert out.needs_followup and out.followup_question.endswith("?")


@pytest.mark.parametrize("bad", [
    "I understand. Let me think. What did you personally change in the login code after that?",
    "Hashing is crucial. I believe salting is more effective. What did you change in the login code?",
    "Can you provide a concrete example of how you stored them in the login code?",
])
def test_a_bad_follow_up_is_retried_once_then_dropped(api, make_client, monkeypatch, bad):
    out, transport = _quick_check(api, make_client, monkeypatch,
                                  [{"needs_followup": True, "followup_question": bad}] * 2, "We just used a secure method.")
    # The first two are fixed by cleaning or rejected; the generic and opinionated ones end up with no follow-up.
    if out.needs_followup:
        assert out.followup_question == "What did you personally change in the login code after that?"
    else:
        assert len(transport.calls) == 2 and "rejected because" in transport.calls[1][1]["messages"][-1]["content"]


def test_transitions_are_spoken_text_for_main_questions_follow_ups_and_the_end(api):
    from app.models import Turn
    from app.services.interview import transition_for
    main = Turn(skill="kubernetes", is_followup=False)
    assert transition_for(main).startswith("Let's move on to ") and transition_for(main).endswith(".")
    assert transition_for(Turn(skill="teamwork", is_followup=False)) == "Let's talk about teamwork next."
    assert "little more about that" in transition_for(Turn(skill="kubernetes", is_followup=True))
    assert "last question" in transition_for(None)
