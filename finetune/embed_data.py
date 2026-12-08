"""Pure functions for the embedding training data (no model calls).

A pair is (query, positive resume line) plus a hard negative: another line
from the same resume that does not answer the query. Queries are of two kinds:
a job-description requirement the line satisfies, and an interviewer question
about the line. A teacher reads each profile once (numbered resume lines,
numbered JD requirements) and returns which line meets each requirement plus a
question and a requirement for each evidence line; every line number it gives
is checked against the profile before a pair is made.
"""
from __future__ import annotations

import random
import re
from typing import Any

from pydantic import BaseModel, Field

from finetune.judge_data import Profile

_SKIP = re.compile(r"^(#|##|skills\b)", re.I)


def resume_lines(profile: Profile) -> list[str]:
    """Evidence lines: resume lines with content (headings and the skills list left out)."""
    out = []
    in_skills = False
    for raw in profile.resume.splitlines():
        stripped = raw.strip()
        if stripped.startswith("#"):
            in_skills = bool(re.match(r"#+\s*(technical\s+)?skills\b", stripped, re.I))
            continue
        line = stripped.lstrip("-*• ").strip()
        if in_skills or len(line.split()) < 4 or _SKIP.match(stripped):
            continue
        out.append(line)
    return out


def jd_requirements(profile: Profile) -> list[str]:
    """Requirement lines of the job description (the title line left out)."""
    lines = [ln.strip().lstrip("-*• ").strip() for ln in profile.jd.splitlines() if ln.strip()]
    return [ln for ln in lines[1:] if len(ln.split()) >= 3]


class _Match(BaseModel):
    requirement: int
    line: int | None = None


class _LineQueries(BaseModel):
    line: int
    question: str = ""
    requirement: str = ""


class PairsOut(BaseModel):
    matches: list[_Match] = Field(default_factory=list)
    queries: list[_LineQueries] = Field(default_factory=list)


def pairs_prompt(profile: Profile) -> list[dict[str, str]]:
    lines = "\n".join(f"{i}. {ln}" for i, ln in enumerate(resume_lines(profile), 1))
    reqs = "\n".join(f"{i}. {r}" for i, r in enumerate(jd_requirements(profile), 1))
    return [
        {"role": "system", "content": (
            "You prepare data for training a search model that finds resume evidence for job requirements and "
            "interview questions. Use only the numbered lines given.\n"
            "1. For each job requirement, give the number of the ONE resume line that best shows it, or null if "
            "no line does.\n"
            "2. For each resume line that describes a project, job or achievement, write: an interviewer question "
            "about that specific line (one sentence, ending with '?', without copying the line's wording), and "
            "a short job-description requirement that this line would satisfy.\n"
            'Reply with JSON only: {"matches": [{"requirement": 1, "line": 3}], '
            '"queries": [{"line": 3, "question": "...?", "requirement": "..."}]}')},
        {"role": "user", "content": f"Resume lines:\n{lines}\n\nJob requirements:\n{reqs}"},
    ]


def make_pairs(profile: Profile, out: PairsOut, seed: int = 3) -> list[dict[str, Any]]:
    """Checked pairs with a hard negative from the same resume."""
    lines, reqs = resume_lines(profile), jd_requirements(profile)
    rng = random.Random(f"{seed}:{profile.id}")
    pairs = []

    def add(query: str, line_no: int | None, kind: str) -> None:
        query = " ".join((query or "").split())
        if not query or line_no is None or not 1 <= line_no <= len(lines) or len(lines) < 2:
            return
        positive = lines[line_no - 1]
        negatives = [ln for i, ln in enumerate(lines, 1) if i != line_no]
        pairs.append({"query": query, "positive": positive, "negative": rng.choice(negatives),
                      "profile": profile.id, "kind": kind})

    for m in out.matches:
        if 1 <= m.requirement <= len(reqs):
            add(reqs[m.requirement - 1], m.line, "jd_requirement")
    for q in out.queries:
        if q.question.strip().endswith("?"):
            add(q.question, q.line, "question")
        add(q.requirement, q.line, "requirement")
    seen, unique = set(), []
    for p in pairs:
        key = (p["query"].lower(), p["positive"])
        if key not in seen:
            seen.add(key)
            unique.append(p)
    return unique
