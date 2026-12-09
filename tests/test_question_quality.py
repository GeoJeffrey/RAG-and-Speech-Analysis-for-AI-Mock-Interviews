"""Question quality in the study: follow-ups (10), no repeats (11), questions only about the job's and resume's skills (12)."""
import asyncio
import sys
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))

from app.services import interview as iv  # noqa: E402
from core.interviewer import AdaptivePolicy, InterviewState, QuestionBank, SkillModel  # noqa: E402

SRE_JD = "Site Reliability Engineer. Requirements: Python, Kubernetes, Linux, CI/CD, Terraform, monitoring."
SRE_RESUME = "Built Docker images and a GitHub Actions pipeline; wrote Python scripts for deployments."


def test_a_pandas_question_is_never_asked_for_a_site_reliability_job():
    """Root cause of the v1 report: the Python skill's bank includes pandas questions, used as the fallback."""
    bank = QuestionBank.load()
    out = iv.exclude_bank_ids(bank.questions, [], f"{SRE_JD}\n{SRE_RESUME}")
    assert "dt-py-2" in out and "dt-py-1" in out and "dt-py-3" in out          # the three pandas questions
    pandas_ids = {q.id for q in bank.questions if "pandas" in q.text.lower()}
    assert pandas_ids <= out
    # ...and the policy then never picks one, whatever the seed.
    state = InterviewState(round_type="technical", max_questions=8)
    state.excluded = out
    model = SkillModel.from_priors([("python", 1.0)])
    for seed in range(30):
        n = AdaptivePolicy(seed=seed).choose(model, bank, state, {"python": "technical"})
        assert n is None or n.question is None or "pandas" not in n.question.text.lower()


def test_a_pandas_question_is_allowed_when_the_job_or_resume_mentions_pandas():
    bank = QuestionBank.load()
    out = iv.exclude_bank_ids(bank.questions, [], "Data analyst. Python, pandas and SQL.")
    assert "dt-py-2" not in out


def test_questions_from_recent_sessions_and_near_duplicates_are_excluded():
    bank = QuestionBank.load()
    q = next(x for x in bank.questions if x.skill == "python" and "pandas" not in x.text.lower())
    out = iv.exclude_bank_ids(bank.questions, [], f"{SRE_JD}\n{SRE_RESUME}")
    assert q.id not in out
    again = iv.exclude_bank_ids(bank.questions, [q.text], f"{SRE_JD}\n{SRE_RESUME}")              # asked in this session
    assert q.id in again
    reworded = iv.exclude_bank_ids(bank.questions, [q.text.rstrip("?") + " exactly?"], f"{SRE_JD}\n{SRE_RESUME}")
    assert q.id in reworded                                                                      # near-identical wording


def test_follow_ups_start_differently_each_time(monkeypatch):
    from core.llm import LLMError  # noqa: F401
    answers = iter(['{"needs_followup": true, "reason": "vague", "followup_question": "What was the result of the migration, in numbers, once it finished?"}',
                    '{"needs_followup": true, "reason": "vague", "followup_question": "Which part of the migration did you personally design and build?"}'])
    seen_prompts = []

    class FakeLLM:
        async def chat_json(self, role, messages, schema, **kw):
            seen_prompts.append(messages[-1]["content"])
            raw = next(answers)
            return schema.model_validate_json(raw), type("C", (), {"text": raw})()
    monkeypatch.setattr(iv, "get_llm", lambda: FakeLLM())
    used = ["What was the result, and how did you measure it?"]
    out = asyncio.run(iv.quick_check("technical", "Tell me about a migration.", "We moved it.", asked=["Tell me about a migration."], used=used))
    assert out.needs_followup and out.followup_question == "Which part of the migration did you personally design and build?"
    assert any("starts the same way" in p for p in seen_prompts)   # the repeat was rejected with the reason


