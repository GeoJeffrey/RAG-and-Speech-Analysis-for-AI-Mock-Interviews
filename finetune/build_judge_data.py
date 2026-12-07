"""Build training data for the answer judge.

    python -m finetune.build_judge_data --plan          # what a full run costs
    python -m finetune.build_judge_data                 # run (resumes where it stopped)
    python -m finetune.build_judge_data --assemble-only # rebuild the files from the cache

1. Questions: every question in data/question_bank, plus questions written by
   the teacher with the app's own question prompt (core/interviewer/qgen.py)
   for each sample profile's job skills (finetune/samples/profiles.yaml).
2. Answers: per question, the teacher writes answers at quality levels 1-5 in
   varied styles (short, rambling, wrong, partly right, Indian-English, with
   fillers, transcript-like).
3. Scores: the teacher scores every answer with the app's rubric judge prompt,
   3 samples. An answer is kept only if, for every criterion, the samples are
   within 1 point; the target is the median score with a verified quote.
4. Output: finetune/data/judge/{train,val}.jsonl (90/10, split by question),
   stats.json (score distribution per criterion) and a printed report.

Every teacher call is cached in finetune/cache/, so stopping and rerunning
costs nothing twice. With a free-tier key the run stops when today's budget is
used ("run again tomorrow"); the files written so far are still valid.
Human-rated data (eval/gold, eval/ratings) is never used, and the run fails if
any of its answers turns up in the training data.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import random
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.interviewer.policy import QuestionBank  # noqa: E402
from core.interviewer.qgen import generate_question  # noqa: E402
from core.llm.client import LLMError  # noqa: E402
from core.rag.skills import load_skills, skill_gap  # noqa: E402
from core.scoring.judge import JudgeOutput, build_messages  # noqa: E402
from core.scoring.rubrics import rubric_for  # noqa: E402

from finetune import judge_data as jd  # noqa: E402
from finetune.teacher import DEFAULT_CACHE, DailyLimitReached, sample, teacher_client  # noqa: E402

OUT = ROOT / "finetune" / "data" / "judge"
QUESTION_TYPES = {"behavioural": "behavioural", "technical": "technical"}


# ── questions ─────────────────────────────────────────────────────────────────
def bank_questions(profiles: list[jd.Profile]) -> list[jd.QuestionItem]:
    """Bank questions, each paired with a profile whose job needs its skill
    (else any profile), so the judge sees a realistic role and job context."""
    needs = {p.id: {h.skill.id for h in skill_gap(p.resume, p.jd).required} for p in profiles}
    out = []
    for q in QuestionBank.load().questions:
        rng = random.Random(q.id)
        matching = [p for p in profiles if q.skill in needs[p.id]] or profiles
        out.append(jd.QuestionItem(q.id, q.text, q.type, q.skill, "bank", rng.choice(matching).id))
    return out


async def generated_questions(client, profiles: list[jd.Profile], per_skill: int) -> list[jd.QuestionItem]:
    """Questions the teacher writes with the app's question prompt, one per
    required skill per profile (more with per_skill > 1), at varied difficulty."""
    names = {s.id: s.name for s in load_skills()}
    bank = QuestionBank.load()
    out: list[jd.QuestionItem] = []
    for p in profiles:
        asked: list[str] = []
        for hit in skill_gap(p.resume, p.jd).required:
            behavioural = hit.skill.category == "behavioural"
            for k in range(per_skill):
                difficulty = 1 + (len(asked) + k) % 3
                qtype = "behavioural" if behavioural else ("situational" if difficulty == 3 and k % 2 else "technical")
                examples = [q.text for q in bank.for_skill(hit.skill.id)][:2]
                try:
                    g = await generate_question(
                        client, role_title=p.role, level=p.level, round_type="mixed",
                        skill_name=names.get(hit.skill.id, hit.skill.id), difficulty=difficulty,
                        question_type=qtype, jd_context="\n".join(hit.evidence),
                        resume_context=p.resume, asked_questions=asked, examples=examples)
                except LLMError as exc:
                    print(f"  question for {p.id}/{hit.skill.id} failed: {exc}", file=sys.stderr)
                    continue
                if g is None:
                    continue
                asked.append(g.question)
                out.append(jd.QuestionItem(f"gen-{p.id}-{hit.skill.id}-{k}", g.question, g.type,
                                           hit.skill.id, "generated", p.id))
    return out


# ── answers and scores ────────────────────────────────────────────────────────
def picked_for_rescore(question_id: str, answer: str, fraction: float) -> bool:
    """A fixed, reproducible ~fraction of answers is scored a second time."""
    digest = hashlib.sha256(f"{question_id}\n{answer}".encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") / 2**32 < fraction


class Judges:
    """The scoring teacher, with a fallback when its daily limit runs out."""

    def __init__(self, clients: list, models: list[str]) -> None:
        self.clients, self.models, self.active = clients, models, 0

    @property
    def model(self) -> str:
        return self.models[self.active]

    async def score(self, messages, seed: int) -> JudgeOutput | None:
        while True:
            client = self.clients[self.active]
            with sample(seed):
                try:
                    out, _ = await client.chat_json("judge", messages, JudgeOutput)
                    return out
                except DailyLimitReached as exc:
                    if self.active + 1 >= len(self.clients):
                        raise
                    print(f"  {self.model} is out for today ({str(exc)[:80]}); scoring with "
                          f"{self.models[self.active + 1]} from now on", flush=True)
                    self.active += 1
                except LLMError as exc:
                    print(f"  scoring failed: {str(exc)[:120]}", file=sys.stderr)
                    return None


class Progress:
    """Requests per example and an estimated finish, from this run's new calls."""

    def __init__(self, clients: list, target: int, already: int) -> None:
        self.clients, self.target, self.already = clients, target, already
        self.new_examples, self.new_requests = 0, 0
        self.started = time.time()

    def requests(self) -> int:
        return sum(c.transport.misses for c in self.clients)

    def add(self, examples: int, requests: int) -> None:
        if requests:                      # examples rebuilt from the cache cost nothing
            self.new_examples += examples
            self.new_requests += requests

    def per_example(self) -> float | None:
        return self.new_requests / self.new_examples if self.new_examples else None

    def report(self, kept: int, budgets: dict[str, dict | None]) -> str:
        rpe = self.per_example()
        minutes = (time.time() - self.started) / 60
        line = f"{kept}/{self.target} examples"
        if rpe:
            line += f", {rpe:.2f} requests per example"
            rate = self.new_examples / minutes if minutes > 0 else 0
            if rate:
                finish = datetime.now() + timedelta(minutes=(self.target - kept) / rate)
                line += f", ~{rate:.1f} examples/min, finish ~{finish:%a %H:%M} if limits allow"
            left = min((1000 - (b or {}).get("requests", 0)) for b in budgets.values())
            line += f"; today's requests left for ~{int(max(0, left) / rpe)} more examples"
        return line


