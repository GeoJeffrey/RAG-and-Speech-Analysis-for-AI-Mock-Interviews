"""The session report PDF (apps/api/app/services/report_pdf.py): content, wording, fonts."""
import re
import sys
from pathlib import Path

import pytest

pytest.importorskip("fpdf")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "api"))

from app.services import report_pdf as rp  # noqa: E402

WEB = ROOT / "apps" / "web"


def payload(turns: int = 3) -> dict:
    return {
        "status": "completed", "overall": 72.5,
        "usage": {"calls": 12, "prompt_tokens": 9000, "completion_tokens": 1500, "cost_usd": 0.0049,
                  "cost_inr": 0.42, "cost_complete": True},
        "latency": {"turns": turns, "median_ms": 2100, "p95_ms": 3900, "first_word_median_ms": 800},
        "models_used": {"judge": {"active": "ollama/qwen3.5:9b"}},
        "report": {
            "overall": 72.5, "summary": "You explained your FastAPI work clearly; SQL depth was thin.",
            "strengths": ["Concrete numbers from the caching project"],
            "practice_next": [{"skill": "SQL", "why": "Joins were vague.", "how": "Explain an index on a 3-table join."},
                              {"skill": "System design", "why": "No trade-offs.", "how": "Design a URL shortener."}],
            "criteria": {"relevance": 4.2, "correctness": 3.6, "depth": 3.1, "application": 3.8},
            "speech": {"avg_wpm": 182.0, "filler_rate_pct": 4.6, "eye_contact_pct": 41.0, "posture_score": 80.0,
                       "fidget_index": 62.0},
            "failed_turns": [],
        },
        "turns": [{"seq": k, "skill": "sql", "question_type": "technical", "is_followup": k == 2,
                   "question": f"How would you index table number {k}?", "answer": "I’d add a B-tree index — on the join column.",
                   "score_status": "ok", "overall": 70.0 + k, "feedback": "Say why the index helps.",
                   "model_answer_hint": "Mention selectivity and the query plan.", "interrupted": k == 1,
                   "persona": {"name": "Priya", "title": "Engineering manager"} if k == 1 else None,
                   "grounding": "PostgreSQL", "grounding_source": "resume",
                   "criteria": [{"name": "relevance", "score": 4, "evidence": "B-tree index", "reason": "On topic."},
                                {"name": "depth", "score": 3, "evidence": "", "reason": "No trade-offs."}],
                   "signals": {"wpm": 150.4, "filler_rate_pct": 2.5, "fillers": {"um": 2}, "eye_contact_pct": 55.0,
                               "posture_score": 70.0}}
                  for k in range(1, turns + 1)],
    }


@pytest.fixture
def builtin_font(monkeypatch):
    """The built-in font and no compression, so the text can be searched in the file."""
    monkeypatch.setattr(rp, "FONT_CANDIDATES", ())


def text_of(pdf: bytes) -> str:
    # Uncompressed Helvetica text is drawn as (string) Tj; join the strings.
    return " ".join(m.decode("latin-1") for m in re.findall(rb"\((.*?)\)\s*Tj", pdf, re.S)).replace("\\", "")


def test_pdf_has_the_web_reports_sections_and_numbers(builtin_font):
    pdf = rp.build_report_pdf(payload(), role="Backend Engineer", started_at="2026-12-08T10:30:00+05:30",
                              skill_names={"sql": "SQL"}, compress=False)
    assert pdf[:5] == b"%PDF-"
    text = text_of(pdf)
    for expected in ("Interview report", "Backend Engineer", "08 Dec 2026", "73", "out of 100",
                     "Practise next", "Explain an index on a 3-table join.", "What went well",
                     "How you came across", "182 wpm", "Fast; slow down", "4.6%", "Pause silently instead",
                     "Keep your hands still", "Rubric averages", "Relevance", "Question by question",
                     "Question 1", "Follow-up", "Priya, Engineering manager", "You interrupted", "71 / 100",
                     "Based on your resume", "Your answer", "A stronger answer would", "Why, with your words",
                     "4.0 / 5", "Pace 150 words a minute", "um x2", "Model usage: 10,500 tokens in 12 calls",
                     "Rs 0.42", "Scored by ollama/qwen3.5:9b"):
        assert expected in text, expected
    assert "I'd add a B-tree index - on the join column." in text          # Latin-1 stand-ins


def test_radar_chart_is_drawn_with_three_or_more_criteria(builtin_font):
    with_radar = rp.build_report_pdf(payload(), compress=False)
    p = payload()
    p["report"]["criteria"] = {"relevance": 4.0, "depth": 3.0}
    without = rp.build_report_pdf(p, compress=False)
    # The radar adds closed polygons (grid rings + the data) to the drawing operators.
    assert with_radar.count(b" h") > without.count(b" h")


def test_long_reports_run_over_several_pages():
    short = rp.build_report_pdf(payload(1))
    long = rp.build_report_pdf(payload(14))
    pages = lambda b: len(re.findall(rb"/Type\s*/Page[^s]", b))   # noqa: E731
    assert pages(long) > pages(short) >= 1


def test_unicode_font_when_the_system_has_one():
    if not any(Path(r).exists() for r, _ in rp.FONT_CANDIDATES):
        pytest.skip("no system TrueType font")
    pdf = rp.build_report_pdf(payload())
    assert pdf[:5] == b"%PDF-" and b"FontFile2" in pdf      # the TrueType font is embedded


def test_tips_match_the_web_page_word_for_word():
    page = (WEB / "app" / "sessions" / "[id]" / "report" / "page.tsx").read_text(encoding="utf-8")
    vision = (WEB / "lib" / "vision.ts").read_text(encoding="utf-8")
    web = page + vision
    tips = {rp.pace_tip(None), rp.pace_tip(100), rp.pace_tip(180), rp.pace_tip(140), rp.filler_tip(1),
            rp.filler_tip(5), rp.eye_contact_tip(None), rp.eye_contact_tip(70), rp.eye_contact_tip(40),
            rp.eye_contact_tip(10), rp.posture_tip(None, None), "Upright and centred.",
            "Sit back and keep your shoulders level.", "Straighten up and keep your head over your shoulders.",
            " Keep your hands still while you talk."}
    for tip in tips:
        assert tip.strip() in web, tip
    assert rp.fmt(72.5) == "73" and rp.fmt(4.25, 1, "%") == "4.3%" and rp.fmt(None) == "—"   # as toFixed
    assert rp.posture_tip(80, 60) == "Upright and centred. Keep your hands still while you talk."
