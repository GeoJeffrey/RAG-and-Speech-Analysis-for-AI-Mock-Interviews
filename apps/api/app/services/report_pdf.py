"""The session report as a PDF: the same content and charts as the web report page
(apps/web/app/sessions/[id]/report/page.tsx), rendered on the server with fpdf2.

`build_report_pdf(payload, ...)` takes the dict GET /sessions/{id}/report returns,
so the two can never disagree. The tips below are the web page's, word for word
(report/page.tsx and lib/vision.ts); a test keeps them in step.

Fonts: a Unicode TrueType font from the system when there is one (DejaVu Sans on
Linux, Arial on Windows, Liberation Sans), so names, quotes and the rupee sign
print as typed; otherwise the built-in Helvetica with the text reduced to Latin-1.
"""
from __future__ import annotations

import math
import unicodedata
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Iterable

from fpdf import FPDF
from fpdf.fonts import FontFace

TEAL = (15, 139, 141)
INK = (24, 33, 43)
MUTED = (91, 102, 115)
RULE = (220, 224, 228)

FONT_CANDIDATES = (
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
     "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
    ("/Library/Fonts/Arial.ttf", "/Library/Fonts/Arial Bold.ttf"),
)


# ── the web page's wording ────────────────────────────────────────────────────
def pace_tip(wpm: float | None) -> str:
    if wpm is None:
        return "Answer by speaking to measure your pace."
    if wpm < 110:
        return "A little slow; it can sound unsure. Aim for 120–160 words a minute."
    if wpm > 170:
        return "Fast; slow down for the numbers and names that matter."
    return "A comfortable pace."


def filler_tip(pct: float | None) -> str:
    if pct is None:
        return ""
    return "Few filler words." if pct < 3 else "Pause silently instead of saying “um” or “like”."


def eye_contact_tip(pct: float | None) -> str:
    if pct is None:
        return "Turn the camera on in the interview room to get eye-contact feedback."
    if pct >= 60:
        return "Good: you mostly looked at the camera, which reads as eye contact."
    if pct >= 35:
        return "Look into the camera, not at your own picture, when you make your main point."
    return "You mostly looked away; put your notes right next to the camera."


def posture_tip(posture: float | None, fidget: float | None) -> str:
    if posture is None:
        return "Turn the camera on (head and shoulders in view) to get posture feedback."
    still = " Keep your hands still while you talk." if fidget is not None and fidget > 50 else ""
    if posture >= 75:
        return "Upright and centred." + still
    if posture >= 50:
        return "Sit back and keep your shoulders level." + still
    return "Straighten up and keep your head over your shoulders." + still


def criterion_label(name: str) -> str:
    text = name.replace("_", " ")
    return text[:1].upper() + text[1:]


def fixed(v: float, digits: int = 0) -> str:
    """JavaScript's toFixed: halves round up (72.5 -> "73"), unlike Python's round-half-even."""
    q = Decimal(1).scaleb(-digits)
    return str(Decimal(str(v)).quantize(q, rounding=ROUND_HALF_UP))


def fmt(v: float | None, digits: int = 0, unit: str = "") -> str:
    return "—" if v is None else f"{fixed(v, digits)}{unit}"


def seconds(ms: float | None) -> str:
    return "—" if ms is None else f"{ms / 1000:.1f} s"


def format_cost(u: dict[str, Any]) -> str:
    unknown = "" if u.get("cost_complete", True) else " + unpriced calls"
    if not u.get("cost_usd"):
        return ("₹0 ($0): local models" if u.get("cost_complete", True) else "unknown") + unknown
    return f"₹{u['cost_inr']:.2f} (${u['cost_usd']:.4f}){unknown}"


