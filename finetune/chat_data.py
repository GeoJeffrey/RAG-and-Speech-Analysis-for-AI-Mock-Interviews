"""Pure functions for the interviewer (chat + qgen) training data: the app's
prompts, the automatic filters, and the training targets. No model calls.

Four kinds of example, each in the exact format the app uses:
- qgen:        core/interviewer/qgen.build_messages -> {"ack", "question", "type", "grounding"}
- followup:    QUICK_CHECK_* (apps/api/app/services/interview.quick_check)
               -> {"needs_followup", "reason", "followup_question"}
- ack:         ACK_* (interview.acknowledge) -> one plain sentence
- panel:       qgen and ack written in a panel persona's style (data/personas.yaml)
"""
from __future__ import annotations

import json
import random
import re
from collections import Counter
from typing import Any, Sequence

from core.interviewer.personas import get_persona, load_personas
from core.interviewer.qgen import build_messages as qgen_messages, check_question, verify_grounding
from core.llm.prompts import ACK_SYSTEM, ACK_USER, QUICK_CHECK_SYSTEM, QUICK_CHECK_USER
from core.rag import chunk_markdown
from core.rag.retrieval import BM25
from finetune.judge_data import Profile, as_context

# The app's round styles (apps/api/app/services/interview.py STYLES; a test checks they match).
STYLES = {
    "mixed": "friendly but professional",
    "technical": "focused technical",
    "hr": "warm HR",
    "stress": "tough, sceptical senior",
    "panel": "friendly but professional panel",
}
ROUND_TYPES = ("mixed", "technical", "hr", "stress")
MAX_QUESTION_WORDS = 30
MAX_ACK_WORDS = 20


def style_for(round_type: str, persona_id: str | None = None) -> str:
    persona = get_persona(persona_id)
    return persona.style if persona else STYLES.get(round_type, STYLES["mixed"])


def personas() -> list[str]:
    return list(load_personas())


# ── context, as the app retrieves it ─────────────────────────────────────────
def top_chunks(text: str, query: str, k: int = 2) -> str:
    """The app's context block: the top-k chunks for the query, up to 600 characters."""
    chunks = chunk_markdown(text)
    if not chunks:
        return "none"
    scores = BM25([c.search_text for c in chunks]).scores(query)
    ranked = sorted(range(len(chunks)), key=lambda i: -scores[i])[:k]
    return as_context([chunks[i] for i in sorted(ranked)])


# ── prompts ───────────────────────────────────────────────────────────────────
def qgen_contexts(profile: Profile, skill_name: str, examples: Sequence[str]) -> tuple[str, str]:
    """(jd_context, resume_context) for a question about this skill, as the app retrieves them."""
    query = f"{skill_name} {examples[0] if examples else ''}"
    return top_chunks(profile.jd, query), top_chunks(profile.resume, query)


def qgen_kwargs(profile: Profile, *, skill_name: str, difficulty: int, question_type: str, round_type: str,
                asked: Sequence[str], examples: Sequence[str], previous_answer: str,
                persona_id: str | None) -> dict[str, Any]:
    """The arguments of the app's question prompt (and of generate_question)."""
    jd_ctx, resume_ctx = qgen_contexts(profile, skill_name, examples)
    persona = get_persona(persona_id)
    return dict(role_title=profile.role, level=profile.level, round_type=round_type, skill_name=skill_name,
                difficulty=difficulty, question_type=question_type, jd_context=jd_ctx, resume_context=resume_ctx,
                asked_questions=list(asked), examples=list(examples), previous_answer=previous_answer,
                style=persona.style if persona else None)


def qgen_prompt(profile: Profile, **kwargs: Any) -> list[dict[str, str]]:
    return qgen_messages(**qgen_kwargs(profile, **kwargs))


def quick_check_prompt(round_type: str, question: str, answer: str) -> list[dict[str, str]]:
    return [{"role": "system", "content": QUICK_CHECK_SYSTEM.format()},
            {"role": "user", "content": QUICK_CHECK_USER.format(style=STYLES.get(round_type, STYLES["mixed"]),
                                                                 question=question, answer=answer[:2000],
                                                                 used="none")}]


def ack_prompt(round_type: str, question: str, answer: str, persona_id: str | None = None) -> list[dict[str, str]]:
    return [{"role": "system", "content": ACK_SYSTEM.format(style=style_for(round_type, persona_id))},
            {"role": "user", "content": ACK_USER.format(question=question, answer=answer[:1500])}]


