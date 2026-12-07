"""A fake Whisper for the streaming tests (core/speech/streaming.py).

Audio is written as text, one character per 0.1 s: "." is silence and any
other character is speech. The fake decoder turns it into 16 kHz samples, the
fake VAD finds the non-silent runs, and the fake models "hear" the words of a
script whose middle falls inside the audio they are given."""
from __future__ import annotations

import threading

import numpy as np

from core.speech.prosody import Word
from core.speech.streaming import SAMPLE_RATE, AsrResult

UNIT = SAMPLE_RATE // 10   # samples per character


def speech_regions(pattern: str) -> list[tuple[float, float]]:
    regions, start = [], None
    for i, ch in enumerate(pattern + "."):
        if ch != "." and start is None:
            start = i
        elif ch == "." and start is not None:
            regions.append((start / 10, i / 10))
            start = None
    return regions


def script_for(pattern: str, words: list[str]) -> list[Word]:
    """Spread `words` evenly over the speech in `pattern`."""
    slots = [(a + k * 0.3, a + k * 0.3 + 0.25) for a, b in speech_regions(pattern)
             for k in range(int((b - a) / 0.3))]
    assert len(slots) >= len(words), "pattern too short for the words"
    return [Word(w, round(s, 2), round(e, 2)) for w, (s, e) in zip(words, slots)]


class FakeEngine:
    def __init__(self, script: list[Word], *, partial_words: dict[int, list[str]] | None = None,
                 ignore_offset: bool = False, fail_final: bool = False) -> None:
        self.script = script
        self.partial_words = partial_words or {}   # pass number -> words to "hear" instead
        self.ignore_offset = ignore_offset          # a broken model that forgets the offset
        self.fail_final = fail_final
        self.final_calls: list[tuple[float, float]] = []   # (offset, seconds) of each final pass
        self.partial_calls = 0
        self.partial_gate: threading.Event | None = None   # set to hold partial passes

    def decode(self, data: bytes) -> np.ndarray:
        levels = np.array([0.0 if b == ord(".") else 0.5 for b in data], dtype=np.float32)
        return np.repeat(levels, UNIT)

    def vad(self, audio: np.ndarray) -> list[tuple[float, float]]:
        pattern = "".join("." if audio[i] == 0 else "x" for i in range(0, len(audio), UNIT))
        return speech_regions(pattern)

    def _heard(self, audio: np.ndarray, offset_s: float) -> list[Word]:
        end = offset_s + len(audio) / SAMPLE_RATE
        heard = [w for w in self.script if offset_s <= (w.start + w.end) / 2 < end]
        if self.ignore_offset:
            heard = [Word(w.word, w.start - offset_s, w.end - offset_s) for w in heard]
        return heard

    def final(self, audio: np.ndarray, offset_s: float, hotwords: str | None) -> AsrResult:
        self.final_calls.append((offset_s, len(audio) / SAMPLE_RATE))
        if self.fail_final and offset_s > 0:
            raise RuntimeError("model crashed")
        words = self._heard(audio, offset_s)
        return AsrResult(" ".join(w.word for w in words), words)

    def partial(self, audio: np.ndarray, offset_s: float, hotwords: str | None) -> AsrResult:
        if self.partial_gate is not None:
            self.partial_gate.wait(5)
        self.partial_calls += 1
        words = self._heard(audio, offset_s)
        if self.partial_calls in self.partial_words:   # this pass mishears the last words
            replacement = self.partial_words[self.partial_calls]
            words = words[:len(words) - len(replacement)] + [
                Word(r, w.start, w.end) for r, w in zip(replacement, words[-len(replacement):])]
        return AsrResult(" ".join(w.word for w in words), words)