# ── the document ──────────────────────────────────────────────────────────────
class ReportPDF(FPDF):
    def __init__(self) -> None:
        super().__init__(format="A4")
        self.set_margins(18, 16, 18)
        self.set_auto_page_break(True, margin=16)
        self.unicode = False
        for regular, bold in FONT_CANDIDATES:
            if Path(regular).exists() and Path(bold).exists():
                self.add_font("Body", "", regular)
                self.add_font("Body", "B", bold)
                self.unicode = True
                break
        self.family = "Body" if self.unicode else "Helvetica"

    def text_for(self, text: Any) -> str:
        """Latin-1 only for the built-in font: typographic marks become plain ones, the rest is dropped."""
        s = "" if text is None else str(text)
        if self.unicode:
            return s
        s = (s.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'").replace("–", "-")
             .replace("—", "-").replace("·", "-").replace("×", "x").replace("₹", "Rs "))
        return unicodedata.normalize("NFKD", s).encode("latin-1", "ignore").decode("latin-1")

    def footer(self) -> None:
        self.set_y(-12)
        self.set_font(self.family, "", 8)
        self.set_text_color(*MUTED)
        self.cell(0, 6, f"Page {self.page_no()}", align="R")

    # building blocks
    def h1(self, text: str) -> None:
        self.set_font(self.family, "B", 20)
        self.set_text_color(*INK)
        self.multi_cell(0, 9, self.text_for(text), new_x="LMARGIN", new_y="NEXT")

    def h2(self, text: str) -> None:
        if self.get_y() > self.h - self.b_margin - 60:   # never leave a heading alone at the foot of a page
            self.add_page()
        self.ln(4)
        self.set_font(self.family, "B", 14)
        self.set_text_color(*INK)
        self.multi_cell(0, 7, self.text_for(text), new_x="LMARGIN", new_y="NEXT")
        self.set_draw_color(*RULE)
        self.line(self.l_margin, self.get_y() + 1, self.w - self.r_margin, self.get_y() + 1)
        self.ln(3)

    def h3(self, text: str) -> None:
        self.ln(1)
        self.set_font(self.family, "B", 11)
        self.set_text_color(*INK)
        self.multi_cell(0, 6, self.text_for(text), new_x="LMARGIN", new_y="NEXT")

    def para(self, text: str, size: float = 10, colour=INK, bold: bool = False, italic_quote: bool = False) -> None:
        self.set_font(self.family, "B" if bold else "", size)
        self.set_text_color(*colour)
        self.multi_cell(0, size * 0.5, self.text_for(text), new_x="LMARGIN", new_y="NEXT")
        self.ln(1)

    def table(self, header: list[str], rows: Iterable[list[str]], widths: tuple[int, ...]):  # type: ignore[override]
        self.set_font(self.family, "", 9)
        self.set_text_color(*INK)
        head = FontFace(emphasis="BOLD", fill_color=(240, 244, 246))
        self.set_fill_color(255, 255, 255)
        with super().table(col_widths=widths, width=sum(widths), align="LEFT", headings_style=head, line_height=5,
                           text_align="LEFT", borders_layout="HORIZONTAL_LINES", cell_fill_mode="NONE") as t:
            r = t.row()
            for h in header:
                r.cell(self.text_for(h))
            for row in rows:
                r = t.row()
                for c in row:
                    r.cell(self.text_for(c))
        self.ln(2)

    def radar(self, items: list[tuple[str, float]], cx: float, cy: float, radius: float) -> None:
        """The web page's radar chart: grid rings at 1-5, one axis per criterion, the averages filled."""
        n = len(items)

        def point(i: int, value: float) -> tuple[float, float]:
            angle = -math.pi / 2 + 2 * math.pi * i / n
            r = radius * (value - 1) / 4 if value > 1 else 0.0
            return cx + r * math.cos(angle), cy + r * math.sin(angle)

        self.set_draw_color(205, 209, 213)
        self.set_line_width(0.2)
        for level in (2, 3, 4, 5):
            self.polygon([point(i, level) for i in range(n)], style="D")
        for i in range(n):
            self.line(cx, cy, *point(i, 5))
        self.set_draw_color(*TEAL)
        self.set_fill_color(*TEAL)
        self.set_line_width(0.5)
        with self.local_context(fill_opacity=0.18):
            self.polygon([point(i, max(1.0, min(5.0, v))) for i, (_, v) in enumerate(items)], style="DF")
        self.set_font(self.family, "", 7.5)
        self.set_text_color(*MUTED)
        for i, (label, _) in enumerate(items):
            x, y = point(i, 5.9)
            w = self.get_string_width(self.text_for(label))
            self.text(x - w / 2, y + 1.2, self.text_for(label))
        self.set_line_width(0.2)
        self.set_fill_color(255, 255, 255)
        self.set_draw_color(*RULE)


