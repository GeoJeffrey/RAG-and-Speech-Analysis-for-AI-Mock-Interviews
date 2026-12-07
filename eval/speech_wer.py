"""Speech-to-text measurements for the report: word error rate, time to the
final transcript, and filler detection, per Whisper model.

Input: a folder of recorded answers, each with a hand-corrected transcript
next to it (see docs/SPEECH_EVAL.md):

    answers/
      01.webm   01.txt            # the .txt keeps every "um" and "uh" as spoken
      02.wav    02.txt
      02.fillers.json             # optional: {"um": 3, "uh": 1}; else counted from 02.txt

One pass per model (the answer is complete, then transcribed):

    python -m eval.speech_wer answers/ --models tiny.en base.en small

Live: each answer is replayed in real time as 250 ms webm chunks, the way the
browser sends it, through the same streaming transcriber the server uses
(cut at pauses, pieces transcribed while talking). Reports the time from the
end of the answer to the final transcript, with and without segmenting:

    python -m eval.speech_wer answers/ --live --models small

Optional: --resume resume.md --jd jd.md adds the interview's hotwords, as the
server does. Results are printed and saved to eval/runs/speech-<time>.json.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.speech.fillers import detect_fillers  # noqa: E402
from core.speech.wer import word_error_rate  # noqa: E402

RUNS_DIR = Path(__file__).resolve().parent / "runs"
AUDIO_TYPES = (".webm", ".wav", ".mp3", ".m4a", ".ogg", ".opus", ".flac")
DEFAULT_MODELS = ("tiny.en", "base.en", "small")
CHUNK_S = 0.25   # the browser's MediaRecorder timeslice


# ── data ──────────────────────────────────────────────────────────────────────
def find_answers(folder: Path) -> list[tuple[Path, str, dict[str, int]]]:
    """(audio, reference text, reference filler counts) for each answer with a .txt."""
    out = []
    for audio in sorted(p for p in folder.iterdir() if p.suffix.lower() in AUDIO_TYPES):
        txt = audio.with_suffix(".txt")
        if not txt.exists():
            print(f"skipping {audio.name}: no {txt.name}", file=sys.stderr)
            continue
        reference = txt.read_text(encoding="utf-8").strip()
        counts_file = audio.with_name(audio.stem + ".fillers.json")
        fillers = (json.loads(counts_file.read_text(encoding="utf-8")) if counts_file.exists()
                   else detect_fillers(reference).found)
        out.append((audio, reference, {k: int(v) for k, v in fillers.items()}))
    return out


def filler_match(reference: dict[str, int], hypothesis: dict[str, int]) -> tuple[int, int, int]:
    """(matched, found in hypothesis, in reference). A filler counts as matched
    up to the smaller of the two counts for its kind ("um", "uh", "like", ...)."""
    matched = sum(min(n, hypothesis.get(kind, 0)) for kind, n in reference.items())
    return matched, sum(hypothesis.values()), sum(reference.values())


def precision_recall(matched: int, found: int, expected: int) -> tuple[float | None, float | None]:
    return (round(matched / found, 3) if found else None, round(matched / expected, 3) if expected else None)


def hotwords_from(resume: Path | None, jd: Path | None) -> str | None:
    from core.speech.vocabulary import build_hotwords, hotword_string

    read = lambda p: p.read_text(encoding="utf-8") if p else None   # noqa: E731
    return hotword_string(build_hotwords(read(resume), read(jd)))


# ── one pass ──────────────────────────────────────────────────────────────────
def one_pass(model_name: str, answers, hotwords: str | None) -> dict:
    from core.speech.transcribe import load_audio, load_model, transcribe_pcm

    model = load_model(model_name)   # loading is not part of the time to the final transcript
    rows = []
    for audio_path, reference, ref_fillers in answers:
        started = time.perf_counter()
        audio = load_audio(str(audio_path))
        text, _, _ = transcribe_pcm(audio, model=model, hotwords=hotwords)
        seconds = time.perf_counter() - started
        duration = len(audio) / 16_000
        rows.append(_row(audio_path, reference, ref_fillers, text, duration, seconds))
    return {"model": model_name, "mode": "one pass", "answers": rows, **_summary(rows)}


def _row(audio_path: Path, reference: str, ref_fillers: dict[str, int], text: str,
         duration: float, seconds: float, **extra) -> dict:
    matched, found, expected = filler_match(ref_fillers, detect_fillers(text).found)
    return {"file": audio_path.name, "duration_s": round(duration, 2), "wer": round(word_error_rate(reference, text), 4),
            "time_to_final_s": round(seconds, 3), "rtf": round(seconds / duration, 3) if duration else None,
            "fillers_matched": matched, "fillers_found": found, "fillers_expected": expected,
            "hypothesis": text, **extra}


def _summary(rows: list[dict]) -> dict:
    if not rows:
        return {}
    ref_words = [len(r["hypothesis"].split()) for r in rows]   # for information only
    matched = sum(r["fillers_matched"] for r in rows)
    found = sum(r["fillers_found"] for r in rows)
    expected = sum(r["fillers_expected"] for r in rows)
    precision, recall = precision_recall(matched, found, expected)
    times = [r["time_to_final_s"] for r in rows]
    return {"mean_wer": round(statistics.mean(r["wer"] for r in rows), 4),
            "median_time_to_final_s": round(statistics.median(times), 3),
            "max_time_to_final_s": round(max(times), 3),
            "filler_precision": precision, "filler_recall": recall,
            "words_heard": sum(ref_words)}


# ── live replay ───────────────────────────────────────────────────────────────
def as_webm(audio_path: Path) -> bytes:
    """The answer as one webm/opus stream, like MediaRecorder produces."""
    if audio_path.suffix.lower() == ".webm":
        return audio_path.read_bytes()
    import io

    import av

    from core.speech.transcribe import load_audio

    pcm = (load_audio(str(audio_path), 48_000) * 32767).astype("int16")
    out = io.BytesIO()
    with av.open(out, mode="w", format="webm") as container:
        stream = container.add_stream("libopus", rate=48_000, layout="mono")
        frame_size = 960
        for i in range(0, len(pcm), frame_size):
            frame = av.AudioFrame.from_ndarray(pcm[i:i + frame_size].reshape(1, -1), format="s16", layout="mono")
            frame.sample_rate = 48_000
            frame.pts = i
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)
    return out.getvalue()


async def replay(engine, data: bytes, duration: float, hotwords: str | None, *, segmenting: bool,
                 speed: float, captions: bool = False, min_segment_s: float = 6.0, tick_s: float = 1.0):
    """Send `data` in real time (CHUNK_S pieces), stepping the transcriber
    every `tick_s` like the server does; returns the final transcript."""
    from core.speech.streaming import StreamingTranscriber

    async def ignore(stable: str, tentative: str) -> None:
        return None

    # With captions on, caption passes compete with the segment passes for the CPU, as on the server.
    stream = StreamingTranscriber(engine, hotwords=hotwords, partials=captions, on_partial=ignore,
                                  min_segment_s=min_segment_s)
    pieces = max(1, round(duration / CHUNK_S))
    size = -(-len(data) // pieces)
    t0 = time.perf_counter()
    next_tick = tick_s
    for i in range(pieces):
        stream.feed(data[i * size:(i + 1) * size])
        sent_until = (i + 1) * CHUNK_S
        await asyncio.sleep(max(0.0, t0 + sent_until / speed - time.perf_counter()))
        if (segmenting or captions) and sent_until >= next_tick:
            next_tick += tick_s
            if segmenting:
                await stream.step()
            else:   # captions only: decode and caption, but cut nothing
                stream.segmenter.min_segment_s = float("inf")
                await stream.step()
    return await stream.finish()


def live(model_name: str, partial_name: str, answers, hotwords: str | None, speed: float,
         captions: bool = False, repeat: int = 1, min_segment_s: float = 6.0) -> dict:
    from core.speech.streaming import WhisperEngine

    engine = WhisperEngine(final_model=model_name, partial_model=partial_name)
    engine.warm()
    rows = []
    for audio_path, reference, ref_fillers in answers:
        data = as_webm(audio_path)
        duration = len(engine.decode(data)) / 16_000
        results: dict[bool, list] = {False: [], True: []}
        for _ in range(repeat):   # alternate, so both see the same machine load
            for segmenting in (False, True):
                final = asyncio.run(replay(engine, data, duration, hotwords, segmenting=segmenting, speed=speed,
                                           captions=captions, min_segment_s=min_segment_s))
                results[segmenting].append(final)
                print(f"  {audio_path.name} {'segmented' if segmenting else 'one pass '}: "
                      f"{final.final_ms / 1000:.2f} s after the end, {final.segments} piece(s), "
                      f"tail {final.tail_s:.1f} s" + (f", fell back: {final.fell_back}" if final.fell_back else ""),
                      file=sys.stderr)
        median = lambda finals: sorted(finals, key=lambda f: f.final_ms)[len(finals) // 2]   # noqa: E731
        one, seg = median(results[False]), median(results[True])
        rows.append(_row(audio_path, reference, ref_fillers, seg.text, duration, seg.final_ms / 1000,
                         one_pass_time_to_final_s=round(one.final_ms / 1000, 3),
                         one_pass_wer=round(word_error_rate(reference, one.text), 4),
                         segments=seg.segments, fell_back=seg.fell_back, tail_s=seg.tail_s,
                         rtf_segmented=seg.real_time_factor,
                         runs_one_pass_s=[f.final_ms / 1000 for f in results[False]],
                         runs_segmented_s=[f.final_ms / 1000 for f in results[True]]))
    summary = _summary(rows)
    summary["median_one_pass_time_to_final_s"] = round(statistics.median(r["one_pass_time_to_final_s"] for r in rows), 3) if rows else None
    summary["mean_one_pass_wer"] = round(statistics.mean(r["one_pass_wer"] for r in rows), 4) if rows else None
    return {"model": model_name, "mode": "live replay", "captions": captions, "min_segment_s": min_segment_s,
            "repeat": repeat, "answers": rows, **summary}


# ── report ────────────────────────────────────────────────────────────────────
def print_table(results: list[dict]) -> None:
    print(f"\n{'model':<10} {'mode':<12} {'WER':>7} {'final (median)':>15} {'final (max)':>12} "
          f"{'filler P':>9} {'filler R':>9}")
    for r in results:
        fmt = lambda v: "-" if v is None else f"{v:.2f}"   # noqa: E731
        print(f"{r['model']:<10} {r['mode']:<12} {r.get('mean_wer', 0):>7.3f} "
              f"{r.get('median_time_to_final_s', 0):>13.2f} s {r.get('max_time_to_final_s', 0):>10.2f} s "
              f"{fmt(r.get('filler_precision')):>9} {fmt(r.get('filler_recall')):>9}")
        if r["mode"] == "live replay":
            print(f"{'':<10} {'(one pass)':<12} {r['mean_one_pass_wer']:>7.3f} "
                  f"{r['median_one_pass_time_to_final_s']:>13.2f} s")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path)
    ap.add_argument("--models", nargs="+", default=list(DEFAULT_MODELS))
    ap.add_argument("--live", action="store_true", help="replay in real time; compare segmented vs one pass")
    ap.add_argument("--partial-model", default="base.en", help="caption model loaded alongside, as on the server")
    ap.add_argument("--speed", type=float, default=1.0, help="replay speed (2 = twice real time)")
    ap.add_argument("--captions", action="store_true", help="live replay with caption passes running too")
    ap.add_argument("--repeat", type=int, default=1, help="live replays per answer (the median is reported)")
    ap.add_argument("--min-segment", type=float, default=6.0, help="shortest piece cut at a pause, in seconds")
    ap.add_argument("--resume", type=Path)
    ap.add_argument("--jd", type=Path)
    ap.add_argument("--label", default="")
    args = ap.parse_args(argv)

    answers = find_answers(args.folder)
    if not answers:
        print("No answers found (each audio file needs a .txt next to it).", file=sys.stderr)
        return 1
    hotwords = hotwords_from(args.resume, args.jd)
    results = []
    from core.speech.transcribe import unload_models

    for model in args.models:
        print(f"{model}: {len(answers)} answer(s)", file=sys.stderr)
        results.append(live(model, args.partial_model, answers, hotwords, args.speed, args.captions,
                            args.repeat, args.min_segment) if args.live
                       else one_pass(model, answers, hotwords))
        unload_models()   # one model in memory at a time
    print_table(results)

    from core.speech.transcribe import choose_device

    RUNS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = RUNS_DIR / f"speech-{stamp}{'-' + args.label if args.label else ''}.json"
    out.write_text(json.dumps({"device": choose_device(), "hotwords": hotwords, "results": results}, indent=2),
                   encoding="utf-8")
    print(f"\nSaved {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
