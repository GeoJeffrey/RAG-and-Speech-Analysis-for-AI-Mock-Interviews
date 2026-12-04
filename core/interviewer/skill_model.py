"""Per-skill estimate of the candidate's level, updated after every scored answer.

Each skill keeps a mastery mean (0-1) and a variance (uncertainty). An answer
score is a noisy observation of mastery; a 1-D Kalman update moves the mean
towards it and shrinks the variance. Low judge confidence = noisier observation
= smaller update. The interviewer asks about skills that are important AND
still uncertain, so it learns the candidate's level in fewer questions (RQ3).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Iterable

PRIOR_VAR = 0.0625          # sd 0.25: we know little before the interview
MIN_OBS_VAR = 0.02
LOW_CONF_EXTRA_VAR = 0.06


@dataclass
class SkillEstimate:
    skill_id: str
    weight: float = 1.0         # importance for this job (1 required, 0.5 optional)
    mastery: float = 0.5
    variance: float = PRIOR_VAR
    observations: int = 0

    @property
    def sd(self) -> float:
        return self.variance ** 0.5

    def as_dict(self) -> dict:
        return asdict(self)


def observation_variance(confidence: float | None) -> float:
    conf = 0.5 if confidence is None else min(max(confidence, 0.0), 1.0)
    return MIN_OBS_VAR + LOW_CONF_EXTRA_VAR * (1.0 - conf)


@dataclass
class SkillModel:
    skills: dict[str, SkillEstimate] = field(default_factory=dict)

    @classmethod
    def from_priors(
        cls,
        required: Iterable[tuple[str, float]],
        shown_in_resume: Iterable[str] = (),
        extra: Iterable[str] = (),
    ) -> "SkillModel":
        """required: (skill_id, weight) from the JD; skills shown on the resume
        start a little higher; `extra` adds skills (e.g. behavioural) at weight 0.7."""
        shown = set(shown_in_resume)
        model = cls()
        for skill_id, weight in required:
            model.skills[skill_id] = SkillEstimate(
                skill_id=skill_id, weight=weight, mastery=0.6 if skill_id in shown else 0.45
            )
        for skill_id in extra:
            model.skills.setdefault(skill_id, SkillEstimate(skill_id=skill_id, weight=0.7))
        return model

    def update(self, skill_id: str, score_0_1: float, confidence: float | None = None) -> SkillEstimate:
        est = self.skills.setdefault(skill_id, SkillEstimate(skill_id=skill_id, weight=0.5))
        obs = min(max(score_0_1, 0.0), 1.0)
        r = observation_variance(confidence)
        gain = est.variance / (est.variance + r)
        est.mastery = round(est.mastery + gain * (obs - est.mastery), 4)
        est.variance = round((1.0 - gain) * est.variance, 5)
        est.observations += 1
        return est

    def snapshot(self) -> dict[str, dict]:
        return {k: v.as_dict() for k, v in self.skills.items()}

    @classmethod
    def from_snapshot(cls, data: dict[str, dict]) -> "SkillModel":
        return cls(skills={k: SkillEstimate(**v) for k, v in (data or {}).items()})
