"""Score 5 example answers with a judge model in Ollama and check the output.

    python -m finetune.try_judge                       # ollama/interview-judge
    python -m finetune.try_judge --model ollama/qwen2.5:1.5b

Uses the app's judge prompt (core/scoring/judge.py), one call per answer, and
reports for each answer: valid JSON in the app's format, the score per
criterion, and whether the criteria got different scores (the current 1.5B
judge gives every criterion the same score). The five answers are new, not
from the training data, and range from very weak to strong.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.llm.client import LLMClient, LLMError  # noqa: E402
from core.llm.config import ModelConfig, ModelRef, RoleConfig, load_config  # noqa: E402
from core.llm.jsonio import extract_json  # noqa: E402
from core.scoring.judge import JudgeOutput, build_messages  # noqa: E402
from core.scoring.rubrics import rubric_for  # noqa: E402

ANSWERS = [
    ("technical", "What is the difference between a process and a thread?",
     "Not sure, I think both are same only, like programs running."),
    ("technical", "How would you find the second highest salary in each department?",
     "I would use a window function: DENSE_RANK() over (partition by department order by salary desc), "
     "then keep rows where the rank is 2. DENSE_RANK handles ties, so two people with the top salary do "
     "not hide the second one. On MySQL 5 without window functions I would use a correlated subquery."),
    ("behavioural", "Tell me about a time you disagreed with a teammate.",
     "Um, so in my final-year project my teammate wanted to use MongoDB and I wanted Postgres. We, uh, "
     "argued a bit and then the guide decided Postgres. It worked out fine."),
    ("behavioural", "Describe a project you saw through from idea to delivery.",
     "I built a hostel complaint tracker. I noticed complaints were lost in WhatsApp groups, so I proposed "
     "a small web app to the warden. I designed the FastAPI backend and Postgres schema, built the React "
     "form, and onboarded 600 students in two weeks. Resolution time dropped from about 5 days to 2. "
     "Next time I would collect feedback from staff earlier; they needed a mobile view I had not planned."),
    ("situational", "Production is down and the obvious fix did not work. What do you do in the next 30 minutes?",
     "First I tell the team lead and post in the incident channel so people know. Then I roll back the "
     "last deploy if it is recent, check the dashboards and error logs for what changed, and keep notes "
     "with timestamps. If rollback does not fix it I would bring in whoever owns that service."),
]


def judge_client(model: str) -> LLMClient:
    base = load_config()
    judge = base.role("judge")
    role = RoleConfig("judge", ModelRef.parse(model), (), temperature=judge.temperature,
                      max_tokens=judge.max_tokens, timeout_s=300)
    return LLMClient(ModelConfig(base.providers, {"judge": role}, base.env, base.pricing))


async def run(model: str) -> int:
    client = judge_client(model)
    ok = varied = 0
    for qtype, question, answer in ANSWERS:
        rubric = rubric_for(qtype)
        started = time.perf_counter()
        try:
            result = await client.chat("judge", build_messages(rubric, question, answer), json_mode=True)
        except LLMError as exc:
            print(f"- {question[:60]}: model error {exc}")
            continue
        seconds = time.perf_counter() - started
        try:
            out = JudgeOutput.model_validate(extract_json(result.text))
        except Exception as exc:
            print(f"- {question[:60]}: INVALID JSON ({str(exc)[:80]}), {seconds:.1f} s")
            continue
        scores = {c.name: c.score for c in out.criteria}
        complete = set(scores) == set(rubric.names)
        ok += complete
        varied += len(set(scores.values())) > 1
        print(f"- {question[:60]}\n  scores {scores}  {'valid' if complete else 'criteria missing'}, "
              f"{'different scores' if len(set(scores.values())) > 1 else 'ALL THE SAME'}, {seconds:.1f} s\n"
              f"  feedback: {out.feedback[:140]}")
    print(f"\n{model}: valid JSON with every criterion {ok}/{len(ANSWERS)}; "
          f"criteria scored differently {varied}/{len(ANSWERS)}")
    return 0 if ok == len(ANSWERS) else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default="ollama/interview-judge")
    args = ap.parse_args(argv)
    return asyncio.run(run(args.model))


if __name__ == "__main__":
    raise SystemExit(main())
