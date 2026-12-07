"""Live transcription (core/speech/streaming.py) with a fake Whisper: cutting
at pauses, joining pieces, falling back to one pass, and stable captions."""
import asyncio
import threading

import pytest

pytest.importorskip("numpy")

from core.speech.prosody import Word  # noqa: E402
from core.speech.streaming import AgreementTracker, PauseSegmenter, StreamingTranscriber  # noqa: E402
from core.speech.transcribe import choose_device, is_hotword_echo  # noqa: E402
from core.speech.wer import word_error_rate  # noqa: E402

from .fake_whisper import FakeEngine, script_for  # noqa: E402

# 14 s of answer with three pauses: 4 s talk, 1 s pause, 4 s talk, 1 s pause, 3 s talk.
PATTERN = "x" * 40 + "." * 10 + "x" * 40 + "." * 10 + "x" * 30 + "." * 5
WORDS = ("I built a REST API in FastAPI for five thousand users and then um I added "
         "Redis caching which cut the latency by forty percent so the dashboard felt instant "
         "and I wrote pytest tests").split()
SCRIPT = script_for(PATTERN, WORDS)


def _w(*words: str, start: float = 0.0) -> list[Word]:
    return [Word(w, start + i * 0.5, start + i * 0.5 + 0.4) for i, w in enumerate(words)]


# ── stable / tentative ────────────────────────────────────────────────────────
def test_a_word_is_stable_once_two_passes_agree_and_never_changes():
    t = AgreementTracker()
    new, tentative = t.update(_w("I", "built"))
    assert new == [] and [w.word for w in tentative] == ["I", "built"]       # one pass: nothing agreed yet
    new, tentative = t.update(_w("I", "built", "a"))
    assert [w.word for w in new] == ["I", "built"] and [w.word for w in tentative] == ["a"]
    assert t.stable_text == "I built"
    t.update(_w("I", "build", "an", "API"))           # a later pass disagrees with stable words
    assert t.stable_text.startswith("I built")         # stable text is never rewritten
    t.update(_w("I", "built", "an", "API", "in"))
    t.update(_w("I", "built", "an", "API", "in", "FastAPI"))
    assert t.stable_text == "I built an API in"


def test_agreement_ignores_case_and_punctuation():
    t = AgreementTracker()
    t.update(_w("So,", "I"))
    new, _ = t.update(_w("so", "I.", "think"))
    assert [w.word for w in new] == ["so", "I."]


# ── cut points ────────────────────────────────────────────────────────────────
def test_cuts_go_in_the_middle_of_pauses_once_a_piece_is_long_enough():
    seg = PauseSegmenter(min_segment_s=3.0)
    assert seg.update([(0.0, 1.0), (1.6, 2.5)], 2.6) == []            # piece too short to cut
    assert seg.update([(0.0, 1.0), (1.6, 4.0), (5.0, 6.0)], 6.2) == [4.5]
    assert seg.update([(5.0, 6.0), (6.6, 9.0)], 10.5) == [9.3]        # paused at the end of what arrived
    assert seg.cuts == [0.0, 4.5, 9.3]


# ── the whole answer ──────────────────────────────────────────────────────────
async def _speak(stream: StreamingTranscriber, pattern: str, every: int = 10) -> None:
    """Send the answer a second at a time, with a tick after each second."""
    for i in range(0, len(pattern), every):
        stream.feed(pattern[i:i + every].encode())
        await stream.step()
        await asyncio.sleep(0.01)


def test_segments_are_transcribed_while_talking_and_joined_with_the_right_times():
    engine = FakeEngine(SCRIPT)
    stream = StreamingTranscriber(engine)

    async def run():
        await _speak(stream, PATTERN)
        talking_calls = len(engine.final_calls)
        return talking_calls, await stream.finish()

    talking_calls, final = asyncio.run(run())
    assert talking_calls == 2                                        # both pauses, before answer_end
    assert final.segments == 3 and final.fell_back is None
    assert final.text == " ".join(WORDS)
    assert [(w.word, w.start, w.end) for w in final.words] == [(w.word, w.start, w.end) for w in SCRIPT]
    # Cut in each pause, just after the speech stops (seen first as a pause at the end of what arrived).
    assert [round(o, 2) for o, _ in engine.final_calls] == [0.0, 4.3, 9.3]
    assert engine.final_calls[-1][0] > 9                             # only the tail is left at the end
    assert final.duration_s == pytest.approx(len(PATTERN) / 10)
    assert final.peak == pytest.approx(0.5)


