"""Local speech-to-text with faster-whisper, plus pitch extraction.

Both heavy libraries are imported lazily, so the rest of the app runs without
them. Two models are used, following the usual live-captioning pattern:

- the final model (WHISPER_MODEL, default `small`) writes the transcript that
  is scored, with word timestamps, the filler prompt and domain hotwords;
- the partial model (WHISPER_PARTIAL_MODEL, default `base.en`) writes the live
  captions while the candidate is still talking. Its output is never scored.

Device: WHISPER_DEVICE wins when set. Otherwise the GPU is used only when the
chat model does not run in Ollama on this computer (a 6 GB laptop GPU cannot
hold both), and CPU with int8 is the default.
"""
from __future__ import annotations

import io
import logging
import os
import re
import threading
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING

from .prosody import Word

if TYPE_CHECKING:   # numpy is only needed when audio is actually processed
    import numpy as np

log = logging.getLogger(__name__)

SAMPLE_RATE = 16_000
# Whisper tends to drop "um"/"uh"; this prompt nudges it to keep them,
# because filler counts depend on them.
FILLER_PROMPT = "Umm, so, uh, I think, like, you know, the answer is..."


@dataclass
class Transcript:
    text: str
    words: list[Word]
    language: str | None
    duration_s: float
    peak: float = 1.0          # loudest sample, 0..1 (near 0: the microphone sent silence)


# ── device ────────────────────────────────────────────────────────────────────
def _chat_runs_in_ollama() -> bool:
    try:
        from core.llm.config import load_config

        usable = load_config().available_candidates("chat")   # the model actually used first
        return not usable or usable[0][1].provider == "ollama"
    except Exception:
        return True   # unknown: assume the GPU is busy


def _cuda_available() -> bool:
    try:
        import ctranslate2  # type: ignore[import-not-found]

        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def choose_device(env: dict[str, str] | None = None, *, chat_in_ollama: bool | None = None,
                  cuda: bool | None = None) -> tuple[str, str]:
    """(device, compute_type). WHISPER_DEVICE and WHISPER_COMPUTE override."""
    env = os.environ if env is None else env
    device = env.get("WHISPER_DEVICE")
    if not device:
        chat_in_ollama = _chat_runs_in_ollama() if chat_in_ollama is None else chat_in_ollama
        cuda = _cuda_available() if cuda is None else cuda
        device = "cuda" if (cuda and not chat_in_ollama) else "cpu"
    compute = env.get("WHISPER_COMPUTE") or ("float16" if device == "cuda" else "int8")
    return device, compute


_LOAD_LOCK = threading.Lock()


def load_model(name: str):
    """A loaded model, shared by every caller. Loading happens once even when
    the warm-up and the first answer ask at the same time."""
    with _LOAD_LOCK:
        return _load_model(name)


@lru_cache(maxsize=4)
def _load_model(name: str):
    from faster_whisper import WhisperModel  # type: ignore[import-not-found]

    device, compute = choose_device()
    log.info("loading whisper model %s on %s (%s)", name, device, compute)
    return WhisperModel(name, device=device, compute_type=compute)


def unload_models() -> None:
    """Free every loaded model (the eval script measures one model at a time)."""
    import gc

    with _LOAD_LOCK:
        _load_model.cache_clear()
    gc.collect()


def final_model_name() -> str:
    return os.getenv("WHISPER_MODEL", "small")


def partial_model_name() -> str:
    return os.getenv("WHISPER_PARTIAL_MODEL", "base.en")


def _model():   # kept for callers that want the final model
    return load_model(final_model_name())


# ── audio ─────────────────────────────────────────────────────────────────────
def _decode(source, sample_rate: int, *, tolerant: bool):
    import av  # installed with faster-whisper
    import numpy as np

    resampler = av.AudioResampler(format="s16", layout="mono", rate=sample_rate)
    chunks = []
    try:
        with av.open(source, mode="r") as container:
            try:
                for frame in container.decode(audio=0):
                    chunks.extend(f.to_ndarray() for f in resampler.resample(frame))
            except (av.error.InvalidDataError, av.error.EOFError, ValueError):
                if not tolerant:
                    raise
                # The last cluster of a stream that is still being recorded is
                # often cut off mid-frame: keep what decoded cleanly.
            chunks.extend(f.to_ndarray() for f in resampler.resample(None))   # flush
    except (av.error.InvalidDataError, av.error.EOFError):
        if not tolerant:
            raise
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks, axis=1).flatten().astype(np.float32) / 32768.0


