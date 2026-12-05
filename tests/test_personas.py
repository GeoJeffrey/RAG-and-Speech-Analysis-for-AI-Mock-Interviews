import pytest

from core.interviewer.personas import get_persona, load_personas, persona_for
from core.interviewer.policy import ROUND_TYPES
from core.interviewer.qgen import build_messages


def test_two_personas_with_distinct_voices_and_question_types():
    personas = load_personas()
    assert set(personas) == {"priya", "arjun"}
    priya, arjun = personas["priya"], personas["arjun"]
    assert (priya.name, priya.title) == ("Priya Shah", "Technical Lead")
    assert (arjun.name, arjun.title) == ("Arjun Mehta", "HR Manager")
    assert priya.voice_hint["names"] != arjun.voice_hint["names"]
    assert set(priya.asks).isdisjoint(arjun.asks)
    assert priya.public() == {"id": "priya", "name": "Priya Shah", "title": "Technical Lead", "voice_hint": priya.voice_hint}


@pytest.mark.parametrize("qtype, who", [("technical", "priya"), ("situational", "priya"), ("behavioural", "arjun")])
def test_question_type_decides_who_asks_in_a_panel(qtype, who):
    assert persona_for("panel", qtype).id == who


@pytest.mark.parametrize("round_type", ["mixed", "technical", "hr", "stress"])
def test_other_rounds_keep_one_interviewer(round_type):
    assert persona_for(round_type, "technical") is None and persona_for(round_type, "behavioural") is None


def test_panel_is_a_round_type_and_persona_style_reaches_the_prompt():
    assert "panel" in ROUND_TYPES
    assert get_persona(None) is None and get_persona("nobody") is None
    priya = get_persona("priya")
    messages = build_messages(role_title="Backend Engineer", level="fresher", round_type="panel", skill_name="SQL",
                              difficulty=2, question_type="technical", jd_context="", resume_context="",
                              asked_questions=[], examples=[], style=priya.style)
    assert "Interview style: Priya, a technical lead: direct and precise" in messages[1]["content"]


def test_duplicate_question_type_owner_is_rejected(tmp_path):
    bad = tmp_path / "personas.yaml"
    bad.write_text("personas:\n"
                   "  - {id: a, name: A, title: T, asks: [technical], style: s}\n"
                   "  - {id: b, name: B, title: T, asks: [technical], style: s}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="asked by both"):
        load_personas(str(bad))
