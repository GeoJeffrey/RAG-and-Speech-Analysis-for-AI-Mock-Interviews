"""Compare interviewer models (chat + question writing) on 20 held-out sessions.

    python -m eval.chat_compare                                   # interview-chat-base vs interview-chat
    python -m eval.chat_compare --model base=ollama/qwen2.5:1.5b --model tuned=ollama/interview-chat

Sessions: 20, built from the 2 held-out sample profiles (never in training),
10 each, cycling through the round types (mixed, technical, hr, stress, panel),
up to 4 questions each, through the app's own question path
(core/interviewer/qgen.generate_question, including its check and retry).

Per model:
- question length (words), single-part rate, grounding rate (the question cites
  something that is really in the resume or JD), and how often the question
  writer failed (the app would fall back to a bank question);
- relevance 1-5, rated by gpt-oss-120b (cached, so both models get the same rater);
- follow-up decisions on held-out answers (from the judge data): agreement with
  the teacher's decision (gpt-oss-120b, same prompt);
- first-token time and tokens per second of the acknowledgement call, after a warm-up.

Decision rule: switch chat and qgen to the fine-tuned model only if its mean
relevance and single-part rate are both higher and its first-token time is at
most 20% worse. Writes eval/results/chat_compare.md and .csv.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import random
import statistics
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pydantic import BaseModel, Field  # noqa: E402

from core.interviewer.policy import QuestionBank  # noqa: E402
from core.interviewer.qgen import bank_examples, generate_question  # noqa: E402
from core.llm.client import LLMClient, LLMError  # noqa: E402
from core.llm.config import ModelConfig, ModelRef, RoleConfig, load_config  # noqa: E402
from core.rag.skills import load_skills, skill_gap  # noqa: E402

from finetune import chat_data as cd  # noqa: E402
from finetune import profiles as pf  # noqa: E402

RESULTS = ROOT / "eval" / "results"
JUDGE_DATA = ROOT / "finetune" / "data" / "judge"
ROUNDS = ("mixed", "technical", "hr", "stress", "panel")


class _QuickCheck(BaseModel):
    needs_followup: bool = False
    reason: str = ""
    followup_question: str = ""


class _Relevance(BaseModel):
    relevance: int = Field(ge=1, le=5)
    reason: str = ""


RATER_SYSTEM = """You rate interview questions written for a specific candidate and job.
Relevance (1-5): 5 = clearly about this job's requirements AND this candidate's resume, specific and
answerable out loud; 3 = relevant to the role but generic; 1 = off-topic or unanswerable.
Reply with JSON only: {"relevance": 1-5, "reason": "<one sentence>"}"""


def model_client(model: str, temperature: float = 0.6) -> LLMClient:
    base = load_config()
    ref = ModelRef.parse(model)
    roles = {r: RoleConfig(r, ref, (), temperature=temperature, max_tokens=300, timeout_s=300)
             for r in ("chat", "qgen")}
    return LLMClient(ModelConfig(base.providers, roles, base.env, base.pricing))


def sessions(n: int = 20, per_session: int = 4) -> list[dict]:
    """The held-out sessions: profile, round type, and the skills to ask about."""
    held = pf.held_out_profiles()
    out = []
    for s in range(n):
        p = held[s % len(held)]
        skills = [h.skill.id for h in skill_gap(p.resume, p.jd).required]
        random.Random(s).shuffle(skills)
        out.append({"id": s, "profile": p, "round": ROUNDS[s % len(ROUNDS)], "skills": skills[:per_session]})
    return out


def held_out_answers(limit: int = 60) -> list[dict]:
    rows = []
    for name in ("train.jsonl", "val.jsonl"):
        path = JUDGE_DATA / name
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                e = json.loads(line)
                if e["meta"]["profile"] in pf.HELD_OUT:
                    user = e["messages"][1]["content"]
                    rows.append({"question": user.split("Question: ", 1)[1].split("\nCandidate answer", 1)[0],
                                 "answer": user.split("Candidate answer (transcript): ", 1)[1]})
    random.Random(1).shuffle(rows)
    return rows[:limit]


async def ask_questions(client: LLMClient, plan: list[dict]) -> list[dict]:
    names = {s.id: s.name for s in load_skills()}
    cats = {s.id: s.category for s in load_skills()}
    bank = QuestionBank.load()
    out = []
    for sess in plan:
        asked: list[str] = []
        for k, skill in enumerate(sess["skills"]):
            behavioural = cats.get(skill) == "behavioural"
            persona = ("arjun" if behavioural else "priya") if sess["round"] == "panel" else None
            kwargs = cd.qgen_kwargs(sess["profile"], skill_name=names.get(skill, skill), difficulty=1 + k % 3,
                                    question_type="behavioural" if behavioural else "technical", round_type=sess["round"],
                                    asked=asked, examples=bank_examples(bank.questions, skill, 1 + k % 3),
                                    previous_answer="", persona_id=persona)
            started = time.perf_counter()
            try:
                g = await generate_question(client, **kwargs, role="qgen")
            except LLMError:
                g = None
            row = {"session": sess["id"], "profile": sess["profile"].id, "skill": skill, "round": sess["round"],
                   "seconds": round(time.perf_counter() - started, 2), "question": g.question if g else None,
                   "grounded": bool(g and g.grounding_source), "attempts": g.attempts if g else None}
            if g:
                row["words"] = len(g.question.split())
                row["single_part"] = not {"two-part", "not exactly one question"} & set(cd.question_problems(g.question))
                asked.append(g.question)
            out.append(row)
    return out


async def rate(rater: LLMClient, plan: list[dict], rows: list[dict]) -> None:
    by_session = {s["id"]: s for s in plan}
    for row in rows:
        if not row.get("question"):
            continue
        p = by_session[row["session"]]["profile"]
        msgs = [{"role": "system", "content": RATER_SYSTEM},
                {"role": "user", "content": f"Role: {p.role} ({p.level})\n\nJob description:\n{p.jd}\n\n"
                                            f"Resume:\n{p.resume}\n\nQuestion: {row['question']}"}]
        try:
            out, _ = await rater.chat_json("judge", msgs, _Relevance)
            row["relevance"] = out.relevance
        except LLMError:
            row["relevance"] = None


async def followups(client: LLMClient, teacher: LLMClient, answers: list[dict]) -> dict:
    agree = n = 0
    for a in answers:
        msgs = cd.quick_check_prompt("mixed", a["question"], a["answer"])
        try:
            want, _ = await teacher.chat_json("judge", msgs, _QuickCheck)
            got, _ = await client.chat_json("chat", msgs, _QuickCheck)
        except LLMError:
            continue
        n += 1
        agree += want.needs_followup == got.needs_followup
    return {"followup_agreement": round(agree / n, 3) if n else None, "followup_pairs": n}


async def latency(client: LLMClient, model: str, answers: list[dict], n: int = 10) -> dict:
    """First-token time (streamed, as the app streams acknowledgements) and tokens per second."""
    msgs = cd.ack_prompt("mixed", answers[0]["question"], answers[0]["answer"])
    async for _ in client.chat_stream("chat", msgs, max_tokens=60):   # warm-up: load the model
        pass
    firsts = []
    for a in answers[:n]:
        msgs = cd.ack_prompt("mixed", a["question"], a["answer"])
        started = time.perf_counter()
        first = None
        async for piece in client.chat_stream("chat", msgs, max_tokens=60):
            if first is None and piece:
                first = time.perf_counter() - started
        firsts.append(first or (time.perf_counter() - started))
    name = model.split("/", 1)[1]
    body = json.dumps({"model": name, "messages": msgs, "stream": False, "options": {"num_predict": 60}}).encode()
    resp = json.loads(urllib.request.urlopen(urllib.request.Request(
        "http://localhost:11434/api/chat", data=body, headers={"Content-Type": "application/json"}), timeout=300).read())
    tps = resp.get("eval_count", 0) / (resp.get("eval_duration", 1) / 1e9) if resp.get("eval_duration") else None
    ps = json.loads(urllib.request.urlopen("http://localhost:11434/api/ps", timeout=10).read())
    vram = next((m.get("size_vram", 0) / 2**30 for m in ps.get("models", []) if m["name"].startswith(name)), None)
    return {"first_token_s": round(statistics.median(firsts), 3), "tokens_per_s": round(tps, 1) if tps else None,
            "gpu_gb": round(vram, 2) if vram is not None else None}


def summarise(rows: list[dict]) -> dict:
    asked = [r for r in rows if r.get("question")]
    rel = [r["relevance"] for r in asked if r.get("relevance")]
    return {"questions": len(asked), "writer_failures": len(rows) - len(asked),
            "mean_words": round(statistics.mean(r["words"] for r in asked), 1) if asked else None,
            "single_part_rate": round(sum(r["single_part"] for r in asked) / len(asked), 3) if asked else None,
            "grounding_rate": round(sum(r["grounded"] for r in asked) / len(asked), 3) if asked else None,
            "mean_relevance": round(statistics.mean(rel), 2) if rel else None}


def decide(base: dict, tuned: dict) -> tuple[bool, str]:
    rel = (tuned.get("mean_relevance") or 0) > (base.get("mean_relevance") or 0)
    single = (tuned.get("single_part_rate") or 0) > (base.get("single_part_rate") or 0)
    fast = (tuned.get("first_token_s") or 1e9) <= 1.2 * (base.get("first_token_s") or 0)
    ok = rel and single and fast
    why = (f"relevance {'higher' if rel else 'not higher'}, single-part rate {'higher' if single else 'not higher'}, "
           f"first token {'within' if fast else 'more than'} 20% of the base")
    return ok, why


async def run(args) -> int:
    from finetune.teacher import load_env, teacher_client

    load_env()
    teacher = teacher_client(args.rater)
    plan = sessions(args.sessions)
    answers = held_out_answers()
    results, all_rows = {}, []
    for spec in args.model:
        label, model = spec.split("=", 1)
        print(f"{label}: {model}", file=sys.stderr)
        client = model_client(model)
        rows = await ask_questions(client, plan)
        await rate(teacher, plan, rows)
        summary = summarise(rows)
        summary.update(await followups(client, teacher, answers))
        summary.update(await latency(client, model, answers))
        results[label] = {"model": model, **summary}
        all_rows += [{"label": label, **r} for r in rows]
    labels = list(results)
    cols = ["model", "questions", "writer_failures", "mean_words", "single_part_rate", "grounding_rate",
            "mean_relevance", "followup_agreement", "first_token_s", "tokens_per_s", "gpu_gb"]
    lines = ["# Interviewer comparison", "",
             f"{len(plan)} held-out sessions ({', '.join(pf.HELD_OUT)}), up to 4 questions each; relevance rated by "
             f"{args.rater}; follow-up agreement with the same teacher on {results[labels[0]]['followup_pairs']} "
             "held-out answers.", "",
             "| | " + " | ".join(labels) + " |", "|---|" + "---|" * len(labels)]
    for c in cols:
        lines.append(f"| {c} | " + " | ".join(str(results[lb].get(c)) for lb in labels) + " |")
    if len(labels) == 2:
        ok, why = decide(results[labels[0]], results[labels[1]])
        lines += ["", f"Decision: {'switch chat and qgen to ' + results[labels[1]]['model'] if ok else 'keep ' + results[labels[0]]['model']} ({why})."]
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "chat_compare.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with (args.out / "chat_compare.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=sorted({k for r in all_rows for k in r}))
        w.writeheader()
        w.writerows(all_rows)
    print("\n".join(lines))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", action="append",
                    default=None, help="label=provider/model (repeat); default: base and tuned interview-chat")
    ap.add_argument("--rater", default="groq/openai/gpt-oss-120b")
    ap.add_argument("--sessions", type=int, default=20)
    ap.add_argument("--out", type=Path, default=RESULTS)
    args = ap.parse_args(argv)
    args.model = args.model or ["base=ollama/interview-chat-base", "tuned=ollama/interview-chat"]
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