# ── filters ───────────────────────────────────────────────────────────────────
_PRAISE = re.compile(r"\b(great|excellent|good job|well done|impressive|amazing|fantastic|perfect|awesome|"
                     r"brilliant|nice work|good answer|strong answer|wonderful|outstanding|love that)\b", re.I)
_SCORE = re.compile(r"\b(\d+\s*(/|out of)\s*\d+|score[sd]?|rating|rated|marks?|grade)\b", re.I)
_TWO_PART = re.compile(r"\band also\b|\bas well as how\b|;\s*(and|also)\b", re.I)
_STOP = set("the a an and or but to of in on at for with from by is was were are be been i you we they it "
            "this that my our your their about as so do did done have has had".split())


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9+#.']+", text.lower())


def question_problems(question: str) -> list[str]:
    """Why a question is rejected: too long, two-part, or not a single question."""
    problems = []
    if len(question.split()) > MAX_QUESTION_WORDS:
        problems.append("over 30 words")
    if question.count("?") != 1 or not question.rstrip().endswith("?"):
        problems.append("not exactly one question")
    if _TWO_PART.search(question):
        problems.append("two-part")
    return problems


def qgen_problems(question: str, grounding: str, profile: Profile, asked: Sequence[str]) -> list[str]:
    problems = question_problems(question)
    if check_question(question, asked):
        problems.append("fails the app's question check")
    quote, source = verify_grounding(grounding, resume_text=profile.resume, jd_text=profile.jd)
    if not quote or source is None:
        problems.append("not grounded in the resume or JD")
    return problems


def ack_problems(text: str, answer: str) -> list[str]:
    """Why an acknowledgement is rejected: praise, a score, a question, too long, or generic."""
    problems = []
    if len(text.split()) > MAX_ACK_WORDS:
        problems.append("over 20 words")
    if "?" in text:
        problems.append("asks a question")
    if _PRAISE.search(text):
        problems.append("praises")
    if _SCORE.search(text):
        problems.append("mentions a score")
    content = {w for w in _words(answer) if w not in _STOP and len(w) > 3}
    if not content & set(_words(text)):
        problems.append("no concrete detail from the answer")
    return problems


def followup_problems(out: dict[str, Any]) -> list[str]:
    if out.get("needs_followup"):
        q = (out.get("followup_question") or "").strip()
        if not q:
            return ["follow-up without a question"]
        return question_problems(q)
    return []


# ── examples ──────────────────────────────────────────────────────────────────
def example(kind: str, messages: list[dict[str, str]], target: dict[str, Any] | str,
            meta: dict[str, Any]) -> dict[str, Any]:
    content = target if isinstance(target, str) else json.dumps(target, ensure_ascii=False)
    return {"messages": messages + [{"role": "assistant", "content": content}], "meta": {"kind": kind, **meta}}


def split_by_profile(examples: Sequence[dict[str, Any]], val_fraction: float = 0.1,
                     seed: int = 17) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Every example from one profile on the same side (examples without a profile go to train)."""
    ids = sorted({e["meta"]["profile"] for e in examples if e["meta"].get("profile")})
    random.Random(seed).shuffle(ids)
    val_ids = set(ids[:max(1, round(len(ids) * val_fraction))]) if len(ids) > 1 else set()
    train = [e for e in examples if e["meta"].get("profile") not in val_ids]
    val = [e for e in examples if e["meta"].get("profile") in val_ids]
    return train, val


def rejection_report(rejected: Counter, kept: Counter) -> dict[str, Any]:
    out = {}
    for kind in sorted(set(kept) | {k for k, _ in rejected}):
        rej = {reason: n for (k, reason), n in rejected.items() if k == kind}
        total_rej = sum(rej.values())
        tried = kept[kind] + total_rej
        out[kind] = {"kept": kept[kind], "rejected": total_rej,
                     "rejection_rate": round(total_rej / tried, 3) if tried else 0.0, "reasons": rej}
    return out


# ── teacher-only guidance ─────────────────────────────────────────────────────
# The app's question prompt sets no word limit, and the teacher tends to write long
# questions. The teacher is asked with one extra line; the training example keeps the
# app's prompt unchanged, so the small model learns to write short questions from it.
TEACHER_QGEN_NOTE = ("\nKeep the question under 25 words: one short sentence a person can say in one breath, "
                     "about one specific resume line or job requirement.")


def teacher_qgen_messages(messages: list[dict[str, str]]) -> list[dict[str, str]]:
    return [{**messages[0], "content": messages[0]["content"] + TEACHER_QGEN_NOTE}, *messages[1:]]
