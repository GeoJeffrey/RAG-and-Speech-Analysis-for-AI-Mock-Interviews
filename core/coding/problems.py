"""The coding problems (data/coding_problems/*.yaml)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

PROBLEMS_DIR = Path(__file__).resolve().parents[2] / "data" / "coding_problems"
DIFFICULTIES = ("easy", "medium", "hard")


@lru_cache
def load_problems(folder: str | None = None) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for path in sorted(Path(folder or PROBLEMS_DIR).glob("*.yaml")):
        p = yaml.safe_load(path.read_text(encoding="utf-8"))
        out[p["id"]] = p
    return out


def get_problem(problem_id: str) -> dict[str, Any] | None:
    return load_problems().get(problem_id)


def public(p: dict[str, Any]) -> dict[str, Any]:
    """What the candidate sees: the statement, starter code and the two examples. Hidden tests only as a count."""
    return {"id": p["id"], "title": p["title"], "difficulty": p["difficulty"], "topic": p["topic"],
            "minutes": p["minutes"], "statement": p["statement"], "function": p["function"],
            "starter": p["starter"], "examples": p["examples"], "hidden_tests": len(p["tests"])}


def all_tests(p: dict[str, Any]) -> list[dict[str, Any]]:
    """Examples first, then the hidden tests: a submission is judged on all of them."""
    return list(p["examples"]) + list(p["tests"])
