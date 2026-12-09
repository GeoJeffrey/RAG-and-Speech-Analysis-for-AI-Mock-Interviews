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
