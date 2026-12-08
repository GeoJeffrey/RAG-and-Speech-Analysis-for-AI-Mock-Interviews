"""How well does the voice emotion estimate agree with human raters?

Input: a CSV with one row per answer recording and at least these columns
  audio              path to the recording (webm, wav, mp3...)
  rater_indicator    calm | nervous | confident, as a human rater heard it
and optionally
  rater_emotion      one of angry calm disgust fearful happy neutral sad surprised

    python -m eval.emotion_check --ratings eval/ratings/emotion.csv [--out eval/results/emotion_check.md]

Runs the model on each recording (CPU, core/speech/emotion.py), then prints the
agreement: accuracy, Cohen's kappa, the confusion matrix, and the accuracy of
always guessing the raters' most common label (the baseline to beat).
Rows whose audio is missing are skipped and counted. No ratings file is
included: the estimate is not validated until someone provides one.
"""
from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from pathlib import Path
from typing import Callable

INDICATORS = ("calm", "nervous", "confident")


def cohen_kappa(a: list[str], b: list[str]) -> float:
    n = len(a)
    if n == 0:
        return float("nan")
    observed = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    expected = sum(ca[k] * cb[k] for k in set(a) | set(b)) / (n * n)
    return 1.0 if expected == 1 else (observed - expected) / (1 - expected)


def confusion(truth: list[str], pred: list[str], labels: tuple[str, ...]) -> list[list[int]]:
    idx = {k: i for i, k in enumerate(labels)}
    m = [[0] * len(labels) for _ in labels]
    for t, p in zip(truth, pred):
        if t in idx and p in idx:
            m[idx[t]][idx[p]] += 1
    return m


def agreement(truth: list[str], pred: list[str], labels: tuple[str, ...] = INDICATORS) -> dict:
    n = len(truth)
    majority = Counter(truth).most_common(1)[0][1] / n if n else float("nan")
    return {"n": n, "accuracy": sum(t == p for t, p in zip(truth, pred)) / n if n else float("nan"),
            "kappa": cohen_kappa(truth, pred), "majority_baseline": majority,
            "confusion": confusion(truth, pred, labels), "labels": labels}


def report(ind: dict, emo: dict | None, skipped: int) -> str:
    lines = ["# Voice emotion estimate vs human raters", "",
             f"Answers compared: {ind['n']} (skipped, audio missing or too short: {skipped}).", "",
             "| Measure | Indicator (calm / nervous / confident) |" + (" Emotion (8 classes) |" if emo else ""),
             "|---|---|" + ("---|" if emo else "")]
    for key, name in (("accuracy", "Accuracy"), ("kappa", "Cohen's kappa"), ("majority_baseline", "Always the most common label")):
        lines.append(f"| {name} | {ind[key]:.2f} |" + (f" {emo[key]:.2f} |" if emo else ""))
    lines += ["", "Confusion matrix, indicator (rows: raters, columns: model):", "",
              "| | " + " | ".join(ind["labels"]) + " |", "|---|" + "---|" * len(ind["labels"])]
    for label, row in zip(ind["labels"], ind["confusion"]):
        lines.append(f"| {label} | " + " | ".join(str(x) for x in row) + " |")
    lines += ["", "Kappa near 0 means no better than chance. The estimate is shown on reports only as an "
              "experimental signal, never as a score (docs/VOICE_EMOTION.md)."]
    return "\n".join(lines) + "\n"


def run(rows: list[dict], estimate: Callable[[str], object | None]) -> tuple[dict, dict | None, int]:
    truth_i, pred_i, truth_e, pred_e = [], [], [], []
    skipped = 0
    for row in rows:
        path = (row.get("audio") or "").strip()
        rater = (row.get("rater_indicator") or "").strip().lower()
        if not path or not Path(path).exists() or rater not in INDICATORS:
            skipped += 1
            continue
        est = estimate(path)
        if est is None:
            skipped += 1
            continue
        truth_i.append(rater)
        pred_i.append(est.indicator)
        if (row.get("rater_emotion") or "").strip():
            truth_e.append(row["rater_emotion"].strip().lower())
            pred_e.append(est.label)
    from core.speech.emotion import NAMES

    emo = agreement(truth_e, pred_e, tuple(NAMES.values())) if truth_e else None
    return agreement(truth_i, pred_i), emo, skipped


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ratings", required=True, help="CSV with audio, rater_indicator[, rater_emotion]")
    ap.add_argument("--out", help="also write the report here (markdown)")
    args = ap.parse_args(argv)
    with open(args.ratings, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    from core.speech.emotion import estimate_file

    ind, emo, skipped = run(rows, estimate_file)
    if ind["n"] == 0:
        print(f"No usable rows ({skipped} skipped): check the audio paths and rater_indicator values.")
        return 1
    text = report(ind, emo, skipped)
    print(text)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
