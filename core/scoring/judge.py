"""Rubric-based answer scoring with an LLM judge.

Design choices that matter for the thesis:
- Several independent samples per answer; the median per criterion is kept and
  the spread becomes a confidence value (scoring stability, RQ2).
- Every score must cite evidence copied from the answer. Quotes that do not
  appear in the answer are dropped and flagged (guards against invented praise).
- A failed scoring call produces status="failed" and NO score. It is never
  stored as 0, so failures cannot drag averages down.
"""
from __future__ import annotations

import asyncio
import re
import statistics
from dataclasses import asdict, dataclass, field
from typing import Any

from pydantic import BaseModel, Field, field_validator

from core.llm.client import LLMClient, LLMError
from core.llm.prompts import (
    JUDGE_PLAIN_SYSTEM, JUDGE_PLAIN_USER, JUDGE_PLAIN_VERSION, JUDGE_SYSTEM, JUDGE_USER, JUDGE_VERSION,
)

from .rubrics import Rubric


class _CriterionOut(BaseModel):
    name: str
    score: int = Field(ge=1, le=5)
    evidence: str = ""
    reason: str = ""

    @field_validator("score", mode="before")
    @classmethod
    def _round(cls, v: Any) -> Any:
        try:
            return int(round(float(v)))
        except (TypeError, ValueError):
            return v


class JudgeOutput(BaseModel):
    criteria: list[_CriterionOut]
    model_answer_hint: str = ""
    feedback: str = ""


@dataclass
class CriterionScore:
    name: str
    score: float                    # median across samples, 1-5
    std: float                      # spread across samples
    evidence: str                   # verified quote from the answer ("" if none)
    reason: str
    evidence_verified: bool
    samples: int


@dataclass
class TurnScore:
    status: str                     # ok | failed | no_answer
    criteria: dict[str, CriterionScore] = field(default_factory=dict)
    overall: float | None = None    # 0-100, weighted
    confidence: float | None = None # 0-1, from agreement between samples
    feedback: str = ""
    model_answer_hint: str = ""
    model: str | None = None
    prompt_version: str = JUDGE_VERSION
    rubric_version: str | None = None
    latency_ms: int = 0
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["criteria"] = {k: asdict(v) for k, v in self.criteria.items()}
        return d


_NON_WORD = re.compile(r"[^a-z0-9 ]+")


def _norm(text: str) -> str:
    return " ".join(_NON_WORD.sub(" ", (text or "").lower()).split())


def evidence_in_answer(evidence: str, answer: str) -> bool:
    ev = _norm(evidence)
    return bool(ev) and ev in _norm(answer)


MIN_WORDS_FOR_PLAUSIBILITY = 12


def implausible(criteria: dict[str, CriterionScore], answer: str) -> bool:
    """A judge that gives the lowest mark on every criterion to a substantive answer has failed
    (small models do this), it has not assessed it. Such output is retried, then stored as "not
    scored", never as 0."""
    if len(answer.split()) < MIN_WORDS_FOR_PLAUSIBILITY or not criteria:
        return False
    return all(c.score <= 1.0 for c in criteria.values())


def overall_from_criteria(rubric: Rubric, scores: dict[str, float]) -> float | None:
    """Weighted mean of 1-5 criterion scores mapped onto 0-100."""
    pairs = [(c.weight, scores[c.name]) for c in rubric.criteria if c.name in scores]
    if not pairs:
        return None
    total_w = sum(w for w, _ in pairs)
    mean = sum(w * s for w, s in pairs) / total_w
    return round((mean - 1.0) / 4.0 * 100.0, 1)


def aggregate(rubric: Rubric, answer: str, outputs: list[JudgeOutput]) -> dict[str, CriterionScore]:
    wanted = {c.name for c in rubric.criteria}
    by_name: dict[str, list[_CriterionOut]] = {n: [] for n in wanted}
    for out in outputs:
        for c in out.criteria:
            key = c.name.strip().lower()
            if key in by_name:
                by_name[key].append(c)

    result: dict[str, CriterionScore] = {}
    for name, items in by_name.items():
        if not items:
            continue
        values = [float(i.score) for i in items]
        median = statistics.median(values)
        # Pick the evidence from the sample closest to the median that verifies.
        ranked = sorted(items, key=lambda i: abs(i.score - median))
        verified = next((i for i in ranked if evidence_in_answer(i.evidence, answer)), None)
        chosen = verified or ranked[0]
        result[name] = CriterionScore(
            name=name,
            score=float(median),
            std=round(statistics.pstdev(values), 3) if len(values) > 1 else 0.0,
            evidence=chosen.evidence.strip() if verified else "",
            reason=chosen.reason.strip(),
            evidence_verified=verified is not None,
            samples=len(values),
        )
    return result


def build_messages(
    rubric: Rubric, question: str, answer: str, *, role_title: str = "", jd_context: str = ""
) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": JUDGE_SYSTEM.format()},
        {
            "role": "user",
            "content": JUDGE_USER.format(
                rubric_id=rubric.id,
                rubric_text=rubric.as_prompt_text(),
                role=role_title or "not specified",
                jd_context=jd_context or "not provided",
                question=question,
                answer=answer,
            ),
        },
    ]


