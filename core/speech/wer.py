"""Word error rate, with the light normalisation usual for speech evaluation:
lower case, punctuation removed, "5,000" read as 5000 and "40%" as "40
percent", and filler spellings merged ("umm" = "um"). Numbers are not turned
into words: write them as digits in hand-corrected transcripts, as Whisper does."""
from __future__ import annotations

import re

_WORD = re.compile(r"[a-z0-9]+(?:['’][a-z]+)?")
_FILLER_SPELLING = {"umm": "um", "uhm": "um", "erm": "um", "uhh": "uh", "er": "uh", "hmm": "hmm", "mm": "hmm"}


def normalise(text: str) -> list[str]:
    text = (text or "").lower().replace("-", " ")
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text)          # 5,000 -> 5000
    text = text.replace("%", " percent")
    return [_FILLER_SPELLING.get(w, w) for w in (w.replace("’", "'") for w in _WORD.findall(text))]


def edit_distance(ref: list[str], hyp: list[str]) -> int:
    """Levenshtein distance over words (substitutions, insertions, deletions)."""
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i] + [0] * len(hyp)
        for j, h in enumerate(hyp, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h))
        prev = cur
    return prev[-1]


def word_error_rate(reference: str, hypothesis: str) -> float:
    ref, hyp = normalise(reference), normalise(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    return edit_distance(ref, hyp) / len(ref)
