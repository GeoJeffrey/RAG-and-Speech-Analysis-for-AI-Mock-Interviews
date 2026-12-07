"""Speech timing and pitch features from word timestamps (e.g. Whisper output)."""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Iterable, Sequence

PAUSE_MIN_S = 0.5     # a gap this long between words counts as a pause
LONG_PAUSE_S = 2.0    # a gap this long counts as a long pause


@dataclass
class Word:
    word: str
    start: float
    end: float


@dataclass
class ProsodyReport:
    words: int
    speaking_time_s: float
    wpm: float
    pause_count: int
    long_pause_count: int
    mean_pause_s: float
    longest_pause_s: float
    pitch_variation_st: float | None = None   # std of pitch in semitones; None if no pitch data

    def as_dict(self) -> dict:
        return asdict(self)


def _as_words(items: Iterable[Word | dict]) -> list[Word]:
    out = []
    for item in items:
        if isinstance(item, Word):
            out.append(item)
        else:
            out.append(Word(word=str(item["word"]), start=float(item["start"]), end=float(item["end"])))
    return sorted(out, key=lambda w: w.start)


def pitch_variation_semitones(f0_hz: Sequence[float]) -> float | None:
    """Standard deviation of voiced pitch in semitones. Monotone speech is ~1-2 st,
    lively speech ~3-5 st. Unvoiced frames (0, NaN, negative) are ignored."""
    voiced = [f for f in f0_hz if f and f > 0 and not math.isnan(f)]
    if len(voiced) < 10:
        return None
    ref = sorted(voiced)[len(voiced) // 2]
    st = [12.0 * math.log2(f / ref) for f in voiced]
    mean = sum(st) / len(st)
    return round(math.sqrt(sum((x - mean) ** 2 for x in st) / len(st)), 2)


def analyse_timing(words: Iterable[Word | dict], f0_hz: Sequence[float] | None = None) -> ProsodyReport:
    ws = _as_words(words)
    if not ws:
        return ProsodyReport(0, 0.0, 0.0, 0, 0, 0.0, 0.0, None)

    total = max(ws[-1].end - ws[0].start, 1e-6)
    gaps = [max(0.0, b.start - a.end) for a, b in zip(ws, ws[1:])]
    pauses = [g for g in gaps if g >= PAUSE_MIN_S]
    long_pauses = [g for g in pauses if g >= LONG_PAUSE_S]
    # Pace excludes long pauses (thinking time) so it reflects how fast they talk.
    speaking = max(total - sum(long_pauses), 1e-6)

    return ProsodyReport(
        words=len(ws),
        speaking_time_s=round(total, 2),
        wpm=round(len(ws) / (speaking / 60.0), 1),
        pause_count=len(pauses),
        long_pause_count=len(long_pauses),
        mean_pause_s=round(sum(pauses) / len(pauses), 2) if pauses else 0.0,
        longest_pause_s=round(max(gaps), 2) if gaps else 0.0,
        pitch_variation_st=pitch_variation_semitones(f0_hz) if f0_hz is not None else None,
    )


def pace_label(wpm: float) -> str:
    """Rough guidance for interview speech (conversational English ~120-160 wpm)."""
    if wpm == 0:
        return "no speech"
    if wpm < 100:
        return "slow"
    if wpm <= 170:
        return "good"
    return "fast"
