"""Local speech-to-text with faster-whisper, plus pitch extraction.

Both heavy libraries are imported lazily, so the rest of the app runs without
them. Defaults suit a 6 GB laptop GPU: the `small` model on CPU with int8,
leaving the GPU for the chat model. Set WHISPER_DEVICE=cuda to use the GPU.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache

from .prosody import Word


@dataclass
class Transcript:
    text: str
    words: list[Word]
    language: str | None
    duration_s: float


@lru_cache(maxsize=1)
def _model():
    from faster_whisper import WhisperModel  # type: ignore[import-not-found]

    return WhisperModel(
        os.getenv("WHISPER_MODEL", "small"),
        device=os.getenv("WHISPER_DEVICE", "cpu"),
        compute_type=os.getenv("WHISPER_COMPUTE", "int8"),
    )


def transcribe(audio_path: str, language: str | None = "en") -> Transcript:
    segments, info = _model().transcribe(
        audio_path,
        language=language,
        word_timestamps=True,
        vad_filter=True,
        # Whisper tends to drop "um"/"uh"; this prompt nudges it to keep them,
        # because filler counts depend on them.
        initial_prompt="Umm, so, uh, I think, like, you know, the answer is...",
    )
    words: list[Word] = []
    texts: list[str] = []
    for seg in segments:
        texts.append(seg.text.strip())
        for w in seg.words or []:
            words.append(Word(word=w.word.strip(), start=float(w.start), end=float(w.end)))
    return Transcript(
        text=" ".join(texts).strip(),
        words=words,
        language=getattr(info, "language", None),
        duration_s=float(getattr(info, "duration", 0.0) or 0.0),
    )


def pitch_track(audio_path: str) -> list[float]:
    """Fundamental frequency per frame (Hz, 0 when unvoiced) using librosa pyin."""
    import librosa  # type: ignore[import-not-found]
    import numpy as np

    y, sr = librosa.load(audio_path, sr=16000, mono=True)
    f0, _, _ = librosa.pyin(y, fmin=65, fmax=400, sr=sr)
    return [0.0 if np.isnan(v) else float(v) for v in f0]
