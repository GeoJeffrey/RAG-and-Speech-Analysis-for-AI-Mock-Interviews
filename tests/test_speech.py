import pytest

from core.speech import analyse_timing, detect_fillers, pace_label
from core.speech.prosody import pitch_variation_semitones


@pytest.mark.parametrize(
    "text",
    [
        "I like Python and I would like to learn Rust.",
        "So I built a service that looks like a queue.",
        "You know how to use Docker, and you know the answer.",
        "Things like caching helped a lot.",
    ],
)
def test_meaningful_uses_are_not_fillers(text):
    assert detect_fillers(text).total_fillers == 0


def test_real_fillers_are_counted():
    r = detect_fillers("Um, so, like, I led the team, you know, and uh it worked, right?")
    assert r.found == {"um": 1, "so": 1, "like": 1, "you know": 1, "uh": 1, "right?": 1}
    assert r.total_words == 14


def test_hedges_reported_separately():
    r = detect_fillers("I basically handled it and it actually worked, sort of.")
    assert r.total_fillers == 0
    assert r.hedges == {"basically": 1, "actually": 1, "sort of": 1}


def test_fluency_curve():
    assert detect_fillers("").fluency_score == 100.0
    clean = detect_fillers("I designed the schema and wrote the API.")
    messy = detect_fillers("Um I uh designed um the uh schema.")
    assert clean.fluency_score == 100.0
    assert 0 < messy.fluency_score < 20


def test_timing_metrics():
    words = [
        {"word": "I", "start": 0.0, "end": 0.2},
        {"word": "built", "start": 0.3, "end": 0.6},
        {"word": "it", "start": 1.4, "end": 1.6},      # 0.8 s pause
        {"word": "using", "start": 4.0, "end": 4.3},   # 2.4 s long pause
        {"word": "Python", "start": 4.4, "end": 4.9},
    ]
    r = analyse_timing(words)
    assert r.words == 5
    assert r.pause_count == 2 and r.long_pause_count == 1
    assert r.longest_pause_s == 2.4
    assert r.wpm == pytest.approx(5 / ((4.9 - 2.4) / 60), rel=0.01)


def test_empty_timing():
    assert analyse_timing([]).wpm == 0.0
    assert pace_label(0) == "no speech"
    assert pace_label(140) == "good"


def test_pitch_variation():
    flat = [200.0] * 50
    lively = [150.0, 250.0] * 25
    assert pitch_variation_semitones(flat) == 0.0
    assert pitch_variation_semitones(lively) > 3
    assert pitch_variation_semitones([0.0] * 50) is None
