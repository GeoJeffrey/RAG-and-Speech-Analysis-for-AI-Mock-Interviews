"""Audio decoding for faster-whisper (core/speech/transcribe.py). Runs only
where PyAV is installed (it comes with faster-whisper)."""
import math
import struct
import wave

import pytest

av = pytest.importorskip("av")

from core.speech.transcribe import load_audio  # noqa: E402


def test_load_audio_decodes_and_resamples_to_16k_mono(tmp_path):
    path = tmp_path / "tone.wav"
    rate, seconds = 44_100, 0.5
    with wave.open(str(path), "wb") as w:      # stereo 44.1 kHz, like a browser or TTS file
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = b"".join(struct.pack("<hh", s, s) for s in
                          (int(12000 * math.sin(2 * math.pi * 440 * i / rate)) for i in range(int(rate * seconds))))
        w.writeframes(frames)
    audio = load_audio(str(path))
    assert audio.dtype.name == "float32"
    assert abs(len(audio) - 16_000 * seconds) < 400            # resampled to 16 kHz mono
    assert 0.2 < float(abs(audio).max()) < 0.5                  # 12000 / 32768 ≈ 0.37
