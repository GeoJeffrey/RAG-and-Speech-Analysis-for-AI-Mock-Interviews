"""Which question to ask next.

`AdaptivePolicy` targets the skill with the highest (importance x uncertainty),
nudged towards weaker skills, and picks a difficulty that matches the current
mastery estimate. `FixedPolicy` asks bank questions in a fixed order and is the
baseline for the adaptivity experiment.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import yaml

from .skill_model import PRIOR_VAR, SkillModel

DEFAULT_BANK_DIR = Path(__file__).resolve().parents[2] / "data" / "question_bank"
ROUND_TYPES = ("mixed", "technical", "hr", "stress", "panel")


@dataclass(frozen=True)
class Question:
    id: str
    skill: str
    type: str               # behavioural | technical | situational
    difficulty: int         # 1 easy, 2 medium, 3 hard
    text: str
    followup_hint: str = ""
    rubric_hint: str = ""   # what a strong answer covers (for interviewers and reviewers)


@dataclass
class QuestionBank:
    questions: list[Question]

    @classmethod
    def load(cls, directory: str | Path | None = None) -> "QuestionBank":
        directory = Path(directory or DEFAULT_BANK_DIR)
        questions: list[Question] = []
        seen: set[str] = set()
        for path in sorted(directory.glob("*.yaml")):
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            for q in raw.get("questions", []):
                if q["id"] in seen:
                    raise ValueError(f"duplicate question id {q['id']} in {path.name}")
                seen.add(q["id"])
                questions.append(
                    Question(
                        id=q["id"], skill=q["skill"], type=q.get("type", "technical"),
                        difficulty=int(q.get("difficulty", 2)), text=q["text"].strip(),
                        followup_hint=q.get("followup_hint", ""), rubric_hint=q.get("rubric_hint", ""),
                    )
                )
        return cls(questions)

    def for_skill(self, skill: str) -> list[Question]:
        return [q for q in self.questions if q.skill == skill]

    def skills(self) -> set[str]:
        return {q.skill for q in self.questions}


@dataclass
class InterviewState:
    round_type: str = "mixed"
    max_questions: int = 8
    asked: list[str] = field(default_factory=list)          # question ids
    asked_skills: list[str] = field(default_factory=list)   # skill per asked question
    excluded: set[str] = field(default_factory=set)         # bank question ids that must not be asked here

    def count(self, skill: str) -> int:
        return self.asked_skills.count(skill)


@dataclass
class NextQuestion:
    skill: str
    difficulty: int
    question: Question | None   # None: no bank question left; caller generates one
    reason: str


class Policy(Protocol):
    def choose(self, model: SkillModel, bank: QuestionBank, state: InterviewState,
               categories: dict[str, str]) -> NextQuestion | None: ...


def target_difficulty(mastery: float) -> int:
    return 1 if mastery < 0.4 else 2 if mastery < 0.7 else 3


def _wants_behavioural(state: InterviewState) -> bool | None:
    """True = must be behavioural, False = must be technical, None = either."""
    if state.round_type in ("hr", "stress"):
        return True
    if state.round_type == "technical":
        return False
    # mixed and panel: start with a behavioural opener, then every third question.
    n = len(state.asked)
    return True if n == 0 or n % 3 == 2 else False


def _pick_question(bank: QuestionBank, skill: str, difficulty: int, state: InterviewState,
                   rng: random.Random) -> Question | None:
    options = [q for q in bank.for_skill(skill) if q.id not in state.asked and q.id not in state.excluded]
    if not options:
        return None
    best = min(abs(q.difficulty - difficulty) for q in options)
    closest = [q for q in options if abs(q.difficulty - difficulty) == best]
    return rng.choice(sorted(closest, key=lambda q: q.id))


@dataclass
class AdaptivePolicy:
    max_per_skill: int = 2
    weakness_bonus: float = 0.5
    seed: int | None = None

    def priority(self, model: SkillModel, skill: str) -> float:
        est = model.skills[skill]
        uncertainty = est.variance / PRIOR_VAR
        return est.weight * uncertainty * (1.0 + self.weakness_bonus * (1.0 - est.mastery))

    def choose(self, model: SkillModel, bank: QuestionBank, state: InterviewState,
               categories: dict[str, str]) -> NextQuestion | None:
        if len(state.asked) >= state.max_questions:
            return None
        rng = random.Random(self.seed if self.seed is not None else len(state.asked))
        want_behavioural = _wants_behavioural(state)

        def eligible(skill: str) -> bool:
            if state.count(skill) >= self.max_per_skill:
                return False
            is_beh = categories.get(skill) == "behavioural"
            return want_behavioural is None or is_beh == want_behavioural

        ranked = sorted((s for s in model.skills if eligible(s)), key=lambda s: -self.priority(model, s))
        if not ranked:  # nothing of the wanted kind left: relax the mix rule
            ranked = sorted((s for s in model.skills if state.count(s) < self.max_per_skill),
                            key=lambda s: -self.priority(model, s))
        for skill in ranked:
            est = model.skills[skill]
            diff = target_difficulty(est.mastery)
            q = _pick_question(bank, skill, diff, state, rng)
            reason = (f"{skill}: importance {est.weight:.1f}, mastery {est.mastery:.2f} "
                      f"+/- {est.sd:.2f}, difficulty {diff}")
            if q is not None:
                return NextQuestion(skill=skill, difficulty=diff, question=q, reason=reason)
        if ranked:
            skill = ranked[0]
            diff = target_difficulty(model.skills[skill].mastery)
            return NextQuestion(skill=skill, difficulty=diff, question=None,
                                reason=f"{skill}: no unused bank question, generate one")
        return None


@dataclass
class FixedPolicy:
    """Baseline: required skills in JD order, one medium question each, no adaptation."""

    def choose(self, model: SkillModel, bank: QuestionBank, state: InterviewState,
               categories: dict[str, str]) -> NextQuestion | None:
        if len(state.asked) >= state.max_questions:
            return None
        rng = random.Random(0)
        for skill in model.skills:
            if state.count(skill) >= 1:
                continue
            q = _pick_question(bank, skill, 2, state, rng)
            return NextQuestion(skill=skill, difficulty=2, question=q, reason=f"{skill}: fixed order")
        return None


def should_follow_up(needs_followup: bool, followups_so_far: int, round_type: str) -> bool:
    return needs_followup and followups_so_far < 1   # at most one follow-up per question, in every round