def deadline(text: str) -> datetime:
    """'tuesday 23:59' -> the next such time (today if it is still ahead)."""
    day, hm = text.lower().split()
    days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    now = datetime.now()
    h, m = map(int, hm.split(":"))
    ahead = (days.index(day) - now.weekday()) % 7
    when = (now + timedelta(days=ahead)).replace(hour=h, minute=m, second=0, microsecond=0)
    return when if when > now else when + timedelta(days=7)


def lowered_target(kept: int, made_today: int, by: datetime, minimum: int) -> int:
    """When the token-per-day limit stops a run: what fits before `by`, at
    today's pace per day, but at least `minimum`."""
    days_left = max(0, (by.date() - datetime.now().date()).days)
    return max(minimum, kept + made_today * days_left)


async def build(args) -> int:
    saved = load_target(args.cache)
    target = min(args.target, saved["target"]) if saved else args.target
    if saved:
        print(f"Target lowered earlier to {saved['target']} ({saved['reason']})")
    writer = teacher_client(args.writer, cache_dir=args.cache)
    judge_models = [args.judge, *args.judge_fallback]
    judges = Judges([teacher_client(m, cache_dir=args.cache) for m in judge_models], judge_models)
    progress = Progress([writer, *judges.clients], target, 0)
    for c in (writer, *judges.clients):
        c.transport.example_counter = lambda: len(examples)
    profiles = {p.id: p for p in jd.load_profiles()}
    examples: list[dict] = []
    rescored: list[tuple[dict[str, int], dict[str, int]]] = []
    tried = failed = 0
    started = time.perf_counter()
    stopped = None
    next_report = 10
    try:
        questions = bank_questions(list(profiles.values()))
        # The generated questions were written (and cached) by the judge model; reuse them.
        questions += await generated_questions(judges.clients[0], list(profiles.values()), args.generated_per_skill)
        random.Random(7).shuffle(questions)     # mix bank and generated, technical and behavioural
        if args.max_questions:
            questions = questions[:args.max_questions]
        print(f"{len(questions)} questions; writer {args.writer}; judge {args.judge} "
              f"(fallback {', '.join(args.judge_fallback) or 'none'}); target {target}", flush=True)
        for n, q in enumerate(questions, 1):
            if len(examples) >= target:
                break
            before = progress.requests()
            made = 0
            profile, rubric = profiles[q.profile], rubric_for(q.type)
            specs = jd.answer_specs(q.id, args.answers_per_question)
            try:   # one call writes every quality level for this question
                written, _ = await writer.chat_json("chat", jd.answer_messages(q, profile, specs), jd.AnswerSet)
                writer_slot = writer.transport.last_slot
            except LLMError as exc:
                print(f"  answers for {q.id} failed: {str(exc)[:120]}", file=sys.stderr)
                continue
            for level, style, answer in jd.usable_answers(written, specs):
                tried += 1
                messages = build_messages(rubric, q.text, answer, role_title=profile.role,
                                          jd_context=jd.jd_context(profile, q.text))
                out = await judges.score(messages, seed=0)
                model = judges.model
                judge_slot = judges.clients[judges.active].transport.last_slot
                if out is None or not jd.agreement(rubric, [out], samples=1)[0]:
                    failed += 1                  # no reply, or not every criterion scored
                    continue
                if picked_for_rescore(q.id, answer, args.rescore):
                    again = await judges.score(messages, seed=1)
                    if again is not None and judges.model == model:
                        rescored.append(({c.name.strip().lower(): int(c.score) for c in out.criteria},
                                         {c.name.strip().lower(): int(c.score) for c in again.criteria}))
                target_json = jd.training_target(rubric, answer, [out])
                examples.append(jd.training_example(rubric, q, profile, answer, target_json,
                                                    {"target_level": level, "style": style,
                                                     "answer_writer": args.writer,
                                                     "writer_key_slot": writer_slot,
                                                     "judge_model": model, "judge_key_slot": judge_slot}))
                made += 1
            progress.add(made, progress.requests() - before)
            print(f"[{n}/{len(questions)}] {q.id}: {len(examples)} examples ({failed} failed of {tried})", flush=True)
            if len(examples) >= next_report:
                print("  progress: " + progress.report(len(examples), budgets_of([writer, *judges.clients])), flush=True)
                next_report = 25 * (len(examples) // 25 + 1)
    except DailyLimitReached as exc:
        # Every key (and every fallback judge) has reached a daily limit: keep what is done, and
        # lower the target to what fits by the deadline (never below --min-target).
        stopped = str(exc)
        new = lowered_target(len(examples), progress.new_examples, deadline(args.deadline), args.min_target)
        if new < target:
            save_target(args.cache, new, f"daily limits on every key; what fits by {args.deadline}")
            stopped += f". Target lowered to {new} examples to finish by {args.deadline}."
    except LLMError as exc:
        stopped = f"teacher error: {exc}"
    except KeyboardInterrupt:
        stopped = "stopped by you"
    return write(args, examples, tried, failed, stopped, [writer, *judges.clients],
                 time.perf_counter() - started, rescored, progress, target)


def budgets_of(clients: list) -> dict[str, dict | None]:
    return {c.config.role("judge").primary.model: getattr(getattr(c.transport, "budget", None), "today", None)
            for c in clients}


def load_target(cache: Path) -> dict | None:
    path = cache / "target.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def save_target(cache: Path, target: int, reason: str) -> None:
    (cache / "target.json").write_text(json.dumps({"target": target, "reason": reason}), encoding="utf-8")


def rescore_agreement(pairs: list[tuple[dict[str, int], dict[str, int]]]) -> dict:
    """How consistent the judge is with itself on the re-scored answers."""
    diffs = [abs(a[k] - b[k]) for a, b in pairs for k in a if k in b]
    if not diffs:
        return {"answers": len(pairs)}
    return {"answers": len(pairs), "criterion_scores": len(diffs),
            "exact": round(sum(d == 0 for d in diffs) / len(diffs), 3),
            "within_1": round(sum(d <= 1 for d in diffs) / len(diffs), 3),
            "mean_abs_diff": round(sum(diffs) / len(diffs), 3),
            "all_criteria_identical": round(sum(all(a[k] == b.get(k) for k in a) for a, b in pairs) / len(pairs), 3)}


def write(args, examples, tried, failed, stopped, clients, seconds, rescored, progress, target) -> int:
    gold = jd.gold_answers()
    leaked = jd.gold_overlap(examples, gold)
    if leaked:
        raise SystemExit(f"Refusing to write: {len(leaked)} examples use human-rated answers ({leaked[:5]}).")
    good, bad = [], 0
    for e in examples:
        if jd.check_example(e, rubric_for(e["meta"]["question_type"])):
            bad += 1
        else:
            good.append(e)
    train, val = jd.split_by_question(good, args.val_fraction)
    args.out.mkdir(parents=True, exist_ok=True)
    for name, rows in (("train", train), ("val", val)):
        with (args.out / f"{name}.jsonl").open("w", encoding="utf-8", newline="\n") as f:
            for row in rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    transports = [c.transport for c in clients]
    agreement = rescore_agreement(rescored)
    by_judge = {}
    for e in good:
        by_judge[e["meta"]["judge_model"]] = by_judge.get(e["meta"]["judge_model"], 0) + 1
    stats = {
        "examples": len(good), "target": target, "train": len(train), "validation": len(val),
        "questions": len({e["meta"]["question_id"] for e in good}),
        "val_questions": len({e["meta"]["question_id"] for e in val}),
        "answers_scored": tried, "failed_scoring": failed, "rejected_format": bad,
        "writer": args.writer, "judge": args.judge, "judge_fallback": args.judge_fallback,
        "examples_by_judge": by_judge, "rescore_agreement": agreement,
        "requests_per_example": round(progress.per_example(), 2) if progress.per_example() else None,
        "teacher_calls_new": sum(t.misses for t in transports),
        "teacher_calls_cached": sum(t.hits for t in transports),
        "budget_today": budgets_of(clients),
        "stopped": stopped, "seconds": round(seconds),
        "score_distribution": jd.score_distribution(good),
        "by_source": {s: sum(e["meta"]["source"] == s for e in good) for s in ("bank", "generated")},
        "by_rubric": {r: sum(e["meta"]["rubric"] == r for e in good) for r in ("technical", "behavioural", "situational")},
    }
    (args.out / "stats.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    print(f"\n{len(good)} examples ({len(train)} train, {len(val)} validation, "
          f"{stats['questions']} questions, {stats['val_questions']} in validation); "
          f"{failed} of {tried} answers could not be scored, {bad} failed the format check.")
    print(f"Scored by: {by_judge}. Requests per example: {stats['requests_per_example']}.")
    print(f"Re-scored {agreement.get('answers', 0)} answers: {agreement}")
    print(f"Teacher calls: {stats['teacher_calls_new']} new, {stats['teacher_calls_cached']} from cache.")
    for model, today in stats["budget_today"].items():
        print(f"  {model}: {today}")
    print("Score distribution per criterion (count of 1/2/3/4/5):")
    for name, counts in stats["score_distribution"].items():
        print(f"  {name:<14} " + " ".join(f"{counts[s]:>4}" for s in range(1, 6)))
    if stopped:
        print(f"\nStopped early: {stopped}")
    return 0


def plan(args) -> int:
    profiles = jd.load_profiles()
    n_bank = len(bank_questions(profiles))
    n_gen = sum(len(skill_gap(p.resume, p.jd).required) for p in profiles) * args.generated_per_skill
    questions = min(n_bank + n_gen, args.max_questions or 10**9)
    answers = questions * args.answers_per_question
    keep = 0.97                              # only replies that fail or miss a criterion are dropped
    needed_answers = min(answers, int(args.target / keep) + 1)
    needed_questions = -(-needed_answers // args.answers_per_question)
    writer_calls = needed_questions                       # one call writes all levels for a question
    judge_calls = int(needed_answers * (1 + args.rescore))
    print(f"Questions: {n_bank} bank + {n_gen} generated (already written and cached); "
          f"{needed_questions} needed for {args.target} examples")
    print(f"Writer {args.writer}: ~{writer_calls} calls; judge {args.judge}: ~{judge_calls} calls "
          f"(1 per answer + {args.rescore:.0%} re-scored)")
    print(f"~{(writer_calls + judge_calls) / args.target:.2f} requests per example")
    from finetune.teacher import Limits
    lim = Limits.from_env()
    print(f"At {lim.requests_per_day:,} requests/day per model: ~{max(writer_calls, judge_calls) / lim.requests_per_day:.1f} day(s)")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--writer", default="groq/openai/gpt-oss-20b", help="writes the answers (default %(default)s)")
    ap.add_argument("--judge", default="groq/openai/gpt-oss-120b", help="scores the answers (default %(default)s)")
    ap.add_argument("--judge-fallback", nargs="*", default=["groq/qwen/qwen3.8-27b"],
                    help="judges to use, in order, when the judge's daily limit runs out (default %(default)s; "
                         "Groq has retired llama-3.3-70b-versatile)")
    ap.add_argument("--rescore", type=float, default=0.1, help="share of answers scored a second time (default 0.1)")
    ap.add_argument("--min-target", type=int, default=400, help="never lower the target below this")
    ap.add_argument("--deadline", default="tuesday 23:59", help="finish by (for lowering the target), e.g. 'tuesday 23:59'")
    ap.add_argument("--target", type=int, default=550, help="stop after this many examples")
    ap.add_argument("--answers-per-question", type=int, default=5)
    ap.add_argument("--generated-per-skill", type=int, default=2)
    ap.add_argument("--max-questions", type=int, default=0, help="use only the first N questions (0: all)")
    ap.add_argument("--val-fraction", type=float, default=0.1)
    ap.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--plan", action="store_true", help="estimate calls, tokens and days, then exit")
    args = ap.parse_args(argv)
    if args.plan:
        return plan(args)
    return asyncio.run(build(args))


if __name__ == "__main__":
    raise SystemExit(main())
