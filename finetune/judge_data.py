"""Pure functions for the judge training data: no model calls, no files
written. Used by build_judge_data.py and train_judge.py, and unit-tested.

A training example is one chat in the exact format the app uses at scoring
time (core/scoring/judge.py build_messages), with the teacher's agreed scores
as the assistant reply, in the exact JSON the app parses (JudgeOutput).
"""
from __future__ import annotations

import csv
import json
import random
import statistics
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

import yaml
from pydantic import BaseModel, Field

from core.rag import chunk_markdown
from core.rag.retrieval import BM25
from core.scoring.judge import JudgeOutput, build_messages, evidence_in_answer
from core.scoring.rubrics import Rubric

ROOT = Path(__file__).resolve().parents[1]
PROFILES = ROOT / "finetune" / "samples" / "profiles.yaml"
GOLD_DIRS = (ROOT / "eval" / "gold", ROOT / "eval" / "ratings")   # human-rated: test data only

LEVELS = {
    1: "very poor: off-topic, no real content, or 'I don't know' padded out",
    2: "weak: vague, generic, or mostly wrong, with little that answers the question",
    3: "adequate: answers the question with some specifics but misses depth or structure",
    4: "good: specific, correct and well organised, with a concrete example",
    5: "excellent: precise, insightful, with concrete numbers or trade-offs and clear ownership",
}
STYLES = (
    "short (20-40 words)",
    "rambling (150-220 words, repeats itself, goes off on tangents)",
    "confidently wrong on the key facts",
    "partially right: correct start, then a wrong or missing key part",
    "Indian-English phrasing (e.g. 'I have done', 'only', 'itself', 'basically', 'do the needful')",
    "spoken with fillers (um, uh, like, you know, so) and false starts",
    "speech-to-text transcript: no punctuation, a few misheard words",
    "structured: situation, task, action, result",
    "normal conversational answer (60-120 words)",
)
WEAK_ONLY = {STYLES[2], STYLES[3]}   # a wrong or half-right answer cannot be level 4 or 5


# ── inputs ────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Profile:
    id: str
    role: str
    level: str
    resume: str
    jd: str


@dataclass(frozen=True)
class QuestionItem:
    id: str
    text: str
    type: str          # technical | behavioural | situational
    skill: str
    source: str        # bank | generated
    profile: str       # whose role and job description the judge sees


def load_profiles(path: Path = PROFILES) -> list[Profile]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))["profiles"]
    return [Profile(p["id"], p["role"], p["level"], p["resume"], p["jd"]) for p in raw]


def as_context(chunks: Sequence[Any], max_chars: int = 600) -> str:
    """The same job-context block the app builds (apps/api/app/services/retrieval.py)."""
    out, used = [], 0
    for c in chunks:
        piece = f"[{c.section}] {c.text}" if c.section else c.text
        if used + len(piece) > max_chars:
            piece = piece[: max(0, max_chars - used)]
        if piece:
            out.append(piece)
            used += len(piece)
        if used >= max_chars:
            break
    return "\n".join(out) or "none"


def jd_context(profile: Profile, question: str, k: int = 2) -> str:
    """Top-k job-description chunks for the question (keyword search; the app
    also uses embeddings, but these job descriptions are one or two chunks)."""
    chunks = chunk_markdown(profile.jd)
    if not chunks:
        return "none"
    scores = BM25([c.search_text for c in chunks]).scores(question)
    ranked = sorted(range(len(chunks)), key=lambda i: -scores[i])[:k]
    return as_context([chunks[i] for i in sorted(ranked)])


