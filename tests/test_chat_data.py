"""finetune/chat_data.py and profiles.py: the interviewer training data (no models)."""
import json
import sys
from collections import Counter
from pathlib import Path

import pytest

from core.interviewer.qgen import build_messages
from finetune import chat_data as cd
from finetune import profiles as pf
from finetune.judge_data import Profile, load_profiles

PROFILE = next(p for p in load_profiles() if p.id == "backend-fresher")


def test_prompts_are_the_apps():
    kwargs = cd.qgen_kwargs(PROFILE, skill_name="Python", difficulty=2, question_type="technical", round_type="mixed",
                            asked=[], examples=["What is a list?"], previous_answer="", persona_id=None)
    assert cd.qgen_prompt(PROFILE, skill_name="Python", difficulty=2, question_type="technical", round_type="mixed",
                          asked=[], examples=["What is a list?"], previous_answer="", persona_id=None) \
        == build_messages(**kwargs)
    assert "FastAPI" in kwargs["resume_context"] or "Python" in kwargs["resume_context"]
    panel = cd.qgen_kwargs(PROFILE, skill_name="Teamwork", difficulty=1, question_type="behavioural", round_type="panel",
                           asked=[], examples=[], previous_answer="", persona_id="arjun")
    assert "Arjun" in panel["style"]
    assert "focused technical" in cd.quick_check_prompt("technical", "Q?", "A")[1]["content"]
    assert "Priya" in cd.ack_prompt("panel", "Q?", "A", "priya")[0]["content"]


def test_round_styles_match_the_app():
    pytest.importorskip("fastapi")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))
    from app.services.interview import STYLES

    assert cd.STYLES == STYLES


@pytest.mark.parametrize("question, problem", [
    ("In your hostel complaint tracker, how did you design the PostgreSQL schema for complaints?", None),
    (" ".join(["word"] * 31) + "?", "over 30 words"),
    ("How did you use FastAPI? And why Postgres?", "not exactly one question"),
    ("How did you test the API and also deploy it?", "two-part"),
    ("Tell me about FastAPI.", "not exactly one question"),
])
def test_question_filters(question, problem):
    found = cd.question_problems(question)
    assert (problem in found) if problem else found == []


def test_questions_must_be_grounded_in_the_resume_or_jd():
    q = "In your hostel complaint tracker, how did you design the PostgreSQL schema for complaints?"
    assert cd.qgen_problems(q, "Hostel complaint tracker: FastAPI + PostgreSQL REST API", PROFILE, []) == []
    assert "not grounded in the resume or JD" in cd.qgen_problems(q, "a project I invented", PROFILE, [])


@pytest.mark.parametrize("ack, problem", [
    ("You moved the refunds tests to pytest and raised coverage.", None),
    ("Great answer, you clearly know pytest well.", "praises"),
    ("That would score 8 out of 10 on coverage.", "mentions a score"),
    ("Why did you choose pytest for coverage?", "asks a question"),
    ("Thank you for sharing that with me today.", "no concrete detail from the answer"),
])
def test_acknowledgement_filters(ack, problem):
    answer = "I wrote pytest tests for the refunds service and raised coverage from 52% to 78%."
    found = cd.ack_problems(ack, answer)
    assert (problem in found) if problem else found == []


def test_follow_up_filters():
    assert cd.followup_problems({"needs_followup": False, "followup_question": ""}) == []
    assert cd.followup_problems({"needs_followup": True, "followup_question": "What did you personally change?"}) == []
    assert cd.followup_problems({"needs_followup": True, "followup_question": ""}) == ["follow-up without a question"]
    assert "two-part" in cd.followup_problems({"needs_followup": True,
                                               "followup_question": "What did you build and also how did you test it?"})


def test_examples_split_by_profile_and_rejections_reported():
    examples = [cd.example("ack", [{"role": "user", "content": "x"}], "Noted.", {"profile": f"p{i % 10}"})
                for i in range(100)]
    train, val = cd.split_by_profile(examples)
    assert len(train) + len(val) == 100 and val
    assert not {e["meta"]["profile"] for e in train} & {e["meta"]["profile"] for e in val}
    assert json.loads(cd.example("qgen", [], {"question": "Q?"}, {})["messages"][-1]["content"]) == {"question": "Q?"}
    report = cd.rejection_report(Counter({("ack", "praises"): 3, ("ack", "over 20 words"): 1}), Counter({"ack": 16}))
    assert report["ack"] == {"kept": 16, "rejected": 4, "rejection_rate": 0.2,
                             "reasons": {"praises": 3, "over 20 words": 1}}


def test_held_out_profiles_never_reach_training(tmp_path):
    ids = {p.id for p in pf.training_profiles()}
    assert not ids & set(pf.HELD_OUT)
    assert {p.id for p in pf.held_out_profiles()} == set(pf.HELD_OUT)


def test_generated_profiles_are_checked_and_saved(tmp_path):
    spec = pf.profile_specs(3)[1]
    assert spec["id"] == "gen-001" and spec["role"] == pf.ROLES[1]
    good = pf._Written(resume=PROFILE.resume, jd=PROFILE.jd)
    assert pf.usable_profile(spec, good).id == "gen-001"
    assert pf.usable_profile(spec, pf._Written(resume="# Name\nPython", jd="Engineer")) is None
    path = tmp_path / "g.yaml"
    pf.save_generated([pf.usable_profile(spec, good)], path)
    assert pf.load_generated(path)[0].resume == PROFILE.resume.strip()


def test_teacher_note_is_added_for_the_teacher_only():
    msgs = cd.qgen_prompt(PROFILE, skill_name="Python", difficulty=2, question_type="technical", round_type="mixed",
                          asked=[], examples=[], previous_answer="", persona_id=None)
    teacher = cd.teacher_qgen_messages(msgs)
    assert teacher[0]["content"].endswith(cd.TEACHER_QGEN_NOTE) and teacher[1] == msgs[1]
    assert cd.TEACHER_QGEN_NOTE not in msgs[0]["content"]          # the training input stays the app's prompt
