"""Build training data for the interviewer model (chat + question writing in one model).

    python -m finetune.build_chat_data            # run; rerun any time to resume (every call is cached)
    python -m finetune.build_chat_data --plan

1. Profiles: the sample resumes/JDs (minus the 2 held out for testing) plus
   ~100 fictional ones written by gpt-oss-20b (finetune/data/profiles/).
2. Examples, in the app's exact prompt formats (finetune/chat_data.py):
   - qgen (gpt-oss-120b): one short, single-part question tied to a resume line
     or JD requirement, for each required skill of a profile, in a random round
     type; about a quarter in a panel persona's voice; some with a previous
     answer, so the acknowledgement field is exercised too.
   - followup (gpt-oss-120b): question + candidate answer (weak to strong, from
     the judge data) -> follow up or move on, and a short probing question.
   - ack (gpt-oss-20b): one neutral sentence about the answer; a quarter in a
     panel persona's voice.
3. Automatic filters reject questions over 30 words, two-part questions, ungrounded
   questions, and acknowledgements that praise, score, ask or are generic. The
   rejection rate per kind and reason is reported.
4. Output: finetune/data/chat/{train,val}.jsonl (split by profile) and stats.json.

GROQ_API_KEY_2 is used only after key 1 reaches a daily limit (logged, never the key).
When gpt-oss-120b is out on every key, the cheap parts still run and the run stops
with what it has; rerun later to continue. The held-out profiles never appear.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pydantic import BaseModel  # noqa: E402

from core.interviewer.policy import QuestionBank  # noqa: E402
from core.interviewer.qgen import (  # noqa: E402
    _QGenOut, bank_examples, check_question, clean_ack, pick_type, verify_grounding,
)
from core.llm.client import LLMError  # noqa: E402
from core.rag.skills import load_skills, skill_gap  # noqa: E402

from finetune import chat_data as cd  # noqa: E402
from finetune import profiles as pf  # noqa: E402
from finetune.teacher import DEFAULT_CACHE, DailyLimitReached, teacher_client  # noqa: E402

OUT = ROOT / "finetune" / "data" / "chat"
JUDGE_DATA = ROOT / "finetune" / "data" / "judge"


class _QuickCheck(BaseModel):
    needs_followup: bool = False
    reason: str = ""
    followup_question: str = ""


def answer_pool() -> list[dict]:
    """Questions and candidate answers (quality levels 1-5) from the judge data, held-out profiles excluded."""
    pool = []
    for name in ("train.jsonl", "val.jsonl"):
        path = JUDGE_DATA / name
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            e = json.loads(line)
            if e["meta"]["profile"] in pf.HELD_OUT:
                continue
            user = e["messages"][1]["content"]
            question = user.split("Question: ", 1)[1].split("\nCandidate answer (transcript): ", 1)[0]
            answer = user.split("Candidate answer (transcript): ", 1)[1]
            pool.append({"question": question, "answer": answer, "level": e["meta"]["target_level"],
                         "profile": e["meta"]["profile"], "qtype": e["meta"]["question_type"]})
    return pool


def plan_qgen(profiles: list[pf.Profile], answers: list[dict], seed: int = 5) -> list[dict]:
    """One item per required skill of each profile, with round type, persona and difficulty."""
    rng = random.Random(seed)
    names = {s.id: s.name for s in load_skills()}
    cats = {s.id: s.category for s in load_skills()}
    bank = QuestionBank.load()
    items = []
    for p in profiles:
        for k, hit in enumerate(skill_gap(p.resume, p.jd).required):
            behavioural = cats.get(hit.skill.id) == "behavioural"
            persona = None
            if rng.random() < 0.25:                                     # panel round
                persona = "arjun" if behavioural else "priya"
            difficulty = 1 + (k % 3)
            qtype = "behavioural" if behavioural else ("situational" if difficulty == 3 and rng.random() < 0.3
                                                       else "technical")
            prev = rng.choice(answers)["answer"] if answers and rng.random() < 0.5 else ""
            items.append({"profile": p, "skill": hit.skill.id, "skill_name": names.get(hit.skill.id, hit.skill.id),
                          "difficulty": difficulty, "qtype": qtype, "persona": persona,
                          "round": "panel" if persona else rng.choice(cd.ROUND_TYPES), "previous": prev,
                          "examples": bank_examples(bank.questions, hit.skill.id, difficulty)})
    rng.shuffle(items)
    return items


async def teacher_question(client, msgs, kwargs):
    """The teacher's question for the app's prompt plus a teacher-only length note, checked
    like the app's generate_question (one attempt; a rejected question is simply skipped)."""
    from types import SimpleNamespace

    out, _ = await client.chat_json("qgen", cd.teacher_qgen_messages(msgs), _QGenOut)
    question = " ".join(out.question.split())
    if check_question(question, kwargs["asked_questions"]):
        return None
    grounding, source = verify_grounding(out.grounding, resume_text=kwargs["resume_context"],
                                         jd_text=kwargs["jd_context"])
    return SimpleNamespace(question=question, type=pick_type(out.type, kwargs["question_type"]),
                           grounding=grounding, grounding_source=source,
                           ack=clean_ack(out.ack) if kwargs["previous_answer"].strip() else "")