def test_the_final_transcript_never_uses_caption_text():
    engine = FakeEngine(SCRIPT, partial_words={i: ["WRONG"] for i in range(1, 50)})
    sent = []

    async def on_partial(stable, tentative):
        sent.append((stable, tentative))

    stream = StreamingTranscriber(engine, on_partial=on_partial, partial_every_s=0)

    async def run():
        await _speak(stream, PATTERN)
        if stream._partial_task:
            await stream._partial_task
        return await stream.finish()

    final = asyncio.run(run())
    assert any("WRONG" in s + t for s, t in sent)
    assert "WRONG" not in final.text and final.text == " ".join(WORDS)


def test_captions_grow_and_stable_text_only_ever_extends():
    engine = FakeEngine(SCRIPT, partial_words={2: ["Fast", "happy"], 5: ["thousand"]})
    sent = []

    async def on_partial(stable, tentative):
        sent.append((stable, tentative))

    stream = StreamingTranscriber(engine, on_partial=on_partial, partial_every_s=0)

    async def run():
        for i in range(0, len(PATTERN), 5):
            stream.feed(PATTERN[i:i + 5].encode())
            await stream.step()
            if stream._partial_task:
                await stream._partial_task
        await stream.finish()

    asyncio.run(run())
    assert len(sent) >= 5
    stables = [s for s, _ in sent]
    for before, after in zip(stables, stables[1:]):
        assert after.startswith(before)                               # never rewritten
    assert "happy" not in stables[-1] and stables[-1].split()[:4] == WORDS[:4]
    assert any(t for _, t in sent)                                    # tentative words were shown


def test_a_partial_is_skipped_while_the_previous_one_runs():
    engine = FakeEngine(SCRIPT)
    engine.partial_gate = threading.Event()
    sent = []

    async def on_partial(stable, tentative):
        sent.append(stable)

    stream = StreamingTranscriber(engine, on_partial=on_partial, partial_every_s=0)

    async def run():
        for i in range(0, 60, 10):
            stream.feed(PATTERN[i:i + 10].encode())
            await stream.step()
        engine.partial_gate.set()
        await stream._partial_task
        return await stream.finish()

    final = asyncio.run(run())
    assert engine.partial_calls == 1 and stream.partials_skipped >= 4
    assert final.text.split()[:3] == WORDS[:3]                         # the final pass is never skipped


def test_captions_off_means_no_partial_passes():
    engine = FakeEngine(SCRIPT)
    sent = []

    async def on_partial(stable, tentative):
        sent.append(stable)

    stream = StreamingTranscriber(engine, on_partial=on_partial, partials=False, partial_every_s=0)
    asyncio.run(_speak(stream, PATTERN))
    assert engine.partial_calls == 0 and sent == []


@pytest.mark.parametrize("engine, reason", [
    (FakeEngine(SCRIPT, ignore_offset=True), "outside its piece"),
    (FakeEngine(SCRIPT, fail_final=True), "failed"),
])
def test_a_bad_join_falls_back_to_one_pass_over_the_whole_answer(engine, reason):
    stream = StreamingTranscriber(engine)

    async def run():
        await _speak(stream, PATTERN)
        engine.fail_final = False   # the full pass itself works
        return await stream.finish()

    final = asyncio.run(run())
    assert final.fell_back and reason in final.fell_back
    assert final.segments == 1 and engine.final_calls[-1] == (0.0, len(PATTERN) / 10)
    assert final.text == " ".join(WORDS)
    assert [(w.start, w.end) for w in final.words] == [(w.start, w.end) for w in SCRIPT]


