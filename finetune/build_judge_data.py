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
import json
import random
import sys
import time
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
from finetune.teacher import DEFAULT_CACHE, DEFAULT_TEACHER, DailyLimitReached, sample, teacher_client  # noqa: E402

OUT = ROOT / "finetune" / "data" / "judge"
SAMPLES = 3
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
async def score_one(client, rubric, q: jd.QuestionItem, profile: jd.Profile, answer: str) -> list[JudgeOutput]:
    messages = build_messages(rubric, q.text, answer, role_title=profile.role,
                              jd_context=jd.jd_context(profile, q.text))
    outputs = []
    for i in range(SAMPLES):
        with sample(i):
            try:
                out, _ = await client.chat_json("judge", messages, JudgeOutput)
                outputs.append(out)
            except LLMError as exc:
                print(f"  judge sample {i} failed for {q.id}: {str(exc)[:120]}", file=sys.stderr)
    return outputs


async def build(args) -> int:
    client = teacher_client(args.teacher, cache_dir=args.cache)
    profiles = {p.id: p for p in jd.load_profiles()}
    examples: list[dict] = []
    tried = rejected = 0
    started = time.perf_counter()
    stopped = None
    try:
        questions = bank_questions(list(profiles.values()))
        questions += await generated_questions(client, list(profiles.values()), args.generated_per_skill)
        random.Random(7).shuffle(questions)     # mix bank and generated, technical and behavioural
        if args.max_questions:
            questions = questions[:args.max_questions]
        print(f"{len(questions)} questions ({sum(q.source == 'bank' for q in questions)} bank, "
              f"{sum(q.source == 'generated' for q in questions)} generated)")
        for n, q in enumerate(questions, 1):
            if len(examples) >= args.target:
                break
            profile, rubric = profiles[q.profile], rubric_for(q.type)
            specs = jd.answer_specs(q.id, args.answers_per_question)
            try:
                written, _ = await client.chat_json("chat", jd.answer_messages(q, profile, specs), jd.AnswerSet)
            except LLMError as exc:
                print(f"  answers for {q.id} failed: {str(exc)[:120]}", file=sys.stderr)
                continue
            for level, style, answer in jd.usable_answers(written, specs):
                tried += 1
                outputs = await score_one(client, rubric, q, profile, answer)
                ok, spread = jd.agreement(rubric, outputs, samples=SAMPLES)
                if not ok:
                    rejected += 1
                    continue
                target = jd.training_target(rubric, answer, outputs)
                examples.append(jd.training_example(rubric, q, profile, answer, target,
                                                    {"target_level": level, "style": style, "teacher": args.teacher,
                                                     "max_spread": max(spread.values())}))
            print(f"[{n}/{len(questions)}] {q.id}: {len(examples)} kept, {rejected} rejected of {tried}")
    except DailyLimitReached as exc:
        stopped = str(exc)
    except LLMError as exc:
        stopped = f"teacher error: {exc}"
    except KeyboardInterrupt:
        stopped = "stopped by you"
    return write(args, examples, tried, rejected, stopped, client, time.perf_counter() - started)


def write(args, examples, tried, rejected, stopped, client, seconds) -> int:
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
    transport = client.transport
    stats = {
        "examples": len(good), "train": len(train), "validation": len(val),
        "questions": len({e["meta"]["question_id"] for e in good}),
        "val_questions": len({e["meta"]["question_id"] for e in val}),
        "answers_scored": tried, "rejected_disagreement": rejected, "rejected_format": bad,
        "teacher": args.teacher, "teacher_calls_new": transport.misses, "teacher_calls_cached": transport.hits,
        "budget_today": getattr(getattr(transport, "budget", None), "today", None),
        "stopped": stopped, "seconds": round(seconds),
        "score_distribution": jd.score_distribution(good),
        "by_source": {s: sum(e["meta"]["source"] == s for e in good) for s in ("bank", "generated")},
        "by_rubric": {r: sum(e["meta"]["rubric"] == r for e in good) for r in ("technical", "behavioural", "situational")},
    }
    (args.out / "stats.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    print(f"\n{len(good)} examples ({len(train)} train, {len(val)} validation, "
          f"{stats['questions']} questions, {stats['val_questions']} in validation); "
          f"{rejected} of {tried} answers rejected for disagreement, {bad} for format.")
    print(f"Teacher calls: {transport.misses} new, {transport.hits} from cache. Budget today: {stats['budget_today']}")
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
    calls = n_gen + questions + answers * SAMPLES
    tokens = n_gen * 1_200 + questions * 3_800 + answers * SAMPLES * 1_500
    keep = 0.75
    print(f"Questions: {n_bank} bank + {n_gen} generated -> {questions} used")
    print(f"Answers: {answers}; at ~{keep:.0%} agreement ~{int(answers * keep)} examples (target {args.target})")
    print(f"Teacher calls: ~{calls:,}; tokens: ~{tokens / 1e6:.1f}M")
    from finetune.teacher import Limits
    lim = Limits.from_env()
    days = max(tokens / lim.tokens_per_day, calls / lim.requests_per_day)
    print(f"At {lim.tokens_per_day:,} tokens/day and {lim.requests_per_day:,} requests/day: ~{days:.0f} day(s)")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--teacher", default=DEFAULT_TEACHER, help="provider/model (default %(default)s)")
    ap.add_argument("--target", type=int, default=1_500, help="stop after this many kept examples")
    ap.add_argument("--answers-per-question", type=int, default=10)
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
