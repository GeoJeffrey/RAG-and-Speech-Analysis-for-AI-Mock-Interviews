"""eval/speech_wer.py: reading the answer folder and scoring fillers."""
import json

from eval.speech_wer import filler_match, find_answers, precision_recall


def test_answers_are_paired_with_their_transcripts_and_filler_counts(tmp_path):
    (tmp_path / "01.webm").write_bytes(b"x")
    (tmp_path / "01.txt").write_text("Um, I built it, uh, in FastAPI. Um.", encoding="utf-8")
    (tmp_path / "02.wav").write_bytes(b"x")
    (tmp_path / "02.txt").write_text("I built it.", encoding="utf-8")
    (tmp_path / "02.fillers.json").write_text(json.dumps({"um": 1}), encoding="utf-8")
    (tmp_path / "03.wav").write_bytes(b"x")                           # no transcript: skipped
    answers = find_answers(tmp_path)
    assert [a.name for a, _, _ in answers] == ["01.webm", "02.wav"]
    assert answers[0][2] == {"um": 2, "uh": 1}                        # counted from the .txt
    assert answers[1][2] == {"um": 1}                                 # hand count wins


def test_filler_precision_and_recall():
    matched, found, expected = filler_match({"um": 3, "uh": 1}, {"um": 2, "like": 1})
    assert (matched, found, expected) == (2, 3, 4)
    assert precision_recall(matched, found, expected) == (0.667, 0.5)
    assert precision_recall(0, 0, 0) == (None, None)