def test_audio_that_decodes_differently_at_the_end_falls_back():
    engine = FakeEngine(SCRIPT)
    stream = StreamingTranscriber(engine)

    async def run():
        await _speak(stream, PATTERN)
        stream.buffer[:5] = b"....."     # earlier audio changed under the cut segments
        return await stream.finish()

    assert "decoded differently" in asyncio.run(run()).fell_back


def test_verify_mode_compares_with_a_full_pass():
    engine = FakeEngine(SCRIPT)
    stream = StreamingTranscriber(engine, verify=True)

    async def run():
        await _speak(stream, PATTERN)
        return await stream.finish()

    final = asyncio.run(run())
    assert final.fell_back is None and final.segments == 3
    assert engine.final_calls[-1] == (0.0, len(PATTERN) / 10)            # the extra check ran


def test_a_short_answer_is_one_pass_at_answer_end():
    engine = FakeEngine(script_for("x" * 20, ["Yes", "I", "have"]))
    stream = StreamingTranscriber(engine)

    async def run():
        await _speak(stream, "x" * 20)
        return await stream.finish()

    final = asyncio.run(run())
    assert final.segments == 1 and final.text == "Yes I have" and len(engine.final_calls) == 1
    assert final.real_time_factor >= 0


# ── device choice ─────────────────────────────────────────────────────────────
def test_whisper_uses_the_gpu_only_when_the_chat_model_is_not_on_it():
    assert choose_device({}, chat_in_ollama=True, cuda=True) == ("cpu", "int8")
    assert choose_device({}, chat_in_ollama=False, cuda=True) == ("cuda", "float16")
    assert choose_device({}, chat_in_ollama=False, cuda=False) == ("cpu", "int8")
    assert choose_device({"WHISPER_DEVICE": "cpu"}, chat_in_ollama=False, cuda=True) == ("cpu", "int8")
    assert choose_device({"WHISPER_DEVICE": "cuda", "WHISPER_COMPUTE": "int8_float16"},
                         chat_in_ollama=True, cuda=True) == ("cuda", "int8_float16")


def test_word_error_rate():
    assert word_error_rate("I built a REST API.", "i built a rest api") == 0
    assert word_error_rate("I built a REST API", "I build a REST API") == pytest.approx(0.2)
    assert word_error_rate("one two", "one two three four") == pytest.approx(1.0)
    assert word_error_rate("", "") == 0
    assert word_error_rate("Umm, about 5,000 users, 40% faster", "um about 5000 users 40 percent faster") == 0


def test_a_segment_that_only_repeats_hotwords_is_dropped():
    hotwords = "FastAPI, Docker, GitHub Actions"
    assert is_hotword_echo(" Docker. Docker.", hotwords)
    assert is_hotword_echo("GitHub Actions.", hotwords)
    assert not is_hotword_echo("I used Docker.", hotwords)
    assert not is_hotword_echo("Docker.", None)


def test_caption_passes_read_only_recent_audio_and_old_guesses_settle():
    engine = FakeEngine(SCRIPT, partial_words={i: ["WRONG"] for i in range(1, 99) if i % 2})   # passes never agree
    windows = []
    original = engine.partial

    def spy(audio, offset_s, hotwords):
        windows.append(len(audio) / 16_000)
        return original(audio, offset_s, hotwords)

    engine.partial = spy
    sent = []

    async def on_partial(stable, tentative):
        sent.append(stable)

    stream = StreamingTranscriber(engine, on_partial=on_partial, partial_every_s=0, max_partial_window_s=5.0)

    async def run():
        for i in range(0, len(PATTERN), 10):
            stream.feed(PATTERN[i:i + 10].encode())
            await stream.step()
            if stream._partial_task:
                await stream._partial_task
        return await stream.finish()

    final = asyncio.run(run())
    assert max(windows) <= 5.0 + 1e-6
    assert all(b.startswith(a) for a, b in zip(sent, sent[1:]))     # still only grows
    assert len(sent[-1].split()) > 10                                # old words settled even without agreement
    assert final.text == " ".join(WORDS)                              # the final pass is unaffected