async def run(args) -> int:
    big = teacher_client(args.teacher, cache_dir=args.cache)
    small = teacher_client(args.cheap, cache_dir=args.cache)
    stopped = None
    examples: list[dict] = []
    kept, rejected = Counter(), Counter()
    started = time.perf_counter()
    big_out = False
    for c in (big, small):
        c.transport.example_counter = lambda: len(examples)
    try:
        # 1. profiles (cheap model, cached)
        try:
            profiles = await pf.generate(small, args.profiles, pf.load_generated())
        except DailyLimitReached as exc:
            profiles = pf.load_generated()
            stopped = f"{args.cheap}: {exc}"
        pf.save_generated([p for p in profiles if p.id.startswith("gen-")])
        train_profiles = [p for p in pf.training_profiles()]
        assert not {p.id for p in train_profiles} & set(pf.HELD_OUT)
        answers = answer_pool()
        print(f"{len(train_profiles)} training profiles ({len(pf.load_generated())} generated), "
              f"{len(answers)} candidate answers; held out: {', '.join(pf.HELD_OUT)}", flush=True)
        by_id = {p.id: p for p in train_profiles}
        rng = random.Random(9)

        # 2. acknowledgements (cheap model)
        ack_items = rng.sample(answers, min(len(answers), int(args.acks * 1.4)))
        for i, a in enumerate(ack_items):
            if kept["ack"] >= args.acks:
                break
            persona = rng.choice(cd.personas()) if rng.random() < 0.25 else None
            round_type = "panel" if persona else rng.choice(cd.ROUND_TYPES)
            msgs = cd.ack_prompt(round_type, a["question"], a["answer"], persona)
            try:
                res = await small.chat("qgen", msgs, max_tokens=400)
            except DailyLimitReached as exc:
                # The cheap model is out for today: skip to the questions and follow-ups.
                stopped = f"{args.cheap}: {exc}"
                break
            except LLMError:
                rejected[("ack", "teacher error")] += 1
                continue
            text = " ".join(res.text.strip().strip('"').split())
            problems = cd.ack_problems(text, a["answer"])
            if problems:
                rejected[("ack", problems[0])] += 1
                continue
            kept["ack"] += 1
            examples.append(cd.example("ack", msgs, text, {
                "profile": a["profile"], "teacher": args.cheap, "key_slot": small.transport.last_slot,
                "persona": persona, "round_type": round_type, "answer_level": a["level"]}))
        print(f"acks: {kept['ack']} kept, {sum(n for (k, _), n in rejected.items() if k == 'ack')} rejected", flush=True)

        # 3. questions and follow-up decisions (big model), interleaved
        qgen_items = plan_qgen(train_profiles, answers)
        fu_items = rng.sample(answers, min(len(answers), int(args.followups * 1.3)))
        asked: dict[str, list[str]] = {}
        for i in range(max(len(qgen_items), len(fu_items))):
            if kept["qgen"] >= args.qgen and kept["followup"] >= args.followups:
                break
            if i < len(qgen_items) and kept["qgen"] < args.qgen and not big_out:
                it = qgen_items[i]
                p = it["profile"]
                prior = asked.setdefault(p.id, [])
                kwargs = cd.qgen_kwargs(p, skill_name=it["skill_name"], difficulty=it["difficulty"],
                                        question_type=it["qtype"], round_type=it["round"], asked=prior,
                                        examples=it["examples"], previous_answer=it["previous"],
                                        persona_id=it["persona"])
                msgs = cd.qgen_messages(**kwargs)          # the app's prompt: the training input
                try:
                    g = await teacher_question(big, msgs, kwargs)
                except DailyLimitReached as exc:
                    big_out = True
                    stopped = f"{args.teacher}: {exc}"
                    g = None
                except LLMError:
                    g = None
                if g is None:
                    if not big_out:
                        rejected[("qgen", "teacher gave no usable question")] += 1
                else:
                    problems = cd.qgen_problems(g.question, g.grounding, p, prior)
                    if it["previous"] and g.ack and cd.ack_problems(g.ack, it["previous"]):
                        problems.append("ack " + cd.ack_problems(g.ack, it["previous"])[0])
                    if problems:
                        rejected[("qgen", problems[0])] += 1
                    else:
                        prior.append(g.question)
                        kept["qgen"] += 1
                        target = {"ack": g.ack, "question": g.question, "type": g.type, "grounding": g.grounding}
                        examples.append(cd.example("qgen", msgs, target, {
                            "profile": p.id, "teacher": args.teacher, "key_slot": big.transport.last_slot,
                            "persona": it["persona"], "round_type": it["round"], "skill": it["skill"],
                            "grounding_source": g.grounding_source}))
            if i < len(fu_items) and kept["followup"] < args.followups and not big_out:
                a = fu_items[i]
                round_type = rng.choice(cd.ROUND_TYPES)
                msgs = cd.quick_check_prompt(round_type, a["question"], a["answer"])
                try:
                    out, _ = await big.chat_json("judge", msgs, _QuickCheck)
                except DailyLimitReached as exc:
                    big_out = True
                    stopped = f"{args.teacher}: {exc}"
                    out = None
                except LLMError:
                    out = None
                    rejected[("followup", "teacher error")] += 1
                if out is not None:
                    target = {"needs_followup": out.needs_followup, "reason": out.reason.strip(),
                              "followup_question": out.followup_question.strip() if out.needs_followup else ""}
                    problems = cd.followup_problems(target)
                    if problems:
                        rejected[("followup", problems[0])] += 1
                    else:
                        kept["followup"] += 1
                        examples.append(cd.example("followup", msgs, target, {
                            "profile": a["profile"], "teacher": args.teacher, "key_slot": big.transport.last_slot,
                            "round_type": round_type, "answer_level": a["level"]}))
            if (i + 1) % 25 == 0:
                print(f"  {dict(kept)} kept so far", flush=True)
    except DailyLimitReached as exc:
        stopped = str(exc)
    except KeyboardInterrupt:
        stopped = "stopped by you"
    return write(args, examples, kept, rejected, stopped, time.perf_counter() - started)


