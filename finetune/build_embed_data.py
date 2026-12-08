"""Build training data for the embedding model (resume evidence search).

    python -m finetune.build_embed_data          # rerun any time; every call is cached

For each profile (the sample profiles and the generated ones, see
finetune/profiles.py), gpt-oss-20b reads the numbered resume lines and JD
requirements once and returns (finetune/embed_data.py):
- which resume line meets each JD requirement,
- for each evidence line, an interviewer question about it and a JD-style
  requirement it satisfies.
Each pair gets a hard negative: another line of the same resume.

Output: finetune/data/embed/train.jsonl (training profiles), test.jsonl (the 2
held-out sample profiles, never trained on) and test_extra.jsonl (one in five
generated profiles, also kept out of training, so the retrieval test has a
realistic number of distractor lines and more queries), plus stats.json.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.llm.client import LLMError  # noqa: E402

from finetune import embed_data as ed  # noqa: E402
from finetune import profiles as pf  # noqa: E402
from finetune.teacher import DEFAULT_CACHE, DailyLimitReached, teacher_client  # noqa: E402

OUT = ROOT / "finetune" / "data" / "embed"


def embed_test_extra(profile_id: str) -> bool:
    """One in five generated profiles is kept out of embedding training (gen-000, gen-005, ...)."""
    return profile_id.startswith("gen-") and int(profile_id.split("-")[1]) % 5 == 0


async def run(args) -> int:
    client = teacher_client(args.teacher, cache_dir=args.cache)
    everyone = pf.training_profiles()
    extra = [p for p in everyone if embed_test_extra(p.id)]
    train_profiles = [p for p in everyone if not embed_test_extra(p.id)]
    test_profiles = pf.held_out_profiles()
    pairs: dict[str, list[dict]] = {"train": [], "test": [], "test_extra": []}
    failed = 0
    stopped = None
    client.transport.example_counter = lambda: len(pairs["train"]) + len(pairs["test"])
    try:
        for split, profiles in (("test", test_profiles), ("test_extra", extra), ("train", train_profiles)):
            for p in profiles:
                if split == "train" and len(pairs["train"]) >= args.target:
                    break
                try:
                    out, _ = await client.chat_json("chat", ed.pairs_prompt(p), ed.PairsOut, max_tokens=1500)
                except LLMError:
                    failed += 1
                    continue
                made = ed.make_pairs(p, out)
                for pair in made:
                    pair["teacher"] = args.teacher
                    pair["key_slot"] = client.transport.last_slot
                pairs[split] += made
    except DailyLimitReached as exc:
        stopped = str(exc)
    assert not {p["profile"] for p in pairs["train"]} & (set(pf.HELD_OUT) | {p.id for p in extra})
    args.out.mkdir(parents=True, exist_ok=True)
    for split, rows in pairs.items():
        with (args.out / f"{split}.jsonl").open("w", encoding="utf-8", newline="\n") as f:
            for row in rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    stats = {"train": len(pairs["train"]), "test": len(pairs["test"]), "test_extra": len(pairs["test_extra"]),
             "train_profiles": len({p["profile"] for p in pairs["train"]}),
             "test_profiles": sorted({p["profile"] for p in pairs["test"]}),
             "by_kind": dict(Counter(p["kind"] for p in pairs["train"])), "failed_profiles": failed,
             "teacher": args.teacher, "key_slots": dict(Counter(p["key_slot"] for v in pairs.values() for p in v)),
             "stopped": stopped}
    (args.out / "stats.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    print(json.dumps(stats, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--teacher", default="groq/openai/gpt-oss-20b")
    ap.add_argument("--target", type=int, default=2000, help="training pairs to stop at")
    ap.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    ap.add_argument("--out", type=Path, default=OUT)
    return asyncio.run(run(ap.parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