def test_a_detailed_answer_and_only_one_follow_up_per_question():
    long_answer = " ".join(["word"] * iv.SUBSTANTIVE_WORDS)
    out = asyncio.run(iv.quick_check("technical", "Q?", long_answer))
    assert not out.needs_followup
    from core.interviewer.policy import should_follow_up
    for round_type in ("hr", "technical", "mixed", "panel", "stress"):
        assert should_follow_up(True, 0, round_type) is True
        assert should_follow_up(True, 1, round_type) is False


# ── found in the first real local interviews (throwaway database, real models) ────────────────────────────────
def _fake_say(monkeypatch, say):
    class FakeLLM:
        async def chat_json(self, role, messages, schema, **kw):
            return schema(say=say), None
    monkeypatch.setattr(iv, "get_llm", lambda: FakeLLM())


def test_the_model_cannot_put_its_own_answer_in_front_of_a_bank_question(monkeypatch):
    """The first question of a real interview was spoken as: "That's a good question. I would start by identifying
    bottlenecks ... How would you speed up a CI pipeline that takes 40 minutes?" The bank text is now used as written."""
    question = "How would you speed up a CI pipeline that takes 40 minutes?"
    leaked = ("That's a good question. I would start by identifying bottlenecks in the pipeline and optimizing those "
              "areas. Automated testing can also speed it up. " + question)
    _fake_say(monkeypatch, leaked)
    said = asyncio.run(iv.phrase("technical", "I fixed deploys by scripting them.", question, "resume"))
    assert said == f"Thanks. {question}"
    _fake_say(monkeypatch, f"The scripting detail is clear. {question}")
    assert asyncio.run(iv.phrase("technical", "answer", question, "")) == f"The scripting detail is clear. {question}"
    _fake_say(monkeypatch, f"I think it is important to automate. {question}")
    assert asyncio.run(iv.phrase("technical", "answer", question, "")).startswith("Thanks. ")   # an opinion is not an acknowledgement


def test_a_review_with_null_fields_is_accepted():
    from core.coding.review import Review
    r = Review.model_validate({"approach": "Brute force.", "time_complexity": "O(n)", "space_complexity": "O(1)",
                               "stronger_approach": None, "improve": None, "edge_cases": None, "follow_up": None,
                               "scores": {"approach": 2, "complexity": 2, "clarity": 3}})
    assert r.stronger_approach == "" and r.edge_cases == [] and r.follow_up == ""


def test_sqlite_waits_for_a_lock_instead_of_failing():
    """"database is locked" lost a score and a report in a real interview (scorer, live socket and coding clock all write)."""
    import os, tempfile
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{tempfile.mkdtemp()}/t.db"
    for mod in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[mod]
    from app import db

    async def pragmas():  # busy_timeout is what matters
        async with db.engine.connect() as c:
            mode = (await c.exec_driver_sql("PRAGMA journal_mode")).scalar()
            wait = (await c.exec_driver_sql("PRAGMA busy_timeout")).scalar()
        return mode, wait
    mode, wait = asyncio.run(pragmas())
    assert wait >= 30000


def test_a_review_without_scores_keeps_its_text_and_has_no_rubric_score():
    from core.coding.review import Review, score
    r = Review.model_validate({"approach": "Brute force.", "time_complexity": "O(n^2)", "space_complexity": "O(1)",
                               "improve": "Remember the lowest price so far."})
    out = score(0, 9, r, hints_used=1)
    assert r.approach and out["overall"] is None and out["correctness"] is not None


def test_a_partial_review_is_usable_and_an_empty_one_is_not():
    from core.coding.review import Review
    assert Review.model_validate({"improve": "Remember the lowest price so far."}).usable
    assert not Review.model_validate({"scores": {"approach": 1, "complexity": 1, "clarity": 1}}).usable


def test_the_spoken_review_addresses_you_not_the_candidate():
    from core.coding.review import Review, to_you
    assert to_you("The candidate correctly identified the brute force approach. They started with it.") == \
        "You correctly identified the brute force approach. You started with it."
    assert to_you("The candidate's code and their approach are fine for them.") == "Your code and your approach are fine for you."
    r = Review.model_validate({"works": "The candidate used a set.", "improve": "They should remember the lowest price."})
    assert r.works == "You used a set." and r.improve == "You should remember the lowest price."