# ── answers ───────────────────────────────────────────────────────────────────
def answer_specs(question_id: str, n: int) -> list[tuple[int, str]]:
    """(target level, style) for each answer to write: every level at least
    once when n >= 5, then extra levels; styles shuffled per question so the
    data is varied but reproducible."""
    rng = random.Random(question_id)
    levels = [1, 2, 3, 4, 5] * (n // 5) + rng.sample([1, 2, 3, 4, 5], n % 5)
    specs, used = [], Counter()
    for level in levels[:n]:
        allowed = [s for s in STYLES if level <= 3 or s not in WEAK_ONLY]
        style = min(allowed, key=lambda s: (used[s], rng.random()))   # spread styles evenly
        used[style] += 1
        specs.append((level, style))
    return specs


class WrittenAnswer(BaseModel):
    level: int = Field(ge=1, le=5)
    style: str = ""
    answer: str


class AnswerSet(BaseModel):
    answers: list[WrittenAnswer]


def answer_messages(q: QuestionItem, profile: Profile, specs: Sequence[tuple[int, str]]) -> list[dict[str, str]]:
    wanted = "\n".join(f"{i + 1}. level {lvl} ({LEVELS[lvl].split(':')[0]}), style: {style}"
                       for i, (lvl, style) in enumerate(specs))
    levels = "\n".join(f"{k} = {v}" for k, v in LEVELS.items())
    return [
        {"role": "system", "content": (
            "You write realistic spoken answers that candidates give in job interviews in India, "
            "to train a model that scores answers. Each answer is what the candidate said out loud, "
            "transcribed. Match the requested quality level exactly; do not make weak answers secretly "
            "good. Vary names, projects and numbers. Never mention the level or that this is an example.\n"
            f"Quality levels:\n{levels}\n"
            'Reply with JSON only: {"answers": [{"level": 1-5, "style": "<style>", "answer": "<text>"}]}')},
        {"role": "user", "content": (
            f"Role: {profile.role} ({profile.level})\nQuestion type: {q.type}\nQuestion: {q.text}\n\n"
            f"Candidate resume (answers may draw on it):\n{profile.resume.strip()}\n\n"
            f"Write {len(specs)} different answers, in this order:\n{wanted}")},
    ]


def usable_answers(out: AnswerSet, specs: Sequence[tuple[int, str]]) -> list[tuple[int, str, str]]:
    """(level, style, answer) for answers that are real text; levels come from
    our request, not the model's echo."""
    result = []
    for (level, style), a in zip(specs, out.answers):
        text = " ".join(a.answer.split())
        if len(text.split()) >= 3:
            result.append((level, style, text))
    return result


# ── agreement and targets ─────────────────────────────────────────────────────
def scores_by_criterion(rubric: Rubric, outputs: Sequence[JudgeOutput]) -> dict[str, list[int]]:
    wanted = set(rubric.names)
    out: dict[str, list[int]] = {n: [] for n in rubric.names}
    for o in outputs:
        seen = set()
        for c in o.criteria:
            name = c.name.strip().lower()
            if name in wanted and name not in seen:
                out[name].append(int(c.score))
                seen.add(name)
    return out


def agreement(rubric: Rubric, outputs: Sequence[JudgeOutput], *, samples: int = 3,
              max_spread: int = 1) -> tuple[bool, dict[str, int]]:
    """Keep an answer only when every sample scored every criterion and, per
    criterion, the highest and lowest score differ by at most `max_spread`."""
    by = scores_by_criterion(rubric, outputs)
    spread = {n: (max(v) - min(v)) if v else 99 for n, v in by.items()}
    complete = all(len(v) == samples for v in by.values())
    return complete and all(s <= max_spread for s in spread.values()), spread


def _median_int(values: Sequence[int]) -> int:
    """The median for an odd number of samples (always a real sample value).
    For two samples within a point of each other, the first sample's score:
    samples are ordered by teacher, the strongest first."""
    if len(values) % 2 == 0:
        return int(values[0])
    return int(round(statistics.median(values) + 1e-9))


def training_target(rubric: Rubric, answer: str, outputs: Sequence[JudgeOutput]) -> dict[str, Any]:
    """The JSON the app expects, from agreed samples: median score per
    criterion (rubric order), a verified evidence quote from a sample at the
    median (or ""), its reason, and the hint and feedback of the sample whose
    scores are closest to the medians."""
    by = scores_by_criterion(rubric, outputs)
    medians = {n: _median_int(v) for n, v in by.items()}
    criteria = []
    for name in rubric.names:
        candidates = [c for o in outputs for c in o.criteria if c.name.strip().lower() == name]
        at_median = [c for c in candidates if int(c.score) == medians[name]]
        verified = [c for c in at_median if evidence_in_answer(c.evidence, answer)]
        chosen = (verified or at_median or candidates)[0]
        criteria.append({"name": name, "score": medians[name],
                         "evidence": chosen.evidence.strip() if verified else "",
                         "reason": chosen.reason.strip()})

    def distance(o: JudgeOutput) -> int:
        got = {c.name.strip().lower(): int(c.score) for c in o.criteria}
        return sum(abs(got.get(n, 0) - m) for n, m in medians.items())

    best = min(outputs, key=distance)
    return {"criteria": criteria, "model_answer_hint": best.model_answer_hint.strip(),
            "feedback": best.feedback.strip()}


def training_example(rubric: Rubric, q: QuestionItem, profile: Profile, answer: str,
                     target: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
    messages = build_messages(rubric, q.text, answer, role_title=profile.role,
                              jd_context=jd_context(profile, q.text))
    return {"messages": messages + [{"role": "assistant", "content": json.dumps(target, ensure_ascii=False)}],
            "meta": {"question_id": q.id, "question_type": q.type, "rubric": rubric.id, "skill": q.skill,
                     "source": q.source, "profile": profile.id, **meta}}


# ── checks ────────────────────────────────────────────────────────────────────
def check_example(example: dict[str, Any], rubric: Rubric) -> list[str]:
    """Problems with one training example (empty list: fine). The assistant
    reply must parse as the app's JudgeOutput, name every rubric criterion
    once with an integer score 1-5, and quote only words in the answer."""
    problems: list[str] = []
    msgs = example.get("messages") or []
    if [m.get("role") for m in msgs] != ["system", "user", "assistant"]:
        return ["messages must be system, user, assistant"]
    user = msgs[1]["content"]
    if "Candidate answer (transcript): " not in user or f"Rubric ({rubric.id})" not in user:
        problems.append("user message is not the app's judge prompt")
    answer = user.split("Candidate answer (transcript): ", 1)[-1]
    try:
        data = json.loads(msgs[2]["content"])
        parsed = JudgeOutput.model_validate(data)
    except (ValueError, TypeError) as exc:
        return problems + [f"assistant reply is not the app's JSON: {str(exc)[:120]}"]
    names = [c.name for c in parsed.criteria]
    if sorted(names) != sorted(rubric.names):
        problems.append(f"criteria {names} != rubric {rubric.names}")
    for c in data["criteria"]:
        if not isinstance(c.get("score"), int) or not 1 <= c["score"] <= 5:
            problems.append(f"score for {c.get('name')} is not an integer 1-5")
        if c.get("evidence") and not evidence_in_answer(c["evidence"], answer):
            problems.append(f"evidence for {c.get('name')} is not in the answer")
    if not parsed.feedback:
        problems.append("feedback is empty")
    return problems


def split_by_question(examples: Sequence[dict[str, Any]], val_fraction: float = 0.1,
                      seed: int = 13) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Train/validation split with every answer to one question on the same side."""
    ids = sorted({e["meta"]["question_id"] for e in examples})
    random.Random(seed).shuffle(ids)
    n_val = max(1, round(len(ids) * val_fraction)) if len(ids) > 1 else 0
    val_ids = set(ids[:n_val])
    train = [e for e in examples if e["meta"]["question_id"] not in val_ids]
    val = [e for e in examples if e["meta"]["question_id"] in val_ids]
    return train, val


def score_distribution(examples: Iterable[dict[str, Any]]) -> dict[str, dict[int, int]]:
    """For each criterion, how many examples got each score 1-5."""
    dist: dict[str, Counter] = {}
    for e in examples:
        for c in json.loads(e["messages"][-1]["content"])["criteria"]:
            dist.setdefault(c["name"], Counter())[c["score"]] += 1
    return {name: {s: counts.get(s, 0) for s in range(1, 6)} for name, counts in sorted(dist.items())}


# ── never train on human-rated data ───────────────────────────────────────────
def _norm(text: str) -> str:
    return " ".join((text or "").lower().split())


def gold_answers(dirs: Sequence[Path] = GOLD_DIRS) -> set[str]:
    """Every answer text in the human-rated files (any CSV with an `answer` column)."""
    out: set[str] = set()
    for d in dirs:
        if not d.exists():
            continue
        for path in d.rglob("*.csv"):
            with path.open(encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    if row.get("answer"):
                        out.add(_norm(row["answer"]))
    return out


def gold_overlap(examples: Iterable[dict[str, Any]], gold: set[str]) -> list[str]:
    """Question ids of examples whose answer is a human-rated answer."""
    hits = []
    for e in examples:
        answer = e["messages"][1]["content"].split("Candidate answer (transcript): ", 1)[-1]
        if _norm(answer) in gold:
            hits.append(e["meta"]["question_id"])
    return hits
