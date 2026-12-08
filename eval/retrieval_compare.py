"""Compare embedding models on held-out resume-evidence search.

    finetune/.venv/Scripts/python -m eval.retrieval_compare \
        --model base=sentence-transformers/all-MiniLM-L6-v2 --model tuned=finetune/out/embed-minilm

Queries are JD requirements and interviewer questions; the answer is one
resume line (finetune/data/embed/test.jsonl: the 2 held-out sample profiles;
test_extra.jsonl: generated profiles kept out of training). The corpus is every
evidence line of all those profiles together, so each query has many
distractors. For each model: recall@5 and MRR, dense vectors only and hybrid
with BM25 (the app's reciprocal-rank fusion, core/rag/retrieval.py), on both
query sets, each with a 95% bootstrap confidence interval (queries resampled
with replacement, 2,000 times), and the fine-tuned minus base difference with a
paired bootstrap interval (both models scored on the same resampled queries).
Writes eval/results/retrieval_compare.md and .csv.

Decision: the fine-tuned model is switched on in the app only if it wins on both
query sets: higher recall@5 and higher MRR with hybrid retrieval (as in the app)
on the held-out sample profiles and on the held-out generated profiles.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path
from typing import Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if os.getenv("FT_CACHE_DIR"):   # optional: keep model downloads off a full system drive
    os.environ.setdefault("HF_HOME", os.path.join(os.environ["FT_CACHE_DIR"], "hf"))
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

from core.rag.retrieval import HybridIndex  # noqa: E402

DATA = ROOT / "finetune" / "data" / "embed"
RESULTS = ROOT / "eval" / "results"


def read_pairs(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def corpus_from(pairs: Sequence[dict]) -> list[str]:
    """Every evidence line of the profiles in the test sets (positives and negatives), once each."""
    from finetune import embed_data as ed
    from finetune import profiles as pf

    ids = {p["profile"] for p in pairs}
    profiles = [p for p in pf.held_out_profiles() + pf.load_generated() if p.id in ids]
    lines = {ln for p in profiles for ln in ed.resume_lines(p)}
    lines |= {p["positive"] for p in pairs} | {p["negative"] for p in pairs}
    return sorted(lines)


def rank_metrics(ranked: Sequence[Sequence[str]], positives: Sequence[str], k: int = 5) -> dict[str, float]:
    """recall@k and MRR (reciprocal rank of the positive, 0 when not in the list)."""
    hits, rr = 0, 0.0
    for ranking, pos in zip(ranked, positives):
        if pos in ranking[:k]:
            hits += 1
        if pos in ranking:
            rr += 1.0 / (ranking.index(pos) + 1)
    n = len(positives) or 1
    return {"recall@5": round(hits / n, 3), "mrr": round(rr / n, 3), "queries": len(positives)}


def per_query(ranked: Sequence[Sequence[str]], positives: Sequence[str], k: int = 5) -> dict[str, list[float]]:
    """Per-query hit@k (0/1) and reciprocal rank, for the bootstrap."""
    hits = [1.0 if pos in r[:k] else 0.0 for r, pos in zip(ranked, positives)]
    rr = [1.0 / (list(r).index(pos) + 1) if pos in r else 0.0 for r, pos in zip(ranked, positives)]
    return {"recall@5": hits, "mrr": rr}


def bootstrap_ci(values: Sequence[float], other: Sequence[float] | None = None, n: int = 2000,
                 seed: int = 0, level: float = 0.95) -> tuple[float, float]:
    """Percentile bootstrap interval of the mean of `values`, or, given `other` (paired,
    same queries), of mean(values) - mean(other)."""
    import random

    if not values:
        return (0.0, 0.0)
    rng = random.Random(seed)
    m = len(values)
    stats = []
    for _ in range(n):
        idx = [rng.randrange(m) for _ in range(m)]
        mean = sum(values[i] for i in idx) / m
        if other is not None:
            mean -= sum(other[i] for i in idx) / m
        stats.append(mean)
    stats.sort()
    lo, hi = stats[int((1 - level) / 2 * n)], stats[min(n - 1, int((1 + level) / 2 * n))]
    return (round(lo, 3), round(hi, 3))


def wins_on_both(results: dict, base: str, tuned: str, mode: str = "hybrid") -> tuple[bool, str]:
    """Tuned wins only if recall@5 and MRR are both higher on every query set."""
    sets = sorted({key.split("/")[0] for key in results[base]} & {key.split("/")[0] for key in results[tuned]})
    lost = [f"{metric} on {qset}" for qset in sets for metric in ("recall@5", "mrr")
            if results[tuned][f"{qset}/{mode}"][metric] <= results[base][f"{qset}/{mode}"][metric]]
    return (not lost and bool(sets)), ("wins on " + " and ".join(sets) if not lost else "not higher: " + ", ".join(lost))


def evaluate(model_path: str, corpus: list[str], sets: dict[str, list[dict]]) -> dict[str, dict[str, float]]:
    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer(model_path)
    index: HybridIndex[str] = HybridIndex()
    index.add(corpus, corpus, model.encode(corpus, normalize_embeddings=True, batch_size=64))
    out = {}
    for name, pairs in sets.items():
        if not pairs:
            continue
        qv = model.encode([p["query"] for p in pairs], normalize_embeddings=True, batch_size=64)
        for mode in ("vector", "hybrid"):
            ranked = [[h.key for h in index.search(p["query"], v, k=50, mode=mode, candidates=50)]
                      for p, v in zip(pairs, qv)]
            positives = [p["positive"] for p in pairs]
            out[f"{name}/{mode}"] = {**rank_metrics(ranked, positives), "_per_query": per_query(ranked, positives)}
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", action="append", required=True, help="label=path or Hugging Face id (repeat)")
    ap.add_argument("--out", type=Path, default=RESULTS)
    args = ap.parse_args(argv)
    sets = {"held-out profiles": read_pairs(DATA / "test.jsonl"), "held-out generated": read_pairs(DATA / "test_extra.jsonl")}
    corpus = corpus_from([p for v in sets.values() for p in v])
    results = {}
    for spec in args.model:
        label, path = spec.split("=", 1)
        print(f"{label}: {path}", file=sys.stderr)
        results[label] = evaluate(path, corpus, sets)
    lines = ["# Retrieval comparison", "",
             f"Corpus: {len(corpus)} resume lines from the held-out profiles. Queries: "
             + ", ".join(f"{k} {len(v)}" for k, v in sets.items()) + ". Vector = dense only; hybrid = with BM25 (RRF). "
             "Brackets: 95% bootstrap interval over queries (2,000 resamples).",
             "", "| Model | Query set | Retrieval | recall@5 | MRR |", "|---|---|---|---|---|"]
    rows = [["model", "query_set", "retrieval", "recall_at_5", "recall_ci_low", "recall_ci_high",
             "mrr", "mrr_ci_low", "mrr_ci_high", "queries"]]
    for label, res in results.items():
        for key, m in res.items():
            qset, mode = key.split("/")
            rci = bootstrap_ci(m["_per_query"]["recall@5"])
            mci = bootstrap_ci(m["_per_query"]["mrr"])
            lines.append(f"| {label} | {qset} | {mode} | {m['recall@5']} [{rci[0]}, {rci[1]}] | "
                         f"{m['mrr']} [{mci[0]}, {mci[1]}] |")
            rows.append([label, qset, mode, m["recall@5"], *rci, m["mrr"], *mci, m["queries"]])
    labels = list(results)
    if len(labels) == 2:
        a, b = labels
        lines += ["", f"Difference {b} - {a} (paired bootstrap, same resampled queries):", "",
                  "| Query set | Retrieval | recall@5 | MRR |", "|---|---|---|---|"]
        for key in results[a]:
            if key not in results[b]:
                continue
            qset, mode = key.split("/")
            pa, pb = results[a][key]["_per_query"], results[b][key]["_per_query"]
            cells = []
            for metric in ("recall@5", "mrr"):
                diff = round(results[b][key][metric] - results[a][key][metric], 3)
                lo, hi = bootstrap_ci(pb[metric], pa[metric])
                cells.append(f"{diff:+} [{lo:+}, {hi:+}]")
            lines.append(f"| {qset} | {mode} | {cells[0]} | {cells[1]} |")
        ok, why = wins_on_both(results, a, b)
        lines += ["", f"Decision (hybrid, as in the app; recall@5 and MRR must both be higher on both query sets): "
                      + (f"switch to {b}" if ok else f"keep {a}") + f" ({why})."]
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "retrieval_compare.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with (args.out / "retrieval_compare.csv").open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows)
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
