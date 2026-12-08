"""AI review and rubric score of a coding answer.

The interviewer model (the `chat` role) reads the problem, the code and the
test results and writes short feedback: approach, time and space complexity,
edge cases, and one follow-up question. It also rates approach, complexity and
clarity from 1 to 5. Correctness comes from the tests, never from the model.

The coding score is kept apart from the answer-judge scores and the research
tables (it lives in coding_attempts only). The prompt below is new and
versioned; the existing interview prompts are not changed.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

RUBRIC_PATH = Path(__file__).resolve().parents[2] / "data" / "coding_rubric.yaml"

REVIEW_VERSION = "coding_review/v1"
REVIEW_SYSTEM = """You are a senior engineer reviewing a candidate's solution in a mock coding interview.
Be short, specific and kind. Base every point on the code shown; do not invent tests or results.
Rate three things from 1 (poor) to 5 (excellent):
- approach: is the algorithm a sensible choice for the problem?
- complexity: is the time and space complexity as good as the problem expects?
- clarity: is the code easy to read (names, structure, no dead code)?
Reply with JSON only:
{{"approach": "<1-2 sentences>", "time_complexity": "<big-O and why, one sentence>",
"space_complexity": "<big-O, one sentence>", "edge_cases": ["<a case the code misses or handles>", "..."],
"follow_up": "<one follow-up question an interviewer would ask next>",
"scores": {{"approach": 1-5, "complexity": 1-5, "clarity": 1-5}}}}"""

REVIEW_USER = """Problem: {title} ({difficulty})
{statement}
Expected complexity hint: {hint}

Language: {language}
Code:
```
{code}
```

Tests passed: {passed} of {total}. Run status: {status}.
First failing tests (input, expected, got or error):
{failures}"""


class ReviewScores(BaseModel):
    approach: int = Field(ge=1, le=5)
    complexity: int = Field(ge=1, le=5)
    clarity: int = Field(ge=1, le=5)


class Review(BaseModel):
    approach: str
    time_complexity: str
    space_complexity: str
    edge_cases: list[str] = Field(default_factory=list)
    follow_up: str
    scores: ReviewScores


@lru_cache
def rubric() -> dict[str, Any]:
    return yaml.safe_load(RUBRIC_PATH.read_text(encoding="utf-8"))


def _short(value: Any, limit: int = 160) -> str:
    text = repr(value)
    return text if len(text) <= limit else text[:limit] + "…"


def failures_text(problem: dict[str, Any], run: dict[str, Any], limit: int = 3) -> str:
    tests = list(problem["examples"]) + list(problem["tests"])
    lines = []
    for case in run.get("cases", []):
        if case["ok"]:
            continue
        t = tests[case["i"]]
        outcome = f"error {case['error']}" if case.get("error") else f"got {_short(case.get('got'))}"
        lines.append(f"- input {_short(t['args'])}, expected {_short(t['expected'])}, {outcome}")
        if len(lines) >= limit:
            break
    return "\n".join(lines) or "(none)"


def review_messages(problem: dict[str, Any], language: str, code: str, run: dict[str, Any]) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": REVIEW_SYSTEM.format()},
        {"role": "user", "content": REVIEW_USER.format(
            title=problem["title"], difficulty=problem["difficulty"], statement=problem["statement"].strip(),
            hint=problem.get("complexity_hint", "not given"), language=language, code=code[:8000],
            passed=run["passed"], total=run["total"], status=run["status"], failures=failures_text(problem, run))},
    ]


def correctness(passed: int, total: int) -> float:
    """1-5 from the share of tests passed (0 tests passed -> 1, all -> 5)."""
    return round(1 + 4 * (passed / total), 2) if total else 1.0


def score(passed: int, total: int, review: Review | None) -> dict[str, Any]:
    """The coding rubric (data/coding_rubric.yaml): correctness from the tests, the rest from the review.
    Without a review, only correctness is reported and the overall is left empty."""
    weights = {c["id"]: c["weight"] for c in rubric()["criteria"]}
    out: dict[str, Any] = {"correctness": correctness(passed, total)}
    if review is None:
        return {**out, "overall": None}
    out.update(review.scores.model_dump())
    out["overall"] = round(sum(out[k] * w for k, w in weights.items()) / sum(weights.values()), 2)
    return out