def _coding_section(pdf: "ReportPDF", c: dict[str, Any] | None) -> None:
    if not c:
        return
    pdf.h2("Coding question")
    prob = c.get("problem") or {}
    pdf.para(f"{prob.get('title', '')} ({prob.get('difficulty', '')}, {c.get('language', '')})", 10.5, bold=True)
    used, limit = c.get("time_used_s"), c.get("time_limit_s")
    facts = [f"Tests passed: {c.get('tests_passed', '-')} of {c.get('tests_total', '-')}",
             f"Time: {used if used is not None else '-'} s of {limit if limit is not None else '-'} s",
             f"Hints used: {c.get('hints_used', 0)}"]
    score = (c.get("scores") or {}).get("overall")
    facts.append("Coding score: not scored" if score is None else f"Coding score: {round(score)} of 100 (separate from the answer scores)")
    pdf.para(" | ".join(facts), 9.5, MUTED)
    rv = c.get("review") or {}
    for label, key in (("What works", "works"), ("Your approach", "approach"), ("One thing to improve", "improve"),
                       ("A stronger approach", "stronger_approach")):
        if rv.get(key):
            pdf.para(f"{label}: {rv[key]}", 10)
    if rv.get("time_complexity") or rv.get("space_complexity"):
        pdf.para(f"Complexity: time {rv.get('time_complexity', '')}; space {rv.get('space_complexity', '')}", 10)
    if c.get("follow_up"):
        pdf.para(f"Follow-up: {c['follow_up']}", 10)
    if c.get("code"):
        pdf.para("Final code", 9.5, MUTED)
        pdf.para(c["code"][:3000], 8)


def build_report_pdf(payload: dict[str, Any], *, role: str | None = None, started_at: str | None = None,
                     skill_names: dict[str, str] | None = None, compress: bool = True) -> bytes:
    """The PDF for a completed report (payload = GET /sessions/{id}/report)."""
    r = payload["report"]
    names = skill_names or {}
    skill = lambda sid: names.get(sid or "", (sid or "").replace("_", " ").capitalize())   # noqa: E731
    pdf = ReportPDF()
    pdf.compress = compress
    pdf.set_title("Interview report")
    pdf.add_page()

    pdf.h1("Interview report")
    sub = " · ".join(x for x in (role, _date(started_at)) if x)
    if sub:
        pdf.para(sub, 9.5, MUTED)
    pdf.set_font(pdf.family, "B", 30)
    pdf.set_text_color(*TEAL)
    pdf.cell(pdf.get_string_width(fmt(r.get("overall"))) + 3, 14, fmt(r.get("overall")))
    pdf.set_font(pdf.family, "", 11)
    pdf.set_text_color(*MUTED)
    pdf.cell(0, 16, "out of 100", new_x="LMARGIN", new_y="NEXT")
    if r.get("summary"):
        pdf.para(r["summary"], 11)

    pdf.h2("Practise next")
    for k, p in enumerate(r.get("practice_next") or [], 1):
        pdf.para(f"{k}. {p.get('skill', '')}", 10.5, bold=True)
        if p.get("why"):
            pdf.para(p["why"], 10)
        if p.get("how"):
            pdf.para(p["how"], 10, MUTED)
    if r.get("strengths"):
        pdf.h3("What went well")
        for s in r["strengths"]:
            pdf.para(f"• {s}" if pdf.unicode else f"- {s}", 10)

    sp = r.get("speech") or {}
    pdf.h2("How you came across")
    pdf.table(["Measure", "You", "Tip"], [
        ["Pace", "—" if sp.get("avg_wpm") is None else f"{fixed(sp['avg_wpm'])} wpm", pace_tip(sp.get("avg_wpm"))],
        ["Filler words", fmt(sp.get("filler_rate_pct"), 1, "%"), filler_tip(sp.get("filler_rate_pct"))],
        ["Eye contact", fmt(sp.get("eye_contact_pct"), 0, "%"), eye_contact_tip(sp.get("eye_contact_pct"))],
        ["Posture", fmt(sp.get("posture_score")), posture_tip(sp.get("posture_score"), sp.get("fidget_index"))],
    ], (28, 24, 122))

    radar = [(criterion_label(k), float(v)) for k, v in (r.get("criteria") or {}).items()]
    if radar:
        pdf.h2("Rubric averages")
        top = pdf.get_y()
        pdf.table(["Criterion", "Average (1–5)"], [[name, fixed(v, 1)] for name, v in radar], (50, 30))
        table_end = pdf.get_y()
        if len(radar) >= 3:
            if top + 70 > pdf.h - pdf.b_margin:
                pdf.add_page()
                top = pdf.get_y()
                table_end = top
            pdf.radar(radar, cx=pdf.l_margin + 132, cy=top + 34, radius=24)
            pdf.set_y(max(table_end, top + 68))

    _coding_section(pdf, payload.get("coding"))

    pdf.h2("Question by question")
    main = 0
    for t in payload.get("turns") or []:
        if not t.get("is_followup"):
            main += 1
        _question(pdf, t, main, skill)

    pdf.ln(4)
    usage, latency = payload.get("usage") or {}, payload.get("latency") or {}
    tokens = (usage.get("prompt_tokens") or 0) + (usage.get("completion_tokens") or 0)
    line = f"Model usage: {tokens:,} tokens in {usage.get('calls', 0)} calls · cost {format_cost(usage)}"
    if latency.get("turns"):
        line += f" · reply time median {seconds(latency.get('median_ms'))}, p95 {seconds(latency.get('p95_ms'))}"
        if latency.get("first_word_median_ms") is not None:
            line += f" (first word after {seconds(latency['first_word_median_ms'])})"
    pdf.para(line, 8, MUTED)
    judge = ((payload.get("models_used") or {}).get("judge") or {}).get("active") or "the judge model"
    note = f"Scored by {judge} against a rubric; quotes are checked against your words."
    if r.get("failed_turns"):
        note += f" {len(r['failed_turns'])} answer(s) could not be scored and are left out of the averages."
    pdf.para(note, 8, MUTED)
    return bytes(pdf.output())


