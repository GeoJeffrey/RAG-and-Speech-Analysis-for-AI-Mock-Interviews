"""Interview questions written by the model for the role, job description and
resume. The policy still decides WHICH skill, difficulty and question type
come next; this module only writes the text.

The hand-written bank stays in use as style examples, as the fallback when a
generated question fails validation twice, and as the RQ1 baseline.

Validation is deliberately simple and testable: one question ending in "?",
8-60 words, not a near-duplicate of an earlier question (token Jaccard >= 0.6),
and a "grounding" quote that really appears in the resume or JD lines (else
it is cleared, not trusted).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence

from pydantic import BaseModel

from core.llm.client import LLMClient
from core.llm.prompts import QGEN_SYSTEM, QGEN_USER, QGEN_VERSION
from core.scoring.judge import _norm, evidence_in_answer

from .policy import Question

QUESTION_TYPES = ("technical", "behavioural", "situational")
MIN_WORDS, MAX_WORDS = 8, 60
DUPLICATE_JACCARD = 0.6
ROUND_STYLES = {
    "mixed": "a standard first-round interview, friendly but professional",
    "technical": "a focused technical round",
    "hr": "a warm HR round about behaviour and situations",
    "stress": "a stress interview: sceptical, probing, pushes for specifics",
    "panel": "a panel interview with two interviewers",
}
DIFFICULTY = {1: "1 (fundamentals)", 2: "2 (applied)", 3: "3 (design and trade-offs)"}


class _QGenOut(BaseModel):
    question: str
    type: str = ""
    grounding: str = ""
    ack: str = ""


@dataclass
class GeneratedQuestion:
    question: str
    type: str                       # technical | behavioural | situational
    grounding: str                  # verified quote from the resume or JD, or ""
    grounding_source: str | None    # "resume" | "jd" | None
    ack: str                        # acknowledgement of the previous answer, or ""
    model: str | None
    prompt_version: str
    attempts: int


# ── validation (pure) ───────────────────────────────────────────────────────
def tokens(text: str) -> set[str]:
    return set(_norm(text).split())


def jaccard(a: str, b: str) -> float:
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def near_duplicate(question: str, asked: Sequence[str], threshold: float = DUPLICATE_JACCARD) -> str | None:
    """The earlier question this one repeats, or None."""
    return next((q for q in asked if jaccard(question, q) >= threshold), None)


_SENTENCE_END = re.compile(r"(?<=[.?!])[\"”’)]*\s+")
# Chat filler a small model puts in front of the question ("I understand. Let me see if ...").
_PREAMBLE = re.compile(
    r"^(i understand|i see|i get it|let me|let's see|sure|okay|ok|alright|all right|great|good question|"
    r"that's a (great|good)|thanks|thank you|got it|of course|certainly|absolutely|here is|here's|"
    r"as an interviewer|to start|first of all|now,? let)\b", re.I)
# A lead-in may tie the question to the resume ("In your project you used X."); it must not argue a point.
_OPINION = re.compile(
    r"\b(i|we)\s+(believe|think|feel|would say|guess|suggest|recommend)\b|\b(crucial|essential|vital|obviously|"
    r"clearly|best practice|more effective|is important|are important|it is important)\b|\bI\b")
_IMPERATIVE = re.compile(
    r"^(describe|tell me|tell us|explain|walk me through|walk us through|give me|share|talk me through|talk about|"
    r"discuss|outline|compare|list)\b", re.I)
MAX_LEAD_WORDS = 30


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_END.split(" ".join((text or "").split())) if s.strip()]


def clean_question(text: str) -> str:
    """Strip chat preambles and repeated sentences from model output. Never invents text: the
    result is a subset of the original sentences, in order."""
    sentences = split_sentences(text)
    while len(sentences) > 1 and _PREAMBLE.match(sentences[0]) and not sentences[0].endswith("?"):
        sentences.pop(0)
    kept: list[str] = []
    for s in sentences:
        if not any(_norm(s) == _norm(k) or jaccard(s, k) >= 0.85 for k in kept):
            kept.append(s)
    return " ".join(kept)


def check_question(question: str, asked: Sequence[str]) -> str | None:
    """Why the question is rejected, or None when it is fine. The text is spoken as it stands, so it
    must be only the question: no preamble, no repeated sentence, no statement or opinion before it."""
    q = question.strip()
    sentences = split_sentences(q)
    if not sentences:
        return "it is empty"
    last = sentences[-1]
    if _PREAMBLE.match(sentences[0]):
        return "it starts with a chatty preface; write only the question"
    for i, s in enumerate(sentences):
        if any(jaccard(s, other) >= 0.85 for other in sentences[:i]):
            return "it repeats a sentence; say it once"
    if not last.endswith("?"):
        return 'it must be a single question ending with "?"'
    if q.count("?") > 1:
        return "it asks more than one question; ask exactly one"
    lead = sentences[:-1]
    if lead:
        text = " ".join(lead)
        if (len(lead) > 1 or len(text.split()) > MAX_LEAD_WORDS or _OPINION.search(text)
                or not (re.search(r"\byou(r)?\b", text, re.I) or _IMPERATIVE.match(text))):
            return "it states facts or opinions before the question; write only the question"
    words = len(q.split())
    if words < MIN_WORDS:
        return f"it is too short ({words} words; write {MIN_WORDS}-{MAX_WORDS})"
    if words > MAX_WORDS:
        return f"it is too long ({words} words; write {MIN_WORDS}-{MAX_WORDS})"
    dup = near_duplicate(q, asked)
    if dup is not None:
        return f'it repeats an earlier question: "{dup}"'
    return None


def verify_grounding(grounding: str, *, resume_text: str, jd_text: str) -> tuple[str, str | None]:
    """Keep the grounding quote only if it appears in the resume or JD lines."""
    g = (grounding or "").strip().strip('"“”')
    if not g:
        return "", None
    if evidence_in_answer(g, resume_text):
        return g, "resume"
    if evidence_in_answer(g, jd_text):
        return g, "jd"
    return "", None


def clean_ack(ack: str) -> str:
    """One short sentence, no question (the question comes right after)."""
    a = " ".join((ack or "").split())
    if not a or "?" in a or len(a.split()) > 25:
        return ""
    return a


def _family(qtype: str) -> str:
    return "technical" if qtype == "technical" else "behavioural"


def pick_type(model_type: str, requested: str) -> str:
    """Use the model's type when valid and in the same family the policy asked
    for (behavioural and situational share the behavioural rubric)."""
    t = (model_type or "").strip().lower()
    if t in QUESTION_TYPES and _family(t) == _family(requested):
        return t
    return requested


def bank_examples(questions: Sequence[Question], skill: str, difficulty: int, n: int = 2) -> list[str]:
    """Up to n bank questions for the skill, closest difficulty first."""
    same = sorted((q for q in questions if q.skill == skill), key=lambda q: (abs(q.difficulty - difficulty), q.id))
    return [q.text for q in same[:n]]


# ── prompt ──────────────────────────────────────────────────────────────────
def _block(lines: Sequence[str] | str, empty: str = "none") -> str:
    if isinstance(lines, str):
        return lines.strip() or empty
    return "\n".join(f"- {line}" for line in lines if line.strip()) or empty


def build_messages(*, role_title: str, level: str, round_type: str, skill_name: str, difficulty: int,
                   question_type: str, jd_context: str, resume_context: str, asked_questions: Sequence[str],
                   examples: Sequence[str], previous_answer: str = "",
                   style: str | None = None) -> list[dict[str, str]]:
    """`style` (e.g. a panel persona) replaces the round's default interview style."""
    return [
        {"role": "system", "content": QGEN_SYSTEM.format()},
        {"role": "user", "content": QGEN_USER.format(
            role=role_title or "software engineer", level=level or "fresher",
            style=style or ROUND_STYLES.get(round_type, ROUND_STYLES["mixed"]),
            skill=skill_name, difficulty=DIFFICULTY.get(difficulty, DIFFICULTY[2]), question_type=question_type,
            jd_context=_block(jd_context), resume_context=_block(resume_context),
            asked=_block(asked_questions), examples=_block(examples),
            previous_answer=previous_answer[:800] or "(this is the first question)",
        )},
    ]


