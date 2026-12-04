"""Hybrid retrieval: BM25 keyword search + embedding similarity, fused with
Reciprocal Rank Fusion (RRF).

In production the vector half runs inside Postgres (pgvector) and the keyword
half uses Postgres full-text search; `rrf_fuse` combines them. `HybridIndex`
does both in memory and is used for tests, the eval harness and small corpora
such as the question bank.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Generic, Hashable, Sequence, TypeVar

import numpy as np

K = TypeVar("K", bound=Hashable)

_WORD = re.compile(r"[a-z0-9+#.]+")
_STOP = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "have", "in", "is", "it",
    "of", "on", "or", "that", "the", "to", "was", "were", "will", "with", "you", "your", "we", "our",
    "i", "me", "my", "this", "these", "those", "their", "they", "them", "can", "should", "would",
}


def tokenize(text: str) -> list[str]:
    return [t.strip(".") for t in _WORD.findall(text.lower()) if t.strip(".") and t not in _STOP]


class BM25:
    def __init__(self, docs: Sequence[str], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1, self.b = k1, b
        self.docs = [tokenize(d) for d in docs]
        self.lengths = [len(d) for d in self.docs]
        self.avgdl = (sum(self.lengths) / len(self.lengths)) if self.docs else 0.0
        self.tf = [Counter(d) for d in self.docs]
        df: Counter[str] = Counter()
        for d in self.docs:
            df.update(set(d))
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query: str) -> list[float]:
        q = tokenize(query)
        out = []
        for tf, dl in zip(self.tf, self.lengths):
            s = 0.0
            for term in q:
                f = tf.get(term)
                if not f:
                    continue
                denom = f + self.k1 * (1 - self.b + self.b * dl / (self.avgdl or 1))
                s += self.idf.get(term, 0.0) * f * (self.k1 + 1) / denom
            out.append(s)
        return out


def cosine_scores(query: Sequence[float], matrix: np.ndarray) -> np.ndarray:
    if matrix.size == 0:
        return np.zeros(0)
    q = np.asarray(query, dtype=np.float32)
    qn = q / (np.linalg.norm(q) or 1.0)
    norms = np.linalg.norm(matrix, axis=1)
    norms[norms == 0] = 1.0
    return (matrix @ qn) / norms


def rrf_fuse(rankings: Sequence[Sequence[K]], k: int = 60, weights: Sequence[float] | None = None) -> list[tuple[K, float]]:
    """Reciprocal Rank Fusion: score(d) = sum_i w_i / (k + rank_i(d))."""
    weights = weights or [1.0] * len(rankings)
    scores: dict[K, float] = {}
    for ranking, w in zip(rankings, weights):
        for rank, key in enumerate(ranking, start=1):
            scores[key] = scores.get(key, 0.0) + w / (k + rank)
    return sorted(scores.items(), key=lambda kv: kv[1], reverse=True)


@dataclass
class Hit(Generic[K]):
    key: K
    score: float
    text: str


@dataclass
class HybridIndex(Generic[K]):
    """In-memory hybrid index. `mode` lets experiments compare
    'bm25', 'vector' and 'hybrid' retrieval on the same data."""

    keys: list[K] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)
    vectors: np.ndarray | None = None
    _bm25: BM25 | None = None

    def add(self, keys: Sequence[K], texts: Sequence[str], vectors: Sequence[Sequence[float]] | None = None) -> None:
        self.keys.extend(keys)
        self.texts.extend(texts)
        if vectors is not None:
            arr = np.asarray(vectors, dtype=np.float32)
            self.vectors = arr if self.vectors is None else np.vstack([self.vectors, arr])
        self._bm25 = BM25(self.texts)

    def search(
        self,
        query: str,
        query_vector: Sequence[float] | None = None,
        *,
        k: int = 5,
        mode: str = "hybrid",
        candidates: int = 30,
    ) -> list[Hit[K]]:
        if not self.keys:
            return []
        rankings: list[list[int]] = []
        if mode in ("bm25", "hybrid") and self._bm25 is not None:
            s = self._bm25.scores(query)
            order = [i for i in np.argsort(s)[::-1][:candidates] if s[i] > 0]
            rankings.append(order)
        if mode in ("vector", "hybrid") and query_vector is not None and self.vectors is not None:
            s = cosine_scores(query_vector, self.vectors)
            rankings.append(list(np.argsort(s)[::-1][:candidates]))
        if not rankings:
            return []
        fused = rrf_fuse(rankings)[:k]
        return [Hit(key=self.keys[i], score=round(score, 6), text=self.texts[i]) for i, score in fused]