def write(args, examples, kept, rejected, stopped, seconds) -> int:
    leaked = [e for e in examples if e["meta"].get("profile") in pf.HELD_OUT]
    if leaked:
        raise SystemExit(f"Refusing to write: {len(leaked)} examples come from held-out profiles.")
    train, val = cd.split_by_profile(examples)
    args.out.mkdir(parents=True, exist_ok=True)
    for name, rows in (("train", train), ("val", val)):
        with (args.out / f"{name}.jsonl").open("w", encoding="utf-8", newline="\n") as f:
            for row in rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    report = cd.rejection_report(rejected, kept)
    stats = {"examples": len(examples), "train": len(train), "validation": len(val),
             "by_kind": dict(kept), "panel": sum(1 for e in examples if e["meta"].get("persona")),
             "rejections": report, "teachers": {"qgen+followup": args.teacher, "ack+profiles": args.cheap},
             "key_slots": dict(Counter(e["meta"]["key_slot"] for e in examples)),
             "held_out": list(pf.HELD_OUT), "stopped": stopped, "seconds": round(seconds)}
    (args.out / "stats.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    print(f"\n{len(examples)} examples ({len(train)} train, {len(val)} validation): {dict(kept)}; "
          f"panel voice: {stats['panel']}; key slots: {stats['key_slots']}")
    for kind, r in report.items():
        print(f"  {kind:<9} kept {r['kept']:>4}, rejected {r['rejected']:>4} ({r['rejection_rate']:.0%}): {r['reasons']}")
    if stopped:
        print(f"Stopped early: {stopped}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--teacher", default="groq/openai/gpt-oss-120b", help="writes questions and follow-up decisions")
    ap.add_argument("--cheap", default="groq/openai/gpt-oss-20b", help="writes profiles and acknowledgements")
    ap.add_argument("--profiles", type=int, default=100, help="generated profiles to write")
    ap.add_argument("--qgen", type=int, default=320)
    ap.add_argument("--followups", type=int, default=240)
    ap.add_argument("--acks", type=int, default=240)
    ap.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--plan", action="store_true")
    args = ap.parse_args(argv)
    if args.plan:
        n = len(pf.training_profiles())
        print(f"profiles now: {n} (+ up to {args.profiles} generated); target {args.qgen} qgen, "
              f"{args.followups} follow-ups, {args.acks} acks = {args.qgen + args.followups + args.acks}")
        print(f"calls: ~{args.profiles} profile (20b), ~{int(args.acks * 1.2)} ack (20b), "
              f"~{int(args.qgen * 1.4 + args.followups * 1.1)} question/follow-up (120b)")
        return 0
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