def _question(pdf: ReportPDF, t: dict[str, Any], n: int, skill) -> None:
    if pdf.get_y() > pdf.h - 60:
        pdf.add_page()
    pdf.ln(2)
    meta = ["Follow-up" if t.get("is_followup") else f"Question {n}"]
    if t.get("persona"):
        meta.append(f"{t['persona'].get('name', '')}, {t['persona'].get('title', '')}")
    meta.append(skill(t.get("skill")))
    if t.get("interrupted"):
        meta.append("You interrupted")
    points = "Not scored" if t.get("score_status") == "failed" else f"{fmt(t.get('overall'))} / 100"
    pdf.set_font(pdf.family, "B", 9)
    pdf.set_text_color(*MUTED)
    pdf.cell(0, 5, pdf.text_for(" · ".join(meta)))
    pdf.set_x(pdf.l_margin)
    pdf.set_text_color(*TEAL)
    pdf.cell(0, 5, pdf.text_for(points), align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.para(t.get("question") or "", 11, bold=True)
    if t.get("grounding"):
        where = "the job description" if t.get("grounding_source") == "jd" else "your resume"
        pdf.para(f"Based on {where}: “{t['grounding']}”", 9, MUTED)
    pdf.h3("Your answer")
    pdf.para(t.get("answer") or "No answer was given.", 10)
    if t.get("feedback"):
        pdf.para(t["feedback"], 10, TEAL)
    crit = t.get("criteria") or []
    if crit:
        rows = []
        for c in crit:
            why = c.get("reason") or ""
            if c.get("evidence"):
                why += f"\n“{c['evidence']}”"
            out_of = 10 if c.get("name") == "overall" else 5
            rows.append([criterion_label(c.get("name", "")), f"{float(c.get('score', 0)):.1f} / {out_of}", why])
        pdf.table(["Criterion", "Score", "Why, with your words"], rows, (32, 22, 120))
    if t.get("model_answer_hint"):
        pdf.h3("A stronger answer would")
        pdf.para(t["model_answer_hint"], 10)
    s = t.get("signals")
    if s:
        fillers = s.get("fillers") or {}
        parts = []
        if s.get("wpm") is not None:
            parts.append(f"Pace {fixed(s['wpm'])} words a minute")
        detail = f" ({', '.join(f'{k} ×{v}' for k, v in fillers.items())})" if fillers else ""
        parts.append(f"fillers {float(s.get('filler_rate_pct') or 0):.1f}%{detail}")
        if s.get("eye_contact_pct") is not None:
            parts.append(f"eye contact {fixed(s['eye_contact_pct'])}%")
        if s.get("posture_score") is not None:
            parts.append(f"posture {fixed(s['posture_score'])}")
        pdf.para(" · ".join(parts), 8.5, MUTED)
    pdf.set_draw_color(*RULE)
    pdf.line(pdf.l_margin, pdf.get_y() + 1, pdf.w - pdf.r_margin, pdf.get_y() + 1)
    pdf.ln(2)


def _date(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        return datetime.fromisoformat(iso).strftime("%d %b %Y")
    except ValueError:
        return ""
