"""Speech emotion estimate (VOICE_EMOTION=1): an experimental signal, never a score.

Model: onnx-community/Speech-Emotion-Classification-ONNX (wav2vec2-base fine-tuned
on acted English emotional speech; 8 classes). It runs on the CPU with
onnxruntime: no GPU, no PyTorch. The fp32 file (~380 MB) is used because on a
laptop CPU it ran about 3x faster than the int8 one (0.3 s per second of audio
on 2 threads, against 1 s).

The model downloads on first use over plain HTTPS (no Hugging Face client, so
the "xet" protocol that hung on the development network is never used). If the
download is blocked, fetch the two files by hand (docs/VOICE_EMOTION.md).

At most MAX_ANALYSED_S seconds of each answer are analysed: up to three windows
spread over the answer, whose probabilities are averaged.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

log = logging.getLogger(__name__)

SAMPLE_RATE = 16_000
REPO = os.getenv("EMOTION_MODEL_REPO", "onnx-community/Speech-Emotion-Classification-ONNX")
MODEL_FILE = os.getenv("EMOTION_MODEL_FILE", "onnx/model.onnx")
HF_ENDPOINT = os.getenv("HF_ENDPOINT", "https://huggingface.co").rstrip("/")
WINDOW_S = 10.0
MAX_WINDOWS = 3
MAX_ANALYSED_S = WINDOW_S * MAX_WINDOWS
MIN_AUDIO_S = 1.0

NAMES = {"ANG": "angry", "CAL": "calm", "DIS": "disgust", "FEA": "fearful", "HAP": "happy", "NEU": "neutral",
         "SAD": "sad", "SUR": "surprised"}
# The calm / nervous / confident indicator is a fixed grouping of the model's classes, not a trained output.
INDICATOR_GROUPS = {"calm": ("calm", "neutral"), "nervous": ("fearful", "sad", "surprised"),
                    "confident": ("happy", "angry")}


def model_dir() -> Path:
    return Path(os.getenv("EMOTION_MODEL_DIR", "./models/emotion"))


@dataclass
class EmotionEstimate:
    label: str                       # dominant emotion, e.g. "neutral"
    indicator: str                   # calm | nervous | confident
    probs: dict[str, float]          # the 8 emotions, averaged over the windows
    indicator_probs: dict[str, float]
    analysed_s: float

    def as_dict(self) -> dict[str, Any]:
        return {"label": self.label, "indicator": self.indicator, "probs": self.probs,
                "indicator_probs": self.indicator_probs, "analysed_s": self.analysed_s}


def windows(audio: np.ndarray, sr: int = SAMPLE_RATE) -> list[np.ndarray]:
    """Up to three WINDOW_S pieces: the start, the middle and the end of the answer."""
    n, w = len(audio), int(WINDOW_S * sr)
    if n <= w:
        return [audio]
    if n <= w * MAX_WINDOWS:
        return [audio[i:i + w] for i in range(0, n, w)][:MAX_WINDOWS]
    starts = [0, (n - w) // 2, n - w]
    return [audio[s:s + w] for s in starts]


def normalise(x: np.ndarray) -> np.ndarray:
    """Wav2Vec2FeatureExtractor(do_normalize=True): zero mean, unit variance."""
    x = x.astype(np.float32)
    return (x - x.mean()) / np.sqrt(x.var() + 1e-7)


def softmax(logits: np.ndarray) -> np.ndarray:
    e = np.exp(logits - logits.max())
    return e / e.sum()


def summarise(probs: dict[str, float], analysed_s: float) -> EmotionEstimate:
    groups = {k: sum(probs.get(c, 0.0) for c in cls) for k, cls in INDICATOR_GROUPS.items()}
    total = sum(groups.values()) or 1.0
    indicator_probs = {k: round(v / total, 4) for k, v in groups.items()}
    return EmotionEstimate(label=max(probs, key=probs.get), indicator=max(indicator_probs, key=indicator_probs.get),
                           probs={k: round(v, 4) for k, v in probs.items()}, indicator_probs=indicator_probs,
                           analysed_s=round(analysed_s, 1))


def _download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    log.info("downloading %s", url)
    with urllib.request.urlopen(url, timeout=60) as r, open(part, "wb") as f:   # noqa: S310 - fixed https URL
        while chunk := r.read(1 << 20):
            f.write(chunk)
    part.replace(dest)


def ensure_model(folder: Path | None = None) -> tuple[Path, Path]:
    """The ONNX file and config.json, downloaded once if missing."""
    folder = folder or model_dir()
    onnx_path, config_path = folder / Path(MODEL_FILE).name, folder / "config.json"
    for path, remote in ((config_path, "config.json"), (onnx_path, MODEL_FILE)):
        if not path.exists():
            _download(f"{HF_ENDPOINT}/{REPO}/resolve/main/{remote}", path)
    return onnx_path, config_path


class EmotionModel:
    """Loaded once per process, on the first answer; runs on CPU threads only."""

    def __init__(self, session: Any, labels: list[str]) -> None:
        self.session = session
        self.labels = labels
        self.input = session.get_inputs()[0].name
        self.lock = threading.Lock()

    @classmethod
    def load(cls, folder: Path | None = None) -> "EmotionModel":
        import onnxruntime as ort

        onnx_path, config_path = ensure_model(folder)
        config = json.loads(config_path.read_text(encoding="utf-8"))
        labels = [NAMES.get(config["id2label"][str(i)], config["id2label"][str(i)].lower())
                  for i in range(len(config["id2label"]))]
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = int(os.getenv("EMOTION_THREADS", "2"))
        opts.inter_op_num_threads = 1
        return cls(ort.InferenceSession(str(onnx_path), opts, providers=["CPUExecutionProvider"]), labels)

    def estimate(self, audio: np.ndarray, sr: int = SAMPLE_RATE) -> EmotionEstimate | None:
        if len(audio) < MIN_AUDIO_S * sr:
            return None
        pieces = windows(audio, sr)
        total = np.zeros(len(self.labels))
        weight = 0.0
        with self.lock:
            for piece in pieces:
                logits = self.session.run(None, {self.input: normalise(piece)[None, :]})[0][0]
                total += softmax(np.asarray(logits, dtype=np.float64)) * len(piece)
                weight += len(piece)
        probs = dict(zip(self.labels, (total / weight).tolist()))
        return summarise(probs, weight / sr)


_model: EmotionModel | None = None
_model_lock = threading.Lock()


def get_model() -> EmotionModel:
    global _model
    with _model_lock:
        if _model is None:
            _model = EmotionModel.load()
        return _model


def estimate_file(path: str) -> EmotionEstimate | None:
    from core.speech.transcribe import load_audio

    return get_model().estimate(load_audio(path))
