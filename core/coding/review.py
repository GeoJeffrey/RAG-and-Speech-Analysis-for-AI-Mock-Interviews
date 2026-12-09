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

import re

import yaml
from pydantic import BaseModel, Field, field_validator

HINT_PENALTY = 0.3   # points (of 5) off the overall for each hint used
RUBRIC_PATH = Path(__file__).resolve().parents[2] / "data" / "coding_rubric.yaml"

REVIEW_VERSION = "coding_review/v4"
REVIEW_SYSTEM = """You are a senior engineer reviewing a candidate's solution in a mock coding interview. You speak to the candidate: use "you".
Never write "the candidate" or "they": always "you" and "your". Be short, specific and kind. Base every point on the code shown; do not invent tests or results.
If the code is unfinished or does not run, still say what is good about the approach so far, but only what the code or "What the candidate said" actually shows.
If you are told that nothing was written, say so plainly in one sentence; never invent an approach, a brute-force attempt or a plan the candidate did not describe, and use null for the ratings you cannot judge.
Rate from 1 (poor) to 5 (excellent):
- approach: is the algorithm a sensible choice for the problem?
- complexity: is the time and space complexity as good as the problem expects?
- clarity: is the code easy to read (names, structure, no dead code)?
- communication: how well did they explain their approach aloud (use "What the candidate said"); omit it (null) when they said nothing.
Reply with JSON only:
{{"works": "<what works, one sentence>", "approach": "<their approach, 1-2 sentences>",
"time_complexity": "<big-O and why, one sentence>", "space_complexity": "<big-O, one sentence>",
"improve": "<the ONE thing to improve, one sentence>",
"edge_cases": ["<a case the code misses or handles>", "..."],
"follow_up": "<at most one follow-up question an interviewer would ask next, ending with ?, or empty>",
"stronger_approach": "<2-3 sentences describing a stronger or cleaner approach to compare with>",
"scores": {{"approach": 1-5, "complexity": 1-5, "clarity": 1-5, "communication": 1-5 or null}}}}"""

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
{failures}

Time used: {used} of {limit}. Hints used: {hints}.
What the candidate said while working (transcribed): {said}"""


class ReviewScores(BaseModel):
    approach: int = Field(ge=1, le=5)
    complexity: int = Field(ge=1, le=5)
    clarity: int = Field(ge=1, le=5)
    communication: int | None = Field(default=None, ge=1, le=5)


_YOU = [(re.compile(r"\bthe candidate's\b", re.I), "your"), (re.compile(r"\bthe candidate\b", re.I), "you"),
        (re.compile(r"\bthey're\b", re.I), "you're"), (re.compile(r"\bthey\b", re.I), "you"),
        (re.compile(r"\btheir\b", re.I), "your"), (re.compile(r"\bthem\b", re.I), "you")]


def to_you(text: str) -> str:
    """The review is spoken to the candidate. A small model often writes about "the candidate" anyway."""
    for pattern, word in _YOU:
        text = pattern.sub(lambda m, w=word: w.capitalize() if m.group(0)[0].isupper() else w, text)
    return text


class Review(BaseModel):
    @field_validator("works", "approach", "time_complexity", "space_complexity", "improve", "stronger_approach",
                     mode="after")
    @classmethod
    def _second_person(cls, v: str) -> str:
        return to_you(v)

    @field_validator("works", "approach", "time_complexity", "space_complexity", "improve", "follow_up",
                     "stronger_approach", mode="before")
    @classmethod
    def _none_is_empty(cls, v: Any) -> Any:
        return "" if v is None else v   # a small model writes null for a field it has nothing to say about

    @field_validator("edge_cases", mode="before")
    @classmethod
    def _none_is_no_list(cls, v: Any) -> Any:
        return [] if v is None else v

    works: str = ""
    approach: str = ""
    time_complexity: str = ""
    space_complexity: str = ""
    improve: str = ""
    edge_cases: list[str] = Field(default_factory=list)
    follow_up: str = ""
    stronger_approach: str = ""
    @property
    def usable(self) -> bool:
        """Something worth saying: a small model that fills in nothing has not reviewed anything."""
        return any((self.works, self.approach, self.improve, self.time_complexity, self.stronger_approach))

    scores: ReviewScores | None = None   # a small model sometimes leaves it out: the text is kept, no rubric score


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


def _clock(seconds: int | None) -> str:
    return "unknown" if seconds is None else f"{seconds // 60} min {seconds % 60} s"


NOTHING_WRITTEN = chr(10) * 2 + "Nothing was written: the code is only the starting template."


def untouched(code: str) -> bool:
    """True when the code is only the starter template: no statement beyond comments, `pass` and the signature."""
    for line in (code or "").splitlines():
        s = line.strip()
        if not s or s.startswith(("#", "//", "/*", "*")) or s in ("pass", "{", "}", "};"):
            continue
        if s.startswith(("def ", "function ", "class ")) or s.endswith("{") and "(" in s and "return" not in s:
            continue
        return False
    return True


def review_messages(problem: dict[str, Any], language: str, code: str, run: dict[str, Any], *,
                    used_s: int | None = None, limit_s: int | None = None, hints: int = 0,
                    said: str = "") -> list[dict[str, str]]:
    return [
        {"role": "system", "content": REVIEW_SYSTEM.format()},
        {"role": "user", "content": REVIEW_USER.format(
            title=problem["title"], difficulty=problem["difficulty"], statement=problem["statement"].strip(),
            hint=problem.get("complexity_hint", "not given"), language=language, code=code[:8000],
            passed=run["passed"], total=run["total"], status=run["status"], failures=failures_text(problem, run),
            used=_clock(used_s), limit=_clock(limit_s), hints=hints, said=(said or "(nothing)")[:1500])
         + (NOTHING_WRITTEN if untouched(code) and not said.strip() else "")},
    ]


def correctness(passed: int, total: int) -> float:
    """1-5 from the share of tests passed (0 tests passed -> 1, all -> 5)."""
    return round(1 + 4 * (passed / total), 2) if total else 1.0


def score(passed: int, total: int, review: Review | None, *, hints_used: int = 0) -> dict[str, Any]:
    """The coding rubric (data/coding_rubric.yaml): correctness from the tests (partial credit for an unfinished
    solution), the rest from the review. Communication counts only when the candidate spoke. Each hint used takes
    HINT_PENALTY off the overall (never below 1). Without a review, only correctness is reported."""
    weights = {c["id"]: c["weight"] for c in rubric()["criteria"]}
    out: dict[str, Any] = {"correctness": correctness(passed, total), "hints_used": hints_used}
    if review is None or review.scores is None:
        return {**out, "overall": None}
    scores = review.scores.model_dump()
    out.update({k: v for k, v in scores.items() if v is not None})
    used = {k: w for k, w in weights.items() if k in out and k != "hints_used"}
    raw = sum(out[k] * w for k, w in used.items()) / sum(used.values())
    out["overall"] = round(max(1.0, raw - HINT_PENALTY * hints_used), 2)
    return out
