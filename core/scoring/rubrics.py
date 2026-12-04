from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

DEFAULT_RUBRICS_PATH = Path(__file__).resolve().parents[2] / "data" / "rubrics.yaml"


@dataclass(frozen=True)
class Criterion:
    name: str
    weight: float
    description: str
    anchors: dict[int, str]


@dataclass(frozen=True)
class Rubric:
    id: str                 # question type: behavioural | technical | situational
    version: str
    criteria: tuple[Criterion, ...]

    @property
    def names(self) -> list[str]:
        return [c.name for c in self.criteria]

    def as_prompt_text(self) -> str:
        lines = []
        for c in self.criteria:
            anchors = "; ".join(f"{k} = {v}" for k, v in sorted(c.anchors.items()))
            lines.append(f"- {c.name}: {c.description} Anchors: {anchors}")
        return "\n".join(lines)


@lru_cache(maxsize=4)
def load_rubrics(path: str | None = None) -> dict[str, Rubric]:
    raw = yaml.safe_load(Path(path or DEFAULT_RUBRICS_PATH).read_text(encoding="utf-8"))
    version = raw.get("version", "rubrics/unversioned")
    out: dict[str, Rubric] = {}
    for rid, spec in raw["rubrics"].items():
        criteria = tuple(
            Criterion(
                name=c["name"],
                weight=float(c.get("weight", 1.0)),
                description=c["description"],
                anchors={int(k): str(v) for k, v in c["anchors"].items()},
            )
            for c in spec["criteria"]
        )
        out[rid] = Rubric(id=rid, version=version, criteria=criteria)
    return out


def rubric_for(question_type: str) -> Rubric:
    rubrics = load_rubrics()
    # Stress and HR questions are scored as behavioural.
    key = {"stress": "behavioural", "hr": "behavioural", "behavioral": "behavioural"}.get(question_type, question_type)
    return rubrics.get(key, rubrics["behavioural"])
