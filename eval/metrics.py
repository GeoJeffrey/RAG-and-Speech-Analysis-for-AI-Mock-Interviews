"""Agreement metrics for comparing AI scores with human ratings (RQ2).

Implemented with numpy only, so results are easy to audit in the thesis.
"""
from __future__ import annotations

import math
from typing import Sequence

import numpy as np


def quadratic_weighted_kappa(a: Sequence[int], b: Sequence[int], min_rating: int = 1, max_rating: int = 5) -> float:
    """Cohen's kappa with quadratic weights; the standard metric for ordinal
    essay/answer scoring. 1 = perfect agreement, 0 = chance level."""
    a = np.asarray(np.rint(a), dtype=int)
    b = np.asarray(np.rint(b), dtype=int)
    if len(a) != len(b) or len(a) == 0:
        raise ValueError("need two equal-length, non-empty rating lists")
    n = max_rating - min_rating + 1
    observed = np.zeros((n, n))
    for x, y in zip(a - min_rating, b - min_rating):
        observed[x, y] += 1
    hist_a, hist_b = observed.sum(axis=1), observed.sum(axis=0)
    expected = np.outer(hist_a, hist_b) / len(a)
    idx = np.arange(n)
    weights = (idx[:, None] - idx[None, :]) ** 2 / (n - 1) ** 2
    denom = (weights * expected).sum()
    return float(1.0 - (weights * observed).sum() / denom) if denom else 1.0


def _ranks(x: np.ndarray) -> np.ndarray:
    order = x.argsort(kind="mergesort")
    ranks = np.empty(len(x))
    sorted_x = x[order]
    i = 0
    while i < len(x):
        j = i
        while j + 1 < len(x) and sorted_x[j + 1] == sorted_x[i]:
            j += 1
        ranks[order[i : j + 1]] = (i + j) / 2.0 + 1.0   # average rank for ties
        i = j + 1
    return ranks


def pearson(a: Sequence[float], b: Sequence[float]) -> float:
    x, y = np.asarray(a, float), np.asarray(b, float)
    if x.std() == 0 or y.std() == 0:
        return float("nan")
    return float(np.corrcoef(x, y)[0, 1])


def spearman(a: Sequence[float], b: Sequence[float]) -> float:
    return pearson(_ranks(np.asarray(a, float)), _ranks(np.asarray(b, float)))


def mae(a: Sequence[float], b: Sequence[float]) -> float:
    return float(np.mean(np.abs(np.asarray(a, float) - np.asarray(b, float))))


def bootstrap_ci(a: Sequence[float], b: Sequence[float], metric, n: int = 1000, seed: int = 0,
                 alpha: float = 0.05) -> tuple[float, float]:
    """Percentile bootstrap confidence interval for any paired metric."""
    rng = np.random.default_rng(seed)
    a, b = np.asarray(a), np.asarray(b)
    stats = []
    for _ in range(n):
        idx = rng.integers(0, len(a), len(a))
        value = metric(a[idx], b[idx])
        if not math.isnan(value):
            stats.append(value)
    if not stats:
        return (float("nan"), float("nan"))
    return (float(np.quantile(stats, alpha / 2)), float(np.quantile(stats, 1 - alpha / 2)))


def agreement_report(ai: Sequence[float], human: Sequence[float]) -> dict[str, float]:
    lo, hi = bootstrap_ci(ai, human, quadratic_weighted_kappa)
    return {
        "n": len(ai),
        "qwk": round(quadratic_weighted_kappa(ai, human), 3),
        "qwk_ci_low": round(lo, 3),
        "qwk_ci_high": round(hi, 3),
        "spearman": round(spearman(ai, human), 3),
        "pearson": round(pearson(ai, human), 3),
        "mae": round(mae(ai, human), 3),
    }
