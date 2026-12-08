"""RQ3: does the adaptive interviewer find a candidate's weak skills in fewer questions?

    python -m eval.simulate                       # 30 runs per policy, gpt-oss-20b answers and judges
    python -m eval.simulate --runs 40 --judge groq/openai/gpt-oss-120b
    python -m eval.simulate --setting hard        # the harder setting (below)

Simulated candidates: each run draws a job of 5 technical skills (from the
question bank) and a candidate with a known ability per skill: 2 weak skills
(ability 0.15-0.35), the rest strong (0.70-0.90). The same candidates are
interviewed by both policies:

- AdaptivePolicy (the app's): asks about the skill with the highest
  importance x uncertainty, nudged towards weak skills, at a matching difficulty;
- FixedPolicy (the baseline): every skill once, in JD order, medium difficulty.

Each question goes to gpt-oss-20b, told to answer as a candidate of that ability
in that skill; the answer is scored by the app's judge (core/scoring/judge,
technical rubric, one sample) and updates the app's skill model
(core/interviewer/skill_model) exactly as in a real interview.

Per run and policy:
- questions needed to find the weak skills: the first question count from which
  the weak skills are the lowest estimates and stay so to the end (runs where
  they are never found are reported separately as the found rate);
- skill-estimate error: mean |estimate - true ability| over the job's skills,
  after every question (the line chart) and at the end.

Means with 95% bootstrap intervals over runs. Writes eval/results/simulate.md,
simulate.csv and simulate.png.

--setting hard: the policy has to choose. 10 skills, 3 truly weak, and an
8-question budget, so 2 skills are never asked by the fixed policy. The resume
claims 2-3 of the weak skills (and about half of the strong ones): claimed
skills start higher in the skill model (0.60 instead of 0.45), as in the app.
A weak skill counts as found when it has been asked about and its estimate is
below 0.5 (the practice plan's threshold). Reported: the share of truly weak skills found within the
budget, the questions needed to find all of them (when found), and the final
estimate error, adaptive vs fixed with paired bootstrap intervals, plus a
chart. Writes simulate_hard.md, .csv and .png.

Every model call is cached on disk (finetune/cache), so a rerun costs nothing
for the work already done. Groq's daily limits are respected: when every key
is used up the script writes the runs finished so far, marks the results as
partial, and the next run resumes from the cache.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import random
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Sequence

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.interviewer.policy import (  # noqa: E402
    DEFAULT_BANK_DIR, AdaptivePolicy, FixedPolicy, InterviewState, Question, QuestionBank,
)
from core.interviewer.skill_model import SkillModel  # noqa: E402
from core.rag.skills import load_skills  # noqa: E402

RESULTS = ROOT / "eval" / "results"
WEAK_RANGE = (0.15, 0.35)
STRONG_RANGE = (0.70, 0.90)

AnswerFn = Callable[["Candidate", str, str], Awaitable[str]]
ScoreFn = Callable[[str, str, str], Awaitable["tuple[float | None, float | None]"]]


# The bank the results were produced with. The question bank keeps growing; the simulation
# stays on these two files so both settings can be rerun from the cache with the same questions.
SIMULATION_BANK_FILES = ("behavioural.yaml", "technical.yaml")


def simulation_bank(directory: Path = DEFAULT_BANK_DIR) -> QuestionBank:
    import yaml

    questions = []
    for name in SIMULATION_BANK_FILES:
        raw = yaml.safe_load((directory / name).read_text(encoding="utf-8")) or {}
        for q in raw.get("questions", []):
            questions.append(Question(id=q["id"], skill=q["skill"], type=q.get("type", "technical"),
                                      difficulty=int(q.get("difficulty", 2)), text=q["text"].strip(),
                                      followup_hint=q.get("followup_hint", "")))
    return QuestionBank(questions)


# ── candidates ────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Candidate:
    run: int
    skills: tuple[str, ...]            # the job's required skills, in JD order
    ability: dict[str, float]          # true ability 0-1 per skill
    weak: frozenset[str]
    claimed: frozenset[str] = frozenset()   # skills the resume claims (start higher in the skill model)


def simulation_skills(bank: QuestionBank, categories: dict[str, str]) -> list[str]:
    """Technical skills with a bank question at every difficulty."""
    return sorted(s for s in bank.skills() if categories.get(s) != "behavioural"
                  and {q.difficulty for q in bank.for_skill(s)} >= {1, 2, 3})


def make_candidates(n: int, pool: Sequence[str], n_skills: int = 5, n_weak: int = 2,
                    seed: int = 0, mismatched: tuple[int, int] | None = None,
                    claim_strong: float = 0.5) -> list[Candidate]:
    """mismatched=(lo, hi): the resume claims lo-hi of the weak skills (and each strong skill with
    probability claim_strong). Without it nobody claims anything (the original setting; same draws)."""
    out = []
    for run in range(n):
        rng = random.Random(f"{seed}:{run}")
        skills = tuple(rng.sample(sorted(pool), n_skills))
        weak = frozenset(rng.sample(skills, n_weak))
        ability = {s: round(rng.uniform(*(WEAK_RANGE if s in weak else STRONG_RANGE)), 2) for s in skills}
        claimed: frozenset[str] = frozenset()
        if mismatched:
            k = rng.randint(*mismatched)
            claimed = frozenset(rng.sample(sorted(weak), min(k, len(weak)))) |                 frozenset(s for s in skills if s not in weak and rng.random() < claim_strong)
        out.append(Candidate(run, skills, ability, weak, claimed))
    return out


HARD = {"n_skills": 10, "n_weak": 3, "mismatched": (2, 3), "max_questions": 8}
WEAK_BELOW = 0.5


# ── one interview ─────────────────────────────────────────────────────────────
async def run_interview(policy: Any, cand: Candidate, answer: AnswerFn, score: ScoreFn, bank: QuestionBank,
                        categories: dict[str, str], names: dict[str, str], max_questions: int) -> list[dict]:
    """Interview the candidate with the policy; one trace row per question with the estimates after it."""
    model = SkillModel.from_priors([(s, 1.0) for s in cand.skills], shown_in_resume=cand.claimed)
    state = InterviewState(round_type="technical", max_questions=max_questions)
    trace: list[dict] = []
    while (nq := policy.choose(model, bank, state, categories)) is not None:
        if nq.question is not None:
            qid, text = nq.question.id, nq.question.text
        else:   # no bank question left: the app would generate one
            qid = f"gen:{nq.skill}:{len(state.asked)}"
            text = f"Walk me through a recent piece of work where you used {names.get(nq.skill, nq.skill)}."
        reply = await answer(cand, nq.skill, text)
        value, confidence = await score(nq.skill, text, reply)
        state.asked.append(qid)
        state.asked_skills.append(nq.skill)
        if value is not None:
            model.update(nq.skill, value, confidence)
        trace.append({"n": len(state.asked), "skill": nq.skill, "difficulty": nq.difficulty, "score": value,
                      "estimates": {s: e.mastery for s, e in model.skills.items()}})
    return trace


# ── metrics ───────────────────────────────────────────────────────────────────
def weak_identified(estimates: dict[str, float], weak: frozenset[str]) -> bool:
    """The weak skills are exactly the lowest estimates (ties broken against finding them)."""
    if not weak:
        return True
    ranked = sorted(estimates, key=lambda s: (estimates[s], s not in weak))
    cutoff = len(weak)
    return set(ranked[:cutoff]) == set(weak) and (len(ranked) == cutoff or
                                                  estimates[ranked[cutoff - 1]] < estimates[ranked[cutoff]])


def questions_needed(trace: Sequence[dict], weak: frozenset[str]) -> int | None:
    """First question count from which the weak skills are identified to the end; None if not at the end."""
    needed = None
    for row in trace:
        if weak_identified(row["estimates"], weak):
            needed = row["n"] if needed is None else needed
        else:
            needed = None
    return needed


def error_after(trace: Sequence[dict], cand: Candidate, n: int) -> float:
    """Mean |estimate - ability| after n questions (the prior before the first; the last one after the end)."""
    if n <= 0 or not trace:
        est = prior_estimates(cand)
    else:
        est = trace[min(n, len(trace)) - 1]["estimates"]
    return float(np.mean([abs(est[s] - cand.ability[s]) for s in cand.skills]))


def prior_estimates(cand: Candidate) -> dict[str, float]:
    model = SkillModel.from_priors([(s, 1.0) for s in cand.skills], shown_in_resume=cand.claimed)
    return {k: e.mastery for k, e in model.skills.items()}


def estimates_after(trace: Sequence[dict], cand: Candidate, n: int) -> dict[str, float]:
    return prior_estimates(cand) if n <= 0 or not trace else trace[min(n, len(trace)) - 1]["estimates"]


def asked_after(trace: Sequence[dict], n: int) -> set[str]:
    return {r["skill"] for r in trace[:max(0, n)]}


def found_share(estimates: dict[str, float], weak: frozenset[str], asked: set[str]) -> float:
    """Share of the truly weak skills that were asked about and are estimated below WEAK_BELOW
    (an unasked skill's prior of 0.45 is not a finding)."""
    return sum(s in asked and estimates[s] < WEAK_BELOW for s in weak) / len(weak) if weak else 1.0


def questions_to_find_all(trace: Sequence[dict], cand: Candidate) -> int | None:
    """First question count from which every weak skill is below WEAK_BELOW to the end; None if not at the end."""
    needed = None
    for row in trace:
        if found_share(row["estimates"], cand.weak, asked_after(trace, row["n"])) == 1.0:
            needed = row["n"] if needed is None else needed
        else:
            needed = None
    return needed


def summarise_run(policy: str, cand: Candidate, trace: Sequence[dict], max_questions: int) -> dict[str, Any]:
    needed = questions_needed(trace, cand.weak)
    return {"run": cand.run, "policy": policy, "skills": " ".join(cand.skills), "weak": " ".join(sorted(cand.weak)),
            "questions_asked": len(trace), "found": needed is not None, "questions_needed": needed,
            "final_error": round(error_after(trace, cand, len(trace)), 4),
            "curve": [round(error_after(trace, cand, n), 4) for n in range(max_questions + 1)],
            "claimed": " ".join(sorted(cand.claimed)),
            "mismatched": " ".join(sorted(cand.claimed & cand.weak)),
            "weak_found_share": round(found_share(estimates_after(trace, cand, len(trace)), cand.weak,
                                                  asked_after(trace, len(trace))), 4),
            "questions_to_find_all": questions_to_find_all(trace, cand),
            "found_curve": [round(found_share(estimates_after(trace, cand, n), cand.weak, asked_after(trace, n)), 4)
                            for n in range(max_questions + 1)],
            "mismatched_found_share": round(found_share(estimates_after(trace, cand, len(trace)), cand.claimed & cand.weak,
                                                        asked_after(trace, len(trace))), 4)
            if cand.claimed & cand.weak else None}


def mean_ci(values: Sequence[float], n_boot: int = 2000, seed: int = 0) -> tuple[float | None, float | None, float | None]:
    x = np.asarray([v for v in values if v is not None], dtype=float)
    if len(x) == 0:
        return None, None, None
    if len(x) == 1:
        return round(float(x[0]), 3), None, None
    rng = np.random.default_rng(seed)
    means = x[rng.integers(0, len(x), (n_boot, len(x)))].mean(axis=1)
    return round(float(x.mean()), 3), round(float(np.quantile(means, 0.025)), 3), round(float(np.quantile(means, 0.975)), 3)


def paired_diff_ci(a: Sequence[float], b: Sequence[float], n_boot: int = 2000, seed: int = 0):
    """mean(a - b) over paired runs, with a bootstrap interval."""
    return mean_ci([x - y for x, y in zip(a, b)], n_boot, seed)


def _fmt(m: tuple) -> str:
    mean, lo, hi = m
    if mean is None:
        return "—"
    return f"{mean}" + (f" [{lo}, {hi}]" if lo is not None else "")


def report(rows: Sequence[dict], max_questions: int, *, runs_wanted: int, answerer: str, judge: str,
           out: Path, chart: bool = True) -> str:
    policies = ["adaptive", "fixed"]
    by = {p: sorted((r for r in rows if r["policy"] == p), key=lambda r: r["run"]) for p in policies}
    done = min(len(by[p]) for p in policies)
    lines = ["# RQ3: adaptive vs fixed questioning (simulated candidates)", "",
             f"{done} runs per policy" + (f" (partial: {runs_wanted} wanted; rerun to resume)" if done < runs_wanted else "")
             + f". Each candidate: 5 technical skills, 2 weak (ability {WEAK_RANGE[0]}-{WEAK_RANGE[1]}), the rest strong "
             f"({STRONG_RANGE[0]}-{STRONG_RANGE[1]}); the same candidates for both policies. Answers by {answerer}, "
             f"scored by the app's judge on {judge} (technical rubric, 1 sample). At most {max_questions} questions. "
             "Brackets: 95% bootstrap intervals over runs.", "",
             "| Policy | Questions asked | Weak skills found | Questions needed (when found) | Final estimate error | Error after 5 questions |",
             "|---|---|---|---|---|---|"]
    for p in policies:
        rs = by[p]
        lines.append(f"| {p} | {_fmt(mean_ci([r['questions_asked'] for r in rs]))} | "
                     f"{_fmt(mean_ci([1.0 if r['found'] else 0.0 for r in rs]))} | "
                     f"{_fmt(mean_ci([r['questions_needed'] for r in rs if r['found']]))} | "
                     f"{_fmt(mean_ci([r['final_error'] for r in rs]))} | {_fmt(mean_ci([r['curve'][5] for r in rs]))} |")
    paired = [(a, f) for a in by["adaptive"] for f in by["fixed"] if a["run"] == f["run"]]
    if paired:
        lines += ["", "Adaptive minus fixed, paired by candidate:", "",
                  f"- final estimate error: {_fmt(paired_diff_ci([a['final_error'] for a, _ in paired], [f['final_error'] for _, f in paired]))}",
                  f"- error after 5 questions (same number of questions): "
                  f"{_fmt(paired_diff_ci([a['curve'][5] for a, _ in paired], [f['curve'][5] for _, f in paired]))}",
                  f"- weak skills found (rate): {_fmt(paired_diff_ci([float(a['found']) for a, _ in paired], [float(f['found']) for _, f in paired]))}"]
    lines += ["", "Chart: `eval/results/simulate.png` (estimate error after each question, mean and 95% interval)."]
    out.mkdir(parents=True, exist_ok=True)
    (out / "simulate.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with (out / "simulate.csv").open("w", newline="", encoding="utf-8") as f:
        cols = ["run", "policy", "skills", "weak", "questions_asked", "found", "questions_needed", "final_error"]
        w = csv.writer(f)
        w.writerow(cols + [f"error_after_{n}" for n in range(max_questions + 1)])
        for p in policies:
            for r in by[p]:
                w.writerow([r[c] for c in cols] + r["curve"])
    if chart and done:
        line_chart(by, max_questions, out / "simulate.png")
    return "\n".join(lines)


def line_chart(by: dict[str, list[dict]], max_questions: int, path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(7, 4.2), dpi=150)
    xs = list(range(max_questions + 1))
    for policy, colour in (("adaptive", "#2a6fdb"), ("fixed", "#d9822b")):
        stats = [mean_ci([r["curve"][n] for r in by[policy]]) for n in xs]
        mean = [s[0] for s in stats]
        ax.plot(xs, mean, marker="o", color=colour, label=f"{policy} ({len(by[policy])} runs)")
        if all(s[1] is not None for s in stats):
            ax.fill_between(xs, [s[1] for s in stats], [s[2] for s in stats], color=colour, alpha=0.18)
    ax.set_xlabel("Questions asked")
    ax.set_ylabel("Mean |estimate - true ability|")
    ax.set_title("Skill-estimate error during the interview (95% bootstrap interval)")
    ax.set_xticks(xs)
    ax.grid(alpha=0.3)
    ax.legend()
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def report_hard(rows: Sequence[dict], max_questions: int, *, runs_wanted: int, answerer: str, judge: str,
                out: Path, chart: bool = True) -> str:
    """The harder setting: weak skills found within the budget, questions to find them, estimate error."""
    policies = ["adaptive", "fixed"]
    by = {p: sorted((r for r in rows if r["policy"] == p), key=lambda r: r["run"]) for p in policies}
    done = min(len(by[p]) for p in policies)
    lines = ["# RQ3, harder setting: the policy has to choose", "",
             f"{done} runs per policy" + (f" (partial: {runs_wanted} wanted; rerun to resume)" if done < runs_wanted else "")
             + f". Each candidate: {HARD['n_skills']} technical skills, {HARD['n_weak']} truly weak (ability "
             f"{WEAK_RANGE[0]}-{WEAK_RANGE[1]}), the rest strong ({STRONG_RANGE[0]}-{STRONG_RANGE[1]}); a budget of "
             f"{max_questions} questions. The resume claims {HARD['mismatched'][0]}-{HARD['mismatched'][1]} of the weak "
             "skills and about half of the strong ones (claimed skills start at 0.60 in the skill model, others at "
             f"0.45). A weak skill counts as found when it was asked about and its estimate is below {WEAK_BELOW}. Answers by {answerer}, "
             f"scored by the app's judge on {judge} (technical rubric, 1 sample). Brackets: 95% bootstrap intervals "
             "over runs; the same candidates for both policies.", "",
             "| Policy | Weak skills found (share) | Claimed-but-weak found (share) | All weak found (runs) | "
             "Questions to find all (when found) | Final estimate error |", "|---|---|---|---|---|---|"]
    for p in policies:
        rs = by[p]
        lines.append(f"| {p} | {_fmt(mean_ci([r['weak_found_share'] for r in rs]))} | "
                     f"{_fmt(mean_ci([r['mismatched_found_share'] for r in rs if r['mismatched_found_share'] is not None]))} | "
                     f"{_fmt(mean_ci([1.0 if r['questions_to_find_all'] is not None else 0.0 for r in rs]))} | "
                     f"{_fmt(mean_ci([r['questions_to_find_all'] for r in rs if r['questions_to_find_all'] is not None]))} | "
                     f"{_fmt(mean_ci([r['final_error'] for r in rs]))} |")
    paired = [(a, f) for a in by["adaptive"] for f in by["fixed"] if a["run"] == f["run"]]
    if paired:
        both = [(a, f) for a, f in paired if a["questions_to_find_all"] is not None and f["questions_to_find_all"] is not None]
        lines += ["", "Adaptive minus fixed, paired by candidate:", "",
                  f"- weak skills found (share): {_fmt(paired_diff_ci([a['weak_found_share'] for a, _ in paired], [f['weak_found_share'] for _, f in paired]))}",
                  f"- claimed-but-weak skills found (share): {_fmt(paired_diff_ci([a['mismatched_found_share'] for a, _ in paired], [f['mismatched_found_share'] for _, f in paired]))}",
                  f"- all weak found (rate): {_fmt(paired_diff_ci([float(a['questions_to_find_all'] is not None) for a, _ in paired], [float(f['questions_to_find_all'] is not None) for _, f in paired]))}",
                  f"- questions to find all, runs where both found them ({len(both)}): "
                  f"{_fmt(paired_diff_ci([a['questions_to_find_all'] for a, _ in both], [f['questions_to_find_all'] for _, f in both]))}",
                  f"- final estimate error: {_fmt(paired_diff_ci([a['final_error'] for a, _ in paired], [f['final_error'] for _, f in paired]))}"]
    lines += ["", "Chart: `eval/results/simulate_hard.png` (share of weak skills found and estimate error after each "
                  "question, mean and 95% interval)."]
    out.mkdir(parents=True, exist_ok=True)
    (out / "simulate_hard.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with (out / "simulate_hard.csv").open("w", newline="", encoding="utf-8") as f:
        cols = ["run", "policy", "skills", "weak", "claimed", "mismatched", "questions_asked", "weak_found_share",
                "mismatched_found_share", "questions_to_find_all", "final_error"]
        w = csv.writer(f)
        w.writerow(cols + [f"found_after_{n}" for n in range(max_questions + 1)]
                   + [f"error_after_{n}" for n in range(max_questions + 1)])
        for p in policies:
            for r in by[p]:
                w.writerow([r[c] for c in cols] + r["found_curve"] + r["curve"])
    if chart and done:
        hard_chart(by, max_questions, out / "simulate_hard.png")
    return "\n".join(lines)


def hard_chart(by: dict[str, list[dict]], max_questions: int, path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2), dpi=150)
    xs = list(range(max_questions + 1))
    for ax, key, ylabel, title in ((axes[0], "found_curve", "Share of weak skills found", "Weak skills found"),
                                   (axes[1], "curve", "Mean |estimate - true ability|", "Skill-estimate error")):
        for policy, colour in (("adaptive", "#2a6fdb"), ("fixed", "#d9822b")):
            stats = [mean_ci([r[key][n] for r in by[policy]]) for n in xs]
            ax.plot(xs, [st[0] for st in stats], marker="o", color=colour, label=f"{policy} ({len(by[policy])} runs)")
            if all(st[1] is not None for st in stats):
                ax.fill_between(xs, [st[1] for st in stats], [st[2] for st in stats], color=colour, alpha=0.18)
        ax.set_xlabel("Questions asked")
        ax.set_ylabel(ylabel)
        ax.set_title(title)
        ax.set_xticks(xs)
        ax.grid(alpha=0.3)
        ax.legend()
    fig.suptitle("10 skills, 8 questions, 2-3 weak skills claimed on the resume (95% bootstrap intervals)")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


# ── the model calls ───────────────────────────────────────────────────────────
ANSWER_SYSTEM = """You play a job candidate in a spoken technical interview for a {role} role.
How well you really know {skill}: {level}
Answer the question the way that candidate really would, out loud, in the first person. Stay in
character: never mention levels, scores or that you are simulated, and do not let a better answer
slip out. Reply with the answer only."""

# Concrete descriptions: a language model told only "you are weak" still writes a competent
# answer, so each level fixes the length, the specificity and the mistakes.
LEVELS = (
    (0.7, "well. Answer in 90-120 words: correct and specific, name the right techniques or tools and why, "
          "give one concrete example from your own work with its result, and mention one trade-off."),
    (0.4, "only the basics. Answer in 60-90 words: correct but general, name one standard technique without "
          "explaining how it works, no trade-offs and no concrete example."),
    (0.0, "hardly at all; you have no real experience with it. Answer in 30-60 words: stay vague, make at least "
          "one clear technical mistake or misconception, name no technique or tool correctly, give no example, "
          "and sound unsure."),
)


def level_text(ability: float) -> str:
    return next(text for floor, text in LEVELS if ability >= floor)


def answer_messages(cand: Candidate, skill_name: str, ability: float, question: str,
                    role: str = "software engineer") -> list[dict[str, str]]:
    return [{"role": "system", "content": ANSWER_SYSTEM.format(role=role, skill=skill_name, level=level_text(ability))},
            {"role": "user", "content": question}]


def model_calls(answerer: Any, judge: Any, names: dict[str, str]) -> tuple[AnswerFn, ScoreFn]:
    from core.scoring.judge import score_answer
    from core.scoring.rubrics import rubric_for

    rubric = rubric_for("technical")

    async def answer(cand: Candidate, skill: str, question: str) -> str:
        res = await answerer.chat("chat", answer_messages(cand, names.get(skill, skill), cand.ability[skill], question),
                                  temperature=0.7, max_tokens=400)
        return res.text.strip()

    async def score(skill: str, question: str, reply: str) -> tuple[float | None, float | None]:
        ts = await score_answer(judge, rubric, question, reply, role_title="Software Engineer", samples=1)
        if ts.status == "failed" or ts.overall is None:
            return None, None
        return ts.overall / 100.0, ts.confidence

    return answer, score


async def simulate(args) -> int:
    from finetune.teacher import DailyLimitReached, teacher_client

    bank = simulation_bank()
    skills = load_skills()
    categories = {s.id: s.category for s in skills}
    names = {s.id: s.name for s in skills}
    answerer = teacher_client(args.answerer)
    judge = answerer if args.judge == args.answerer else teacher_client(args.judge)   # one budget per model
    answer, score = model_calls(answerer, judge, names)
    hard = args.setting == "hard"
    max_questions = args.max_questions or (HARD["max_questions"] if hard else 8)
    pool = simulation_skills(bank, categories)
    cands = (make_candidates(args.runs, pool, n_skills=HARD["n_skills"], n_weak=HARD["n_weak"], seed=args.seed,
                             mismatched=HARD["mismatched"]) if hard else make_candidates(args.runs, pool, seed=args.seed))
    rows: list[dict] = []
    stopped = None
    for cand in cands:
        try:
            pair = []
            for label, policy in (("adaptive", AdaptivePolicy(seed=cand.run)), ("fixed", FixedPolicy())):
                trace = await run_interview(policy, cand, answer, score, bank, categories, names, max_questions)
                pair.append(summarise_run(label, cand, trace, max_questions))
            rows += pair                      # a run counts only when both policies finished it
            print(f"run {cand.run + 1}/{len(cands)} done", file=sys.stderr, flush=True)
        except DailyLimitReached as e:
            stopped = str(e)
            break
    text = (report_hard if hard else report)(rows, max_questions, runs_wanted=args.runs, answerer=args.answerer,
                                            judge=args.judge, out=args.out, chart=not args.no_chart)
    print(text)
    if stopped:
        print(f"\nStopped early: {stopped}. Run the same command again later; finished calls come from the cache.",
              file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", type=int, default=30, help="candidates (runs per policy)")
    ap.add_argument("--setting", choices=("baseline", "hard"), default="baseline",
                    help="baseline: 5 skills, all asked; hard: 10 skills, 8 questions, mismatched resume claims")
    ap.add_argument("--max-questions", type=int, default=None, help="default 8 in both settings")
    ap.add_argument("--answerer", default="groq/openai/gpt-oss-20b")
    ap.add_argument("--judge", default="groq/openai/gpt-oss-20b")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", type=Path, default=RESULTS)
    ap.add_argument("--no-chart", action="store_true")
    args = ap.parse_args(argv)
    return asyncio.run(simulate(args))


if __name__ == "__main__":
    raise SystemExit(main())
