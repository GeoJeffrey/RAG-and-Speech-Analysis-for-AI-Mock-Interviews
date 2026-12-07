"""Context-aware filler and hedge detection.

The old version counted every "like", "so" and "right" as a filler, so
"I like Python" was penalised. Here ambiguous words count only in the
positions where they act as fillers. Pure fillers (um, uh) always count.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import asdict, dataclass

# Always fillers, mapped to one reporting key each.
_PURE_KEY = {
    "um": "um", "umm": "um", "uhm": "um", "erm": "um",
    "uh": "uh", "uhh": "uh", "er": "uh",
    "hmm": "hmm", "mm": "hmm",
}
PURE_FILLERS = set(_PURE_KEY)

# Softeners that weaken a claim. Reported separately from fillers.
HEDGES = ("basically", "actually", "literally", "honestly", "kind of", "sort of", "i guess", "i think maybe")

# "like" is NOT a filler after these words ("I like", "would like", "looks like").
_LIKE_KEEP_BEFORE = {
    "i", "you", "we", "they", "he", "she", "would", "really", "don't", "dont", "didn't", "didnt",
    "do", "does", "did", "look", "looks", "looked", "feel", "feels", "felt", "seem", "seems",
    "sound", "sounds", "something", "anything", "nothing", "things", "much", "more", "just",
    "exactly", "also", "to", "not", "most", "liked", "what", "is", "was",
}
# "you know" is NOT a filler before these words ("you know how to", "you know the answer").
_YOU_KNOW_KEEP_AFTER = {
    "how", "what", "that", "where", "when", "why", "who", "the", "a", "an", "about", "it", "him",
    "her", "them", "this", "if", "whether", "which",
}
# Words that make a following "like" quotative or filler ("was like", "it's like,").
_LIKE_FILLER_BEFORE = {"um", "uh", "and", "but", "so", "it's", "its"}

_TOKEN = re.compile(r"[a-z']+|[.,!?;:]")


@dataclass
class FillerReport:
    found: dict[str, int]
    hedges: dict[str, int]
    total_fillers: int
    total_hedges: int
    total_words: int
    filler_rate_pct: float
    fluency_score: float

    def as_dict(self) -> dict:
        return asdict(self)


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.lower().replace("’", "'"))


def _is_punct(tok: str | None) -> bool:
    return tok is not None and tok in ".,!?;:"


def _sentence_start(tokens: list[str], i: int) -> bool:
    if i == 0 or tokens[i - 1] in ".!?;:":
        return True
    # "Um, so, ..." still starts the sentence.
    return tokens[i - 1] == "," and i >= 2 and tokens[i - 2] in PURE_FILLERS and _sentence_start(tokens, i - 2)


def detect_fillers(text: str, *, decay_pct: float = 12.0) -> FillerReport:
    """Count fillers and hedges.

    fluency_score = 100 * exp(-filler_rate_pct / decay_pct): about 85 at a 2%
    filler rate, 66 at 5%, 43 at 10%. Smooth, never negative, never saturates early.
    """
    tokens = _tokens(text or "")
    words = [t for t in tokens if not _is_punct(t)]
    found: Counter[str] = Counter()
    hedges: Counter[str] = Counter()

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        prev = tokens[i - 1] if i > 0 else None
        nxt = tokens[i + 1] if i + 1 < len(tokens) else None

        if tok in PURE_FILLERS:
            found[_PURE_KEY[tok]] += 1
        elif tok == "like":
            filler = (
                _is_punct(nxt) and nxt == ","            # "like, ..."
                or _sentence_start(tokens, i) and nxt == ","
                or prev == ","                             # "..., like ..."
                or prev in _LIKE_FILLER_BEFORE
                or nxt in PURE_FILLERS
            )
            if filler and prev not in _LIKE_KEEP_BEFORE:
                found["like"] += 1
        elif tok == "you" and nxt == "know":
            after = tokens[i + 2] if i + 2 < len(tokens) else None
            if after is None or _is_punct(after) or after not in _YOU_KNOW_KEEP_AFTER:
                found["you know"] += 1
            i += 2
            continue
        elif tok == "i" and nxt == "mean":
            after = tokens[i + 2] if i + 2 < len(tokens) else None
            if after is None or _is_punct(after):
                found["i mean"] += 1
            i += 2
            continue
        elif tok in ("so", "okay", "ok", "well") and _sentence_start(tokens, i) and (nxt == "," or nxt in PURE_FILLERS):
            found[tok if tok != "ok" else "okay"] += 1
        elif tok == "right" and nxt == "?" or tok == "right" and prev == "," and _is_punct(nxt):
            found["right?"] += 1

        i += 1

    joined = " " + " ".join(words) + " "
    for hedge in HEDGES:
        n = joined.count(f" {hedge} ")
        if n:
            hedges[hedge] = n

    found = Counter({k: v for k, v in found.items() if v > 0})
    total_fillers = sum(found.values())
    total_words = len(words)
    rate = round(100.0 * total_fillers / total_words, 2) if total_words else 0.0
    fluency = round(100.0 * math.exp(-rate / decay_pct), 1)
    return FillerReport(
        found=dict(found.most_common()),
        hedges=dict(hedges.most_common()),
        total_fillers=total_fillers,
        total_hedges=sum(hedges.values()),
        total_words=total_words,
        filler_rate_pct=rate,
        fluency_score=fluency,
    )
