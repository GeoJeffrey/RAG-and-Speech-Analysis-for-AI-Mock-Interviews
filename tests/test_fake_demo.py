"""The demo replies of the fake model (tests/fake_demo.py), used for the screenshots and README GIFs."""
import json
import sys
import threading
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))


def test_every_demo_question_passes_the_apps_own_question_check():
    import fake_demo
    from core.interviewer.qgen import check_question

    pool = [*fake_demo.demo()["turns"], *fake_demo.EXTRA.values(), fake_demo.GENERIC]
    for t in pool:
        assert check_question(t["question"], []) is None, t["question"]
    asked = [t["question"] for t in fake_demo.demo()["turns"] if not t.get("followup")]
    assert len(set(asked)) == len(asked)


def test_the_judge_gives_each_demo_answer_its_own_scores_and_quotes():
    import fake_demo

    seen = set()
    for t in [*fake_demo.demo()["turns"], *fake_demo.EXTRA.values()]:
        names = list(t["scores"])
        user = ("Rubric (x):\n" + "\n".join(f"- {n}: text" for n in names)
                + f"\n\nQuestion: {t['question']}\nCandidate answer (transcript): {t['answer']}")
        out = fake_demo.judge(user)
        got = {c["name"]: (c["score"], c["evidence"]) for c in out["criteria"]}
        assert got == {n: (v[0], v[1]) for n, v in t["scores"].items()}
        assert all(not ev or ev in t["answer"] for _, ev in got.values())   # quotes are in the answer
        assert out["feedback"] == t["feedback"]
        seen.add(tuple(s for s, _ in got.values()))
    assert len(seen) >= 7   # varied criterion scores, not one score for everything


def test_the_coach_only_talks_about_answers_that_were_asked():
    import fake_demo

    turns = fake_demo.demo()["turns"]
    out = fake_demo.coach(f"- Q: {turns[3]['question']}" + chr(10) + f"- Q: {fake_demo.EXTRA['cloud']['question']}")
    assert "finance team" in out["summary"] and "AWS" in out["summary"]
    assert out["strengths"] and all("FinNest" not in s and "recall" not in s for s in out["strengths"])
    assert {p["skill"] for p in out["practice_next"]} == {"Communication", "Cloud platforms"}


def test_the_vague_answer_gets_the_follow_up_and_others_do_not():
    import fake_demo

    turns = fake_demo.demo()["turns"]
    vague = next(t for t in turns if t["skill"] == "system_design" and not t.get("followup"))
    out = fake_demo.quick_check(f"Question: {vague['question']}\nCandidate answer: {vague['answer']}")
    assert out["needs_followup"] and out["followup_question"].endswith("?")
    strong = turns[0]
    assert not fake_demo.quick_check(f"Question: {strong['question']}\nCandidate answer: {strong['answer']}")["needs_followup"]


def test_the_server_serves_demo_answers_and_documents_only_in_demo_mode(monkeypatch):
    monkeypatch.setenv("FAKE_LLM_DEMO", "1")
    for mod in ("fake_llm_server", "tests.fake_llm_server"):
        sys.modules.pop(mod, None)
    import fake_llm_server

    server = fake_llm_server.make_server(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        import fake_demo
        q = fake_demo.demo()["turns"][0]["question"]
        got = json.load(urllib.request.urlopen(f"{base}/demo/answer?q={urllib.parse.quote('Okay. ' + q)}"))
        assert got["answer"].startswith("The report grouped a month of transactions")
        assert got["signals"]["eye_contact_pct"] == 72
        docs = json.load(urllib.request.urlopen(f"{base}/demo/documents"))
        assert "Ananya Rao" in docs["resume"] and "AI Platform" in docs["jd"]
    finally:
        server.shutdown()
        server.server_close()
        sys.modules.pop("fake_llm_server", None)
