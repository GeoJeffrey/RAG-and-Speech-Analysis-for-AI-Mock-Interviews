"""Spoken answers: local speech-to-text (faster-whisper) and pitch, shared by
the HTTP audio route and the live WebSocket. Both libraries are optional and
imported lazily; pitch is skipped when librosa is missing."""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field


@dataclass
class SpokenAnswer:
    text: str
    words: list[dict] = field(default_factory=list)   # [{word, start, end}]
    pitch_variation_st: float | None = None
    transcribe_ms: int = 0


def _pitch(path: str) -> float | None:
    try:
        from core.speech.prosody import pitch_variation_semitones
        from core.speech.transcribe import pitch_track

        return pitch_variation_semitones(pitch_track(path))
    except Exception:
        return None   # librosa missing or audio too short: pitch is optional


async def transcribe_answer(path: str) -> SpokenAnswer:
    """Transcribe with word timestamps; pitch is computed in parallel so it
    does not add to the wait before the next question."""
    from core.speech.transcribe import transcribe   # heavy, optional dependency

    started = time.perf_counter()
    pitch_task = asyncio.ensure_future(asyncio.to_thread(_pitch, path))
    transcript = await asyncio.to_thread(transcribe, path)
    transcribe_ms = int((time.perf_counter() - started) * 1000)
    words = [{"word": w.word, "start": w.start, "end": w.end} for w in transcript.words]
    return SpokenAnswer(text=transcript.text, words=words, pitch_variation_st=await pitch_task,
                        transcribe_ms=transcribe_ms)