async def score_answer(
    client: LLMClient,
    rubric: Rubric,
    question: str,
    answer: str,
    *,
    role_title: str = "",
    jd_context: str = "",
    samples: int | None = None,
) -> TurnScore:
    if not answer or len(answer.split()) < 3:
        lowest = {c.name: CriterionScore(c.name, 1.0, 0.0, "", "No substantive answer given.", False, 0) for c in rubric.criteria}
        return TurnScore(
            status="no_answer", criteria=lowest, overall=0.0, confidence=1.0,
            feedback="No answer was given to this question.", rubric_version=rubric.version,
        )

    n = max(1, samples or client.config.role("judge").samples)
    messages = build_messages(rubric, question, answer, role_title=role_title, jd_context=jd_context)
    outputs: list[JudgeOutput] = []
    calls: list[Any] = []
    errors: list[str] = []
    criteria: dict[str, CriterionScore] = {}
    for attempt in (1, 2):
        # A second attempt runs warmer, so a model stuck on one answer pattern can leave it.
        results = await asyncio.gather(
            *(client.chat_json("judge", messages, JudgeOutput, **({"temperature": 0.6} if attempt == 2 else {}))
              for _ in range(n)), return_exceptions=True)
        outputs = [r[0] for r in results if not isinstance(r, BaseException)]
        calls = [r[1] for r in results if not isinstance(r, BaseException)]
        errors += [str(r) for r in results if isinstance(r, BaseException)]
        if not outputs:
            continue
        criteria = aggregate(rubric, answer, outputs)
        if criteria and not implausible(criteria, answer):
            break
        if criteria:
            errors.append("implausible judge output: every criterion at the minimum for a substantive answer")
            criteria = {}

    if not outputs:
        return TurnScore(status="failed", rubric_version=rubric.version, error="; ".join(errors)[:1000])
    if not criteria:
        return TurnScore(status="failed", rubric_version=rubric.version,
                         error=("; ".join(errors) or "judge returned no known criteria")[:1000])

    stds = [c.std for c in criteria.values()]
    confidence = round(max(0.0, 1.0 - (sum(stds) / len(stds)) / 2.0), 3) if len(outputs) > 1 else None
    best = outputs[0]
    return TurnScore(
        status="ok",
        criteria=criteria,
        overall=overall_from_criteria(rubric, {k: v.score for k, v in criteria.items()}),
        confidence=confidence,
        feedback=best.feedback.strip(),
        model_answer_hint=best.model_answer_hint.strip(),
        model=calls[0].model if calls else None,
        rubric_version=rubric.version,
        latency_ms=max(c.latency_ms for c in calls) if calls else 0,
        error="; ".join(errors)[:1000] or None,
    )


# ── plain baseline (experiments) ────────────────────────────────────────────
class PlainJudgeOutput(BaseModel):
    score: int = Field(ge=1, le=10)
    feedback: str = ""

    @field_validator("score", mode="before")
    @classmethod
    def _round(cls, v: Any) -> Any:
        try:
            return int(round(float(v)))
        except (TypeError, ValueError):
            return v


PLAIN_CRITERION = "overall"
PLAIN_RUBRIC_VERSION = "none"


def overall_from_plain(score: float) -> float:
    """A 1-10 holistic score mapped onto 0-100."""
    return round((score - 1.0) / 9.0 * 100.0, 1)


async def score_answer_plain(
    client: LLMClient,
    question: str,
    answer: str,
    *,
    role_title: str = "",
    jd_context: str = "",
) -> TurnScore:
    """Baseline judge: one overall 1-10 score, no rubric, no evidence, one
    sample. Returns the same TurnScore shape as score_answer, with a single
    criterion named "overall" (its score stays on the 1-10 scale)."""
    if not answer or len(answer.split()) < 3:
        lowest = {PLAIN_CRITERION: CriterionScore(PLAIN_CRITERION, 1.0, 0.0, "", "No substantive answer given.", False, 0)}
        return TurnScore(
            status="no_answer", criteria=lowest, overall=0.0, confidence=1.0,
            feedback="No answer was given to this question.",
            prompt_version=JUDGE_PLAIN_VERSION, rubric_version=PLAIN_RUBRIC_VERSION,
        )

    messages = [
        {"role": "system", "content": JUDGE_PLAIN_SYSTEM.format()},
        {"role": "user", "content": JUDGE_PLAIN_USER.format(
            role=role_title or "not specified", jd_context=jd_context or "not provided",
            question=question, answer=answer)},
    ]
    try:
        out, call = await client.chat_json("judge", messages, PlainJudgeOutput)
    except Exception as exc:   # a failed call has no score; never stored as 0
        return TurnScore(status="failed", prompt_version=JUDGE_PLAIN_VERSION,
                         rubric_version=PLAIN_RUBRIC_VERSION, error=str(exc)[:1000])

    criterion = CriterionScore(name=PLAIN_CRITERION, score=float(out.score), std=0.0, evidence="",
                               reason="", evidence_verified=False, samples=1)
    return TurnScore(
        status="ok",
        criteria={PLAIN_CRITERION: criterion},
        overall=overall_from_plain(out.score),
        confidence=None,             # one sample: no agreement to measure
        feedback=out.feedback.strip(),
        model=call.model,
        prompt_version=JUDGE_PLAIN_VERSION,
        rubric_version=PLAIN_RUBRIC_VERSION,
        latency_ms=call.latency_ms,
    )


__all__ = ["CriterionScore", "JudgeOutput", "LLMError", "implausible", "PlainJudgeOutput", "TurnScore", "aggregate",
           "evidence_in_answer", "overall_from_criteria", "overall_from_plain", "score_answer", "score_answer_plain"]