# ── generation ──────────────────────────────────────────────────────────────
async def generate_question(
    client: LLMClient,
    *,
    role_title: str,
    level: str,
    round_type: str,
    skill_name: str,
    difficulty: int,
    question_type: str,
    jd_context: str,
    resume_context: str,
    asked_questions: Sequence[str],
    examples: Sequence[str],
    previous_answer: str = "",
    role: str | None = None,
    style: str | None = None,
) -> GeneratedQuestion | None:
    """Write one question. On a failed check the model gets one retry with
    the reason; if that fails too, return None so the caller falls back to a
    bank question. Model errors (LLMError) propagate to the caller."""
    role = role or ("qgen" if "qgen" in client.config.roles else "chat")
    messages = build_messages(
        role_title=role_title, level=level, round_type=round_type, skill_name=skill_name, difficulty=difficulty,
        question_type=question_type, jd_context=jd_context, resume_context=resume_context,
        asked_questions=asked_questions, examples=examples, previous_answer=previous_answer, style=style,
    )
    for attempt in (1, 2):
        out, call = await client.chat_json(role, messages, _QGenOut)
        question = clean_question(out.question)
        problem = check_question(question, asked_questions)
        if problem is None:
            grounding, source = verify_grounding(out.grounding, resume_text=resume_context, jd_text=jd_context)
            return GeneratedQuestion(
                question=question, type=pick_type(out.type, question_type), grounding=grounding,
                # Small models invent an acknowledgement even for the first question.
                grounding_source=source, ack=clean_ack(out.ack) if previous_answer.strip() else "", model=call.model,
                prompt_version=QGEN_VERSION, attempts=attempt,
            )
        messages = messages + [
            {"role": "assistant", "content": call.text},
            {"role": "user", "content": f"That question was rejected because {problem}. "
                                        "Write a different question that follows every rule. Reply with JSON only."},
        ]
    return None


__all__ = ["GeneratedQuestion", "bank_examples", "build_messages", "check_question", "clean_ack", "clean_question",
           "generate_question", "jaccard", "near_duplicate", "pick_type", "split_sentences", "verify_grounding"]
