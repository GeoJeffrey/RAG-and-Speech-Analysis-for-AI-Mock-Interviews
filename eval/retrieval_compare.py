"""Compare embedding models on held-out resume-evidence search.

    finetune/.venv/Scripts/python -m eval.retrieval_compare \
        --model base=sentence-transformers/all-MiniLM-L6-v2 --model tuned=finetune/out/embed-minilm

Queries are JD requirements and interviewer questions; the answer is one
resume line (finetune/data/embed/test.jsonl: the 2 held-out sample profiles;
test_extra.jsonl: generated profiles kept out of training). The corpus is every
evidence line of all those profiles together, so each query has many
distractors. For each model: recall@5 and MRR, dense vectors only and hybrid
with BM25 (the app's reciprocal-rank fusion, core/rag/retrieval.py), on both
query sets. Writes eval/results/retrieval_compare.md and .csv.

The fine-tuned model is switched on in the app only if its recall@5 is higher.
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
os.environ.setdefault("HF_HOME", "D:/Tools/ft-cache/hf")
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
            out[f"{name}/{mode}"] = rank_metrics(ranked, [p["positive"] for p in pairs])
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
             + ", ".join(f"{k} {len(v)}" for k, v in sets.items()) + ". Vector = dense only; hybrid = with BM25 (RRF).",
             "", "| Model | Query set | Retrieval | recall@5 | MRR |", "|---|---|---|---|---|"]
    rows = [["model", "query_set", "retrieval", "recall_at_5", "mrr", "queries"]]
    for label, res in results.items():
        for key, m in res.items():
            qset, mode = key.split("/")
            lines.append(f"| {label} | {qset} | {mode} | {m['recall@5']} | {m['mrr']} |")
            rows.append([label, qset, mode, m["recall@5"], m["mrr"], m["queries"]])
    labels = list(results)
    if len(labels) == 2:
        a, b = labels
        key = "held-out profiles/hybrid"
        if key in results[a] and key in results[b]:
            better = results[b][key]["recall@5"] > results[a][key]["recall@5"]
            lines += ["", f"Decision (recall@5, held-out profiles, hybrid as in the app): "
                          f"{b} {results[b][key]['recall@5']} vs {a} {results[a][key]['recall@5']} -> "
                          + (f"switch to {b}" if better else f"keep {a}")]
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "retrieval_compare.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with (args.out / "retrieval_compare.csv").open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows)
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
