"""Spoken answers: local speech-to-text (faster-whisper) and pitch, shared by
the HTTP audio route and the live WebSocket. Both libraries are optional and
imported lazily; pitch is skipped when librosa is missing."""
from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.speech.streaming import StreamingTranscriber

# A recording whose loudest sample stays below this is silence (about -50 dBFS):
# e.g. a microphone muted in Windows, which still delivers a stream.
SILENT_PEAK = 0.003
DIDNT_CATCH = "I didn't catch that — check your mic and try again."


@dataclass
class SpokenAnswer:
    text: str
    words: list[dict] = field(default_factory=list)   # [{word, start, end}]
    pitch_variation_st: float | None = None
    transcribe_ms: int = 0
    duration_s: float = 0.0
    peak: float = 1.0
    segments: int = 1                 # pieces transcribed while the candidate talked, joined
    real_time_factor: float | None = None
    fell_back: str | None = None      # why a segmented transcript was replaced by one full pass


def heard_nothing(spoken: SpokenAnswer) -> bool:
    """True when there is no usable answer: silent audio, or a transcript of
    fewer than two words or no letters at all. Whisper often "hears" a lone
    "you" or "Thank you." in silence, so one word does not count."""
    if spoken.peak < SILENT_PEAK:
        return True
    words = re.findall(r"[A-Za-z]+", spoken.text)
    return len(words) < 2


def _pitch(path: str) -> float | None:
    try:
        from core.speech.prosody import pitch_variation_semitones
        from core.speech.transcribe import pitch_track

        return pitch_variation_semitones(pitch_track(path))
    except Exception:
        return None   # librosa missing or audio too short: pitch is optional


async def transcribe_answer(path: str, *, stream: "StreamingTranscriber | None" = None,
                            hotwords: str | None = None) -> SpokenAnswer:
    """The final transcript, with word timestamps; pitch is computed in
    parallel so it does not add to the wait before the next question.

    With a `stream` (live interview), most of the answer was already
    transcribed at its pauses and only the tail is left. Without one, the
    whole file is transcribed in one pass. Caption (partial) text is never
    used here: what is scored always comes from the final model."""
    started = time.perf_counter()
    pitch_task = asyncio.ensure_future(asyncio.to_thread(_pitch, path))
    try:
        if stream is not None:
            final = await stream.finish()
            words = [{"word": w.word, "start": w.start, "end": w.end} for w in final.words]
            return SpokenAnswer(text=final.text, words=words, pitch_variation_st=await pitch_task,
                                transcribe_ms=final.final_ms, duration_s=final.duration_s, peak=final.peak,
                                segments=final.segments, real_time_factor=final.real_time_factor,
                                fell_back=final.fell_back)

        from core.speech.transcribe import transcribe   # heavy, optional dependency

        transcript = await asyncio.to_thread(transcribe, path, "en", hotwords)
    except BaseException:
        pitch_task.cancel()
        raise
    transcribe_ms = int((time.perf_counter() - started) * 1000)
    words = [{"word": w.word, "start": w.start, "end": w.end} for w in transcript.words]
    return SpokenAnswer(text=transcript.text, words=words, pitch_variation_st=await pitch_task,
                        transcribe_ms=transcribe_ms, duration_s=transcript.duration_s,
                        peak=getattr(transcript, "peak", 1.0),
                        real_time_factor=round(transcribe_ms / 1000 / transcript.duration_s, 3)
                        if transcript.duration_s else None)


async def session_hotwords(db, session) -> str | None:
    """Hotwords for faster-whisper from this interview's resume and JD."""
    from core.speech.vocabulary import build_hotwords, hotword_string

    from ..models import Document

    resume = await db.get(Document, session.resume_id) if session.resume_id else None
    jd = await db.get(Document, session.jd_id) if session.jd_id else None
    return hotword_string(build_hotwords(resume.markdown if resume else None, jd.markdown if jd else None))