def load_audio(path: str, sample_rate: int = SAMPLE_RATE):
    """Decode any audio file (webm/opus from the browser, wav, mp3, ...) to mono
    float32 at 16 kHz with PyAV. faster-whisper's own decoder passes an argument
    that newer PyAV releases removed, so decoding happens here instead."""
    return _decode(path, sample_rate, tolerant=False)


def decode_bytes(data: bytes, sample_rate: int = SAMPLE_RATE):
    """Decode an audio stream that may still be growing. The browser sends one
    webm stream in pieces and only the first piece has the header, so the whole
    buffer so far is decoded each time; a cut-off last frame is ignored."""
    return _decode(io.BytesIO(bytes(data)), sample_rate, tolerant=True)


# ── transcription ─────────────────────────────────────────────────────────────
def transcribe_pcm(audio: "np.ndarray", *, model=None, offset_s: float = 0.0, hotwords: str | None = None,
                   prompt: str | None = FILLER_PROMPT, vad: bool = True,
                   language: str | None = "en") -> tuple[str, list[Word], str | None]:
    """Transcribe 16 kHz mono float32 audio. Word times are shifted by
    `offset_s`, so a piece cut from a longer answer keeps the answer's clock."""
    model = model or _model()
    if len(audio) == 0:
        return "", [], language
    segments, info = model.transcribe(
        audio,
        language=language,
        word_timestamps=True,
        vad_filter=vad,
        initial_prompt=prompt,
        hotwords=hotwords,
        condition_on_previous_text=False,
    )
    words: list[Word] = []
    texts: list[str] = []
    for seg in segments:
        if is_hotword_echo(seg.text, hotwords):
            continue
        texts.append(seg.text.strip())
        for w in seg.words or []:
            words.append(Word(word=w.word.strip(), start=float(w.start) + offset_s, end=float(w.end) + offset_s))
    return " ".join(t for t in texts if t).strip(), words, getattr(info, "language", None)


def is_hotword_echo(text: str, hotwords: str | None) -> bool:
    """True for a segment that is nothing but a hotword, e.g. "Docker. Docker."
    at the end of an answer: Whisper sometimes repeats its hotwords there."""
    if not hotwords:
        return False
    terms = {t.strip().lower() for t in hotwords.split(",") if t.strip()}
    parts = [p.strip().lower() for p in re.split(r"[.!?,]+", text) if p.strip()]
    return bool(parts) and all(p in terms for p in parts)


def transcribe(audio_path: str, language: str | None = "en", hotwords: str | None = None) -> Transcript:
    audio = load_audio(audio_path)
    peak = float(abs(audio).max()) if len(audio) else 0.0
    text, words, lang = transcribe_pcm(audio, hotwords=hotwords, language=language)
    return Transcript(text=text, words=words, language=lang, duration_s=len(audio) / SAMPLE_RATE, peak=peak)


def speech_timestamps(audio: "np.ndarray", *, min_silence_ms: int = 500, speech_pad_ms: int = 100) -> list[tuple[float, float]]:
    """Speech regions (start_s, end_s) found by faster-whisper's Silero VAD."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps  # type: ignore[import-not-found]

    regions = get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=min_silence_ms,
                                                      speech_pad_ms=speech_pad_ms))
    return [(r["start"] / SAMPLE_RATE, r["end"] / SAMPLE_RATE) for r in regions]


def pitch_track(audio_path: str) -> list[float]:
    """Fundamental frequency per frame (Hz, 0 when unvoiced) using librosa pyin."""
    import librosa  # type: ignore[import-not-found]
    import numpy as np

    y, sr = librosa.load(audio_path, sr=16000, mono=True)
    f0, _, _ = librosa.pyin(y, fmin=65, fmax=400, sr=sr)
    return [0.0 if np.isnan(v) else float(v) for v in f0]
