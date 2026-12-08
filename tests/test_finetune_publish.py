"""finetune/publish_hf.py and pull_hf.py without the network: portable Modelfiles, discovery."""
from finetune import publish_hf


def test_modelfile_points_at_the_file_next_to_it(tmp_path):
    gguf = tmp_path / "interview-chat-q4_k_m.gguf"
    gguf.write_bytes(b"GGUF")
    mf = tmp_path / "Modelfile.interview-chat"
    mf.write_text(f'FROM {gguf.as_posix()}\nPARAMETER temperature 0.6\n', encoding="utf-8")
    text = publish_hf.portable_modelfile(mf, gguf)
    assert text.startswith("FROM ./interview-chat-q4_k_m.gguf\n") and "temperature 0.6" in text


def test_finds_exported_models_and_card_marks_them_optional(tmp_path, monkeypatch):
    out = tmp_path / "out" / "chat-1.5b"
    out.mkdir(parents=True)
    gguf = out / "interview-chat-q4_k_m.gguf"
    gguf.write_bytes(b"GGUF")
    (out / "Modelfile.interview-chat").write_text(f"FROM {gguf.as_posix()}\n", encoding="utf-8")
    monkeypatch.setattr(publish_hf, "OUT", tmp_path / "out")
    found = {n: m for n in publish_hf.MODELS if (m := publish_hf.find_model(n))}
    assert list(found) == ["interview-chat"]
    card = publish_hf.model_card(found, "someone/ai-mock-interview-models")
    assert "Optional" in card and "no participant data" in card


def test_dry_run_uploads_nothing(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(publish_hf, "OUT", tmp_path)
    assert publish_hf.main(["--dry-run"]) == 1          # nothing exported here
    assert "Nothing to publish" in capsys.readouterr().out
