"""Live transcription of an answer while it is being spoken.

The pattern of live-captioning tools (a small model for captions, a larger
model for the transcript, VAD to find pauses), without depending on them:

- Pauses. Every tick, the audio received so far is decoded and Silero VAD
  looks for pauses. Each finished piece of speech is transcribed by the final
  model in a background thread while the candidate keeps talking. When the
  answer ends only the tail is left to transcribe, and the pieces are joined
  with their word times shifted to the answer's clock. If the join looks
  wrong in any way, one pass over the whole recording is used instead.
- Captions. The partial model transcribes the recent audio every second or
  so. A word becomes stable when two passes in a row agree on it, and stable
  text is only ever appended to. One partial runs at a time, and a tick whose
  previous partial is still running is skipped. Partials are never scored.

Everything heavy sits behind `Engine`, so tests run with a fake Whisper.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Protocol

import numpy as np

from .prosody import Word
from .wer import word_error_rate

log = logging.getLogger(__name__)

SAMPLE_RATE = 16_000

# One thread each: the final model works through segments in order, and only
# one partial pass runs at a time across the whole server.
FINAL_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="whisper-final")
PARTIAL_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="whisper-partial")
_PARTIAL_BUSY = threading.Lock()


@dataclass
class AsrResult:
    text: str
    words: list[Word]


class Engine(Protocol):
    def decode(self, data: bytes) -> np.ndarray: ...                       # 16 kHz mono float32
    def vad(self, audio: np.ndarray) -> list[tuple[float, float]]: ...     # speech regions in seconds
    def final(self, audio: np.ndarray, offset_s: float, hotwords: str | None) -> AsrResult: ...
    def partial(self, audio: np.ndarray, offset_s: float, hotwords: str | None) -> AsrResult: ...


# ── stable / tentative words ──────────────────────────────────────────────────
def _norm(word: str) -> str:
    return re.sub(r"[^\w']", "", word.lower())


class AgreementTracker:
    """Local agreement between consecutive partial passes: the longest common
    prefix of two passes (after the words already committed) is committed.
    Committed words are never changed or removed."""

    def __init__(self) -> None:
        self.committed: list[Word] = []
        self._previous: list[Word] = []

    @property
    def committed_end(self) -> float:
        return self.committed[-1].end if self.committed else 0.0

    def _after_committed(self, words: list[Word]) -> list[Word]:
        end = self.committed_end
        fresh = [w for w in words if (w.start + w.end) / 2 > end]
        # Times jitter between passes; drop a repeat of the last committed words.
        tail = [_norm(w.word) for w in self.committed[-5:]]
        for n in range(min(len(tail), len(fresh)), 0, -1):
            if [_norm(w.word) for w in fresh[:n]] == tail[-n:]:
                return fresh[n:]
        return fresh

    def update(self, hypothesis: list[Word]) -> tuple[list[Word], list[Word]]:
        """Feed one partial pass. Returns (newly stable words, tentative words)."""
        current = self._after_committed(hypothesis)
        previous = self._after_committed(self._previous)
        agreed = 0
        while (agreed < len(current) and agreed < len(previous)
               and _norm(current[agreed].word) == _norm(previous[agreed].word) and _norm(current[agreed].word)):
            agreed += 1
        newly = current[:agreed]
        self.committed.extend(newly)
        self._previous = hypothesis
        return newly, current[agreed:]

    def settle_before(self, time_s: float) -> list[Word]:
        """Make the latest guesses that end before `time_s` stable as they are:
        they are about to fall out of the caption window and will not be heard
        again. Returns the words that became stable."""
        settled = [w for w in self._after_committed(self._previous) if w.end <= time_s]
        self.committed.extend(settled)
        return settled

    @property
    def stable_text(self) -> str:
        return " ".join(w.word for w in self.committed)


# ── cutting at pauses ─────────────────────────────────────────────────────────
class PauseSegmenter:
    """Chooses cut points in pauses. VAD reports speech regions with gaps of at
    least its minimum silence; a cut goes in the middle of a gap, once the
    piece before it is long enough to transcribe well."""

    def __init__(self, *, min_segment_s: float = 3.0, trailing_pause_s: float = 0.6,
                 guard_s: float = 0.3) -> None:
        self.min_segment_s, self.trailing_pause_s, self.guard_s = min_segment_s, trailing_pause_s, guard_s
        self.cuts: list[float] = [0.0]

    @property
    def last_cut(self) -> float:
        return self.cuts[-1]

    def update(self, regions: list[tuple[float, float]], audio_end_s: float) -> list[float]:
        """`regions`: speech after the last cut, in seconds on the answer's clock.
        Returns the new cut points (each also appended to `self.cuts`)."""
        new: list[float] = []
        regions = [r for r in regions if r[1] > self.last_cut]
        for (_, end), (start, _) in zip(regions, regions[1:]):
            cut = (end + start) / 2
            if cut - self.last_cut >= self.min_segment_s:
                self.cuts.append(cut)
                new.append(cut)
        if regions:   # the candidate has paused at the end of what arrived so far
            end = regions[-1][1]
            cut = end + self.trailing_pause_s / 2
            if (audio_end_s - end >= self.trailing_pause_s + self.guard_s and cut > self.last_cut
                    and cut - self.last_cut >= self.min_segment_s):
                self.cuts.append(cut)
                new.append(cut)
        return new


# ── the transcriber ───────────────────────────────────────────────────────────
@dataclass
class _Segment:
    start: float
    end: float
    future: "Future[AsrResult]"
    speech_s: float
    fingerprint: tuple[int, float]


@dataclass
class FinalTranscript:
    text: str
    words: list[Word]
    duration_s: float
    peak: float
    segments: int                  # pieces joined (1 when a single pass was used)
    final_ms: int                  # from answer_end to the final transcript
    asr_s: float                   # model time spent on this answer, all passes
    fell_back: str | None = None   # why the join was replaced by a full pass
    tail_s: float = 0.0            # audio left to transcribe when the answer ended

    @property
    def real_time_factor(self) -> float:
        return round(self.asr_s / self.duration_s, 3) if self.duration_s else 0.0


def _fingerprint(audio: np.ndarray) -> tuple[int, float]:
    return len(audio), float(np.abs(audio).sum()) if len(audio) else 0.0


def _same_audio(a: tuple[int, float], b: tuple[int, float]) -> bool:
    return a[0] == b[0] and abs(a[1] - b[1]) <= 1e-3 * max(1.0, abs(a[1]))


PartialCallback = Callable[[str, str], Awaitable[None]]


@dataclass
class StreamingTranscriber:
    engine: Engine
    hotwords: str | None = None
    on_partial: PartialCallback | None = None
    partials: bool = True
    partial_every_s: float = 1.2
    # Caption passes read at most this much recent audio: every pass costs more the longer it is,
    # and it competes with the final model for the CPU.
    max_partial_window_s: float = 12.0
    verify: bool = field(default_factory=lambda: os.getenv("WHISPER_VERIFY_SEGMENTS", "") == "1")
    # Each piece costs a fixed ~2 s on a laptop CPU (Whisper pads every input to 30 s), so pieces are
    # not cut too short: on the development laptop 6 s pieces left 2.8 s after a 32 s answer, 3 s
    # pieces 4.0 s (docs/SPEECH_EVAL.md).
    min_segment_s: float = field(default_factory=lambda: float(os.getenv("WHISPER_MIN_SEGMENT_S", "6")))
    final_pool: ThreadPoolExecutor = FINAL_POOL
    partial_pool: ThreadPoolExecutor = PARTIAL_POOL
    clock: Callable[[], float] = time.perf_counter

    def __post_init__(self) -> None:
        self.buffer = bytearray()
        self.audio = np.zeros(0, dtype=np.float32)
        self.segmenter = PauseSegmenter(min_segment_s=self.min_segment_s)
        self.tracker = AgreementTracker()
        self._segments: list[_Segment] = []
        self._decoded_bytes = 0
        self._partial_task: asyncio.Task | None = None
        self._last_partial_at = -1e9
        self._last_sent: tuple[str, str] | None = None
        self._lock = asyncio.Lock()
        self._asr_s = 0.0
        self.closed = False
        self.partials_skipped = 0

    # ── input ──
    def feed(self, data: bytes) -> None:
        self.buffer.extend(data)

    def _timed(self, fn: Callable[..., AsrResult]) -> Callable[..., AsrResult]:
        def run(*args) -> AsrResult:
            t0 = time.perf_counter()
            try:
                return fn(*args)
            finally:
                self._asr_s += time.perf_counter() - t0
        return run

    # ── while the candidate talks ──
    async def step(self) -> None:
        """Decode what has arrived, start transcribing finished pieces, and
        start a caption pass if none is running. Call about once a second."""
        async with self._lock:
            if self.closed or len(self.buffer) == self._decoded_bytes:
                return
            self._decoded_bytes = len(self.buffer)
            self.audio = await asyncio.to_thread(self.engine.decode, bytes(self.buffer))
            if self.closed:
                return
            await self._cut_segments(self.audio)
            self._maybe_partial(self.audio)

    async def _cut_segments(self, audio: np.ndarray) -> None:
        start = self.segmenter.last_cut
        rest = audio[int(start * SAMPLE_RATE):]
        if len(rest) < SAMPLE_RATE:   # under a second since the last cut
            return
        regions = [(start + a, start + b) for a, b in await asyncio.to_thread(self.engine.vad, rest)]
        for cut in self.segmenter.update(regions, len(audio) / SAMPLE_RATE):
            self._submit(audio, start, cut, regions)
            start = cut

    def _submit(self, audio: np.ndarray, start: float, end: float, regions: list[tuple[float, float]]) -> None:
        piece = audio[int(start * SAMPLE_RATE):int(end * SAMPLE_RATE)]
        speech = sum(max(0.0, min(b, end) - max(a, start)) for a, b in regions)
        future = self.final_pool.submit(self._timed(self.engine.final), piece, start, self.hotwords)
        self._segments.append(_Segment(start, end, future, speech,
                                       _fingerprint(audio[:int(end * SAMPLE_RATE)])))

    def _maybe_partial(self, audio: np.ndarray) -> None:
        if not (self.partials and self.on_partial):
            return
        now = self.clock()
        if now - self._last_partial_at < self.partial_every_s:
            return
        if (self._partial_task and not self._partial_task.done()) or _PARTIAL_BUSY.locked():
            self.partials_skipped += 1   # the previous caption pass is still running
            return
        self._last_partial_at = now
        self._partial_task = asyncio.create_task(self._partial(audio))

    def _partial_anchor(self, audio_end_s: float) -> float:
        """Where the caption pass starts: the latest cut that the stable words
        already cover, so passes stay short however long the answer gets."""
        oldest = audio_end_s - self.max_partial_window_s
        if oldest > self.tracker.committed_end:
            self.tracker.settle_before(oldest)   # words leaving the window stay as last heard
        covered = self.tracker.committed_end
        anchor = max((c for c in self.segmenter.cuts if c <= covered), default=0.0)
        return max(anchor, oldest)

    async def _partial(self, audio: np.ndarray) -> None:
        if not _PARTIAL_BUSY.acquire(blocking=False):   # another interview's caption pass is running
            self.partials_skipped += 1
            return
        try:
            anchor = self._partial_anchor(len(audio) / SAMPLE_RATE)
            window = audio[int(anchor * SAMPLE_RATE):]
            loop = asyncio.get_running_loop()
            result = await loop.run_in_executor(self.partial_pool, self.engine.partial, window, anchor, self.hotwords)
            if self.closed:
                return
            _, tentative = self.tracker.update(result.words)
            message = (self.tracker.stable_text, " ".join(w.word for w in tentative))
            if message != self._last_sent and self.on_partial and self.partials:
                self._last_sent = message
                await self.on_partial(*message)
        except Exception as exc:   # captions are best effort; the final pass does not depend on them
            log.warning("caption pass failed: %s", exc)
        finally:
            _PARTIAL_BUSY.release()

    # ── when the answer ends ──
    async def finish(self) -> FinalTranscript:
        """Transcribe the tail, join the pieces and check the join. Never
        skipped, and never uses caption (partial) output."""
        t0 = self.clock()
        self.closed = True
        async with self._lock:
            audio = await asyncio.to_thread(self.engine.decode, bytes(self.buffer))
            duration = len(audio) / SAMPLE_RATE
            peak = float(np.abs(audio).max()) if len(audio) else 0.0
            tail_start = self.segmenter.last_cut
            if len(audio) > int(tail_start * SAMPLE_RATE):
                regions = [(tail_start + a, tail_start + b) for a, b in
                           await asyncio.to_thread(self.engine.vad, audio[int(tail_start * SAMPLE_RATE):])]
                self._submit(audio, tail_start, duration, regions)
            text, words, problem = await self._join(audio)
            if problem is None and self.verify and len(self._segments) > 1:
                full = await self._full_pass(audio)
                disagreement = word_error_rate(full.text, text)
                if disagreement > 0.1:
                    problem = f"joined text differs from a full pass by {disagreement:.0%}"
                    text, words = full.text, full.words
            elif problem is not None:
                full = await self._full_pass(audio)
                text, words = full.text, full.words
            if problem:
                log.warning("segment join replaced by one full pass: %s", problem)
            return FinalTranscript(text=text, words=words, duration_s=duration, peak=peak,
                                   segments=1 if problem else max(1, len(self._segments)),
                                   final_ms=int((self.clock() - t0) * 1000), asr_s=round(self._asr_s, 3),
                                   fell_back=problem, tail_s=round(duration - tail_start, 2))

    async def _full_pass(self, audio: np.ndarray) -> AsrResult:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self.final_pool, self._timed(self.engine.final), audio, 0.0, self.hotwords)

    async def _join(self, audio: np.ndarray) -> tuple[str, list[Word], str | None]:
        texts: list[str] = []
        words: list[Word] = []
        for seg in self._segments:
            try:
                result = await asyncio.wrap_future(seg.future)
            except Exception as exc:
                return "", [], f"segment {seg.start:.1f}-{seg.end:.1f} s failed: {exc}"
            if not _same_audio(seg.fingerprint, _fingerprint(audio[:int(seg.end * SAMPLE_RATE)])):
                return "", [], "the recording decoded differently at the end"
            if seg.speech_s >= 1.0 and not result.words:
                return "", [], f"no words in {seg.speech_s:.1f} s of speech at {seg.start:.1f} s"
            for w in result.words:
                if w.start < seg.start - 0.15 or w.end > seg.end + 0.15:
                    return "", [], f"word {w.word!r} at {w.start:.2f} s lies outside its piece"
                if words and w.start < words[-1].start - 0.05:
                    return "", [], f"word times go backwards at {w.start:.2f} s"
            words.extend(result.words)
            if result.text:
                texts.append(result.text.strip())
        return " ".join(texts).strip(), words, None


# ── the real engine ───────────────────────────────────────────────────────────
class WhisperEngine:
    """faster-whisper behind the Engine interface. Models load on first use."""

    def __init__(self, final_model: str | None = None, partial_model: str | None = None) -> None:
        from . import transcribe as t

        self._t = t
        self.final_name = final_model or t.final_model_name()
        self.partial_name = partial_model or t.partial_model_name()

    def warm(self) -> None:
        self._t.load_model(self.partial_name)   # the smaller one first: captions start sooner
        self._t.load_model(self.final_name)

    def decode(self, data: bytes) -> np.ndarray:
        return self._t.decode_bytes(data)

    def vad(self, audio: np.ndarray) -> list[tuple[float, float]]:
        return self._t.speech_timestamps(audio)

    def final(self, audio: np.ndarray, offset_s: float, hotwords: str | None) -> AsrResult:
        text, words, _ = self._t.transcribe_pcm(audio, model=self._t.load_model(self.final_name),
                                                offset_s=offset_s, hotwords=hotwords)
        return AsrResult(text, words)

    def partial(self, audio: np.ndarray, offset_s: float, hotwords: str | None) -> AsrResult:
        # No prompt and no hotwords: captions should be quick, and the small
        # models tend to repeat hotwords at the end ("Docker. Docker."). The
        # VAD filter stays on so silence is not captioned as "Thank you."
        text, words, _ = self._t.transcribe_pcm(audio, model=self._t.load_model(self.partial_name),
                                                offset_s=offset_s, prompt=None)
        return AsrResult(text, words)


def whisper_engine() -> WhisperEngine:
    """The real engine; raises ImportError when faster-whisper is not installed."""
    import faster_whisper  # noqa: F401  # type: ignore[import-not-found]

    return WhisperEngine()
