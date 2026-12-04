"""Match a resume and a job description against the skill taxonomy and
compute the skill gap shown before the interview starts."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

DEFAULT_SKILLS_PATH = Path(__file__).resolve().parents[2] / "data" / "skills.yaml"
_OPTIONAL = re.compile(r"\b(nice to have|preferred|bonus|plus|good to have|desirable|optional)\b", re.I)
_BEHAVIOURAL_CATEGORY = "behavioural"


@dataclass(frozen=True)
class Skill:
    id: str
    name: str
    category: str
    aliases: tuple[str, ...]


@dataclass
class SkillHit:
    skill: Skill
    weight: float                       # 1.0 required, 0.5 optional (JD only)
    evidence: list[str] = field(default_factory=list)


@dataclass
class SkillGap:
    required: list[SkillHit]            # in the JD
    shown: list[SkillHit]               # in the resume
    missing: list[SkillHit]             # required but not shown
    matched: list[SkillHit]             # required and shown

    @property
    def coverage(self) -> float:
        """Share of required technical skills (weighted) that the resume shows.
        Behavioural skills are left out: resumes rarely name them and the
        interview, not the resume, is where they are shown."""
        technical = [h for h in self.required if h.skill.category != _BEHAVIOURAL_CATEGORY]
        total = sum(h.weight for h in technical)
        got = sum(h.weight for h in self.matched if h.skill.category != _BEHAVIOURAL_CATEGORY)
        return round(got / total, 3) if total else 0.0


@lru_cache(maxsize=4)
def load_skills(path: str | None = None) -> tuple[Skill, ...]:
    raw = yaml.safe_load(Path(path or DEFAULT_SKILLS_PATH).read_text(encoding="utf-8"))
    return tuple(
        Skill(id=s["id"], name=s["name"], category=s["category"], aliases=tuple(str(a).lower() for a in s["aliases"]))
        for s in raw["skills"]
    )


def _alias_pattern(alias: str) -> re.Pattern[str]:
    # Word boundaries that also work for c++, c#, .net, node.js, ci/cd.
    return re.compile(r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9+#])", re.I)


@lru_cache(maxsize=512)
def _compiled(alias: str) -> re.Pattern[str]:
    return _alias_pattern(alias)


def find_skills(text: str, skills: tuple[Skill, ...] | None = None, *, detect_optional: bool = False) -> list[SkillHit]:
    skills = skills or load_skills()
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    hits: dict[str, SkillHit] = {}
    for line in lines:
        optional = bool(detect_optional and _OPTIONAL.search(line))
        for skill in skills:
            if any(_compiled(a).search(line) for a in skill.aliases):
                weight = 0.5 if optional else 1.0
                hit = hits.get(skill.id)
                if hit is None:
                    hits[skill.id] = SkillHit(skill=skill, weight=weight, evidence=[line[:200]])
                else:
                    hit.weight = max(hit.weight, weight)
                    if len(hit.evidence) < 3:
                        hit.evidence.append(line[:200])
    return sorted(hits.values(), key=lambda h: (-h.weight, h.skill.name))


def skill_gap(resume_text: str, jd_text: str, skills: tuple[Skill, ...] | None = None) -> SkillGap:
    skills = skills or load_skills()
    required = find_skills(jd_text, skills, detect_optional=True)
    shown = find_skills(resume_text, skills)
    shown_ids = {h.skill.id for h in shown}
    matched = [h for h in required if h.skill.id in shown_ids]
    missing = [h for h in required if h.skill.id not in shown_ids and h.skill.category != _BEHAVIOURAL_CATEGORY]
    return SkillGap(required=required, shown=shown, missing=missing, matched=matched)
