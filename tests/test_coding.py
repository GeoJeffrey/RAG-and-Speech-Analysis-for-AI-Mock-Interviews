"""Coding round (CODING_ROUND=1): the problem bank, the sandbox, the rubric and the API.

The sandbox tests run the local subprocess backend everywhere, the JavaScript
ones where Node.js is installed, and the Docker ones only where a Docker
daemon answers (GitHub's Ubuntu runners have one)."""
import asyncio
import json
import os
import shutil
import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.coding import problems, review, sandbox  # noqa: E402

TWO_SUM = problems.load_problems()["two-sum"]
TESTS = problems.all_tests(TWO_SUM)
GOOD_PY = TWO_SUM["reference_python"]
GOOD_JS = ("function twoSum(nums, target) { const m = new Map();"
           " for (let j = 0; j < nums.length; j++) { if (m.has(target - nums[j])) return [m.get(target - nums[j]), j];"
           " m.set(nums[j], j); } }")

BAD = {
    "python": {
        "loop": "def two_sum(nums, target):\n    while True:\n        pass\n",
        "memory": "def two_sum(nums, target):\n    hog = []\n    while True:\n        hog.append(bytearray(10**7))\n",
        "network": "import socket\ndef two_sum(nums, target):\n    return socket.create_connection(('example.com', 80))\n",
        "wrong": "def two_sum(nums, target):\n    return [0, 1]\n",
    },
    "javascript": {
        "loop": "function twoSum() { while (true) {} }",
        "memory": "function twoSum() { const hog = []; while (true) hog.push(new Array(1e6).fill(1)); }",
        "network": "function twoSum() { return require('http').get('http://example.com'); }",
        "wrong": "function twoSum() { return [0, 1]; }",
    },
}
GOOD = {"python": GOOD_PY, "javascript": GOOD_JS}

MODES = [pytest.param("subprocess", id="subprocess"),
         pytest.param("docker", id="docker", marks=pytest.mark.skipif(not sandbox.docker_available(),
                                                                      reason="no Docker daemon"))]
LANGS = [pytest.param("python", id="py"),
         pytest.param("javascript", id="js", marks=pytest.mark.skipif(not shutil.which("node"), reason="no Node.js"))]


def run(lang, mode, code, tests=TESTS):
    return sandbox.run(lang, code, TWO_SUM["function"][lang], tests, mode=mode)


# ── the problem bank ────────────────────────────────────────────────────────
def test_fifteen_problems_with_examples_and_hidden_tests():
    bank = problems.load_problems()
    assert len(bank) == 15
    assert Counter(p["difficulty"] for p in bank.values()) == {"easy": 5, "medium": 7, "hard": 3}
    topics = {p["topic"] for p in bank.values()}
    assert {"arrays", "strings", "hash map", "two pointers", "stack", "binary search", "dynamic programming",
            "trees", "graphs"} <= topics
    for p in bank.values():
        assert len(p["examples"]) == 2 and len(p["tests"]) >= 6, p["id"]
        assert set(p["function"]) == {"python", "javascript"} and set(p["starter"]) == {"python", "javascript"}
        assert "tests" not in problems.public(p) and "reference_python" not in problems.public(p)


@pytest.mark.parametrize("pid", sorted(problems.load_problems()))
def test_reference_solutions_pass_every_test(pid):
    p = problems.load_problems()[pid]
    r = sandbox.run("python", p["reference_python"], p["function"]["python"], problems.all_tests(p),
                    compare=p.get("compare", "exact"), mode="subprocess")
    assert r.status == "ok" and r.passed == r.total, [c for c in r.cases if not c.ok][:2]


# ── the sandbox ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("lang", LANGS)
def test_correct_answer_passes(lang, mode):
    r = run(lang, mode, GOOD[lang])
    assert (r.status, r.passed, r.total, r.sandbox) == ("ok", len(TESTS), len(TESTS), mode)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("lang", LANGS)
def test_wrong_answer_fails_the_right_tests(lang, mode):
    r = run(lang, mode, BAD[lang]["wrong"])
    assert r.status == "ok"
    assert 0 < r.passed < r.total
    assert all(c.ok == (TESTS[c.i]["expected"] == [0, 1]) for c in r.cases)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("lang", LANGS)
def test_infinite_loop_hits_the_time_limit(lang, mode):
    r = run(lang, mode, BAD[lang]["loop"])
    assert r.status == "timeout" and r.passed == 0
    limit_s = sandbox.TIMEOUT_S + (sandbox.DOCKER_START_GRACE_S if mode == "docker" else 1.5)
    assert r.runtime_ms < limit_s * 1000


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("lang", LANGS)
def test_memory_bomb_hits_the_memory_limit(lang, mode):
    r = run(lang, mode, BAD[lang]["memory"], tests=TESTS[:1])
    assert r.status == "memory_limit" and r.passed == 0, (r.status, r.message, r.cases)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("lang", LANGS)
def test_network_is_blocked(lang, mode):
    r = run(lang, mode, BAD[lang]["network"], tests=TESTS[:1])
    assert r.passed == 0
    assert r.cases[0].error and r.cases[0].got is None


def test_sandbox_timeout_is_five_seconds():
    assert sandbox.TIMEOUT_S == 5 and sandbox.MEMORY_MB == 128


@pytest.mark.parametrize("mode", MODES)
def test_syntax_error_is_reported_not_raised(mode):
    r = run("python", mode, "def two_sum(:\n")
    assert r.status == "compile_error" and "SyntaxError" in r.message


def test_expected_outputs_never_enter_the_sandbox(monkeypatch):
    sent = {}
    real = sandbox.subprocess.Popen

    class Spy(real):
        def communicate(self, input=None, timeout=None):
            if input is not None:
                sent["spec"] = json.loads(input)
            return super().communicate(input, timeout)

    monkeypatch.setattr(sandbox.subprocess, "Popen", Spy)
    run("python", "subprocess", GOOD_PY, tests=[{"args": [[1, 2], 3], "expected": "SECRET"}])
    assert "SECRET" not in json.dumps(sent["spec"])


def test_docker_command_has_every_limit():
    cmd = " ".join(sandbox._docker_cmd("python", Path("/tmp/x"), "c1"))
    for flag in ("--init", "--network none", "--memory 128m", "--memory-swap 128m", "--cpus", "--pids-limit", "--read-only",
                 "--cap-drop ALL", "no-new-privileges", "--user 65534:65534", ":/sandbox:ro", "timeout -s KILL 5"):
        assert flag in cmd


def test_backend_choice(monkeypatch):
    monkeypatch.setenv("CODING_SANDBOX", "subprocess")
    assert sandbox.backend() == "subprocess"
    monkeypatch.setenv("CODING_SANDBOX", "docker")
    assert sandbox.backend() == "docker"


def test_unordered_and_bool_comparison():
    assert sandbox.matches([[2, 1], [3]], [[3], [2, 1]], "unordered")
    assert not sandbox.matches([1, 2], [2, 1])
    assert not sandbox.matches(1, True) and sandbox.matches(True, True)
    assert sandbox.matches((0, 1), [0, 1])


# ── the rubric ──────────────────────────────────────────────────────────────
def test_rubric_score_weights_correctness_from_tests():
    # Rubric v2: correctness .35, approach .2, complexity .15, clarity .1, communication .2 (when they spoke).
    rv = review.Review(approach="ok", time_complexity="O(n)", space_complexity="O(n)", edge_cases=[],
                       follow_up="What if the list is sorted?",
                       scores={"approach": 4, "complexity": 5, "clarity": 3, "communication": 4})
    s = review.score(9, 9, rv)
    assert s["correctness"] == 5.0
    assert s["overall"] == round(0.35 * 5 + 0.2 * 4 + 0.15 * 5 + 0.1 * 3 + 0.2 * 4, 2)
    # Not speaking leaves communication out and renormalises, instead of counting it as 1.
    silent = review.Review(approach="ok", time_complexity="O(n)", space_complexity="O(n)",
                           scores={"approach": 4, "complexity": 5, "clarity": 3})
    assert "communication" not in review.score(9, 9, silent)
    assert review.score(9, 9, silent)["overall"] == round((0.35 * 5 + 0.2 * 4 + 0.15 * 5 + 0.1 * 3) / 0.8, 2)
    # Each hint costs 0.3; an incomplete solution keeps partial credit from the tests it passes.
    assert review.score(9, 9, rv, hints_used=2)["overall"] == round(s["overall"] - 0.6, 2)
    assert review.score(3, 9, rv)["correctness"] == round(1 + 4 * 3 / 9, 2)
    assert review.score(0, 9, None) == {"correctness": 1.0, "hints_used": 0, "overall": None}


def test_review_prompt_lists_failures_and_is_versioned():
    r = run("python", "subprocess", BAD["python"]["wrong"]).as_dict()
    msgs = review.review_messages(TWO_SUM, "python", BAD["python"]["wrong"], r)
    assert review.REVIEW_VERSION == "coding_review/v4"
    assert "Tests passed: 3 of 9" in msgs[1]["content"] and "expected" in msgs[1]["content"]
    assert '"follow_up"' in msgs[0]["content"]


# ── the API ─────────────────────────────────────────────────────────────────
REVIEW_REPLY = {"approach": "A hash map of seen values: one pass.", "time_complexity": "O(n): one pass.",
                "space_complexity": "O(n) for the map.", "edge_cases": ["duplicates", "negative numbers"],
                "follow_up": "How would you do it with O(1) extra space if the list were sorted?",
                "scores": {"approach": 5, "complexity": 5, "clarity": 4}}


@pytest.fixture
def client(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    pytest.importorskip("aiosqlite")
    httpx = pytest.importorskip("httpx")

    def make(enabled: bool):
        os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{tmp_path}/test-{enabled}.db"
        os.environ["STORAGE_DIR"] = str(tmp_path / "storage")
        os.environ["JWT_SECRET"] = "test-secret-" + "x" * 40
        os.environ["CODING_ROUND"] = "1" if enabled else "0"
        os.environ["CODING_SANDBOX"] = "subprocess"
        os.environ.pop("REDIS_URL", None)
        api_dir = str(ROOT / "apps" / "api")
        if api_dir not in sys.path:
            sys.path.insert(0, api_dir)
        for mod in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
            del sys.modules[mod]
        from core.llm import LLMClient, load_config

        class T:
            async def post(self, url, headers, body, timeout):
                return {"choices": [{"message": {"content": json.dumps(REVIEW_REPLY)}}], "usage": {}}

        import app.services.llm as llm_service
        llm_service.get_llm.cache_clear()
        monkeypatch.setattr(llm_service, "LLMClient", lambda cfg: LLMClient(load_config(env={}), transport=T()))
        from app.db import Base, engine
        from app.main import app

        async def setup():
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)

        asyncio.run(setup())
        return lambda: httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

    yield make
    for k in ("CODING_ROUND", "CODING_SANDBOX"):
        os.environ.pop(k, None)


async def _headers(c):
    r = await c.post("/auth/register", json={"email": "coder@example.com", "password": "password123", "consent": True})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_coding_routes_are_hidden_when_switched_off(client):
    make = client(False)

    async def flow():
        async with make() as c:
            h = await _headers(c)
            assert (await c.get("/coding/config", headers=h)).status_code == 404
            assert (await c.post("/coding/attempts", json={}, headers=h)).status_code == 404

    asyncio.run(flow())


def test_start_run_submit_and_review(client):
    make = client(True)

    async def flow():
        async with make() as c:
            h = await _headers(c)
            cfg = (await c.get("/coding/config", headers=h)).json()
            assert cfg["sandbox"] == "subprocess" and cfg["sandbox_note"]
            assert len((await c.get("/coding/problems", headers=h)).json()) == 15
            a = (await c.post("/coding/attempts", json={"problem_id": "two-sum"}, headers=h)).json()
            assert a["problem"]["hidden_tests"] == len(TWO_SUM["tests"]) and "tests" not in a["problem"]

            r = (await c.post(f"/coding/attempts/{a['id']}/run", json={"language": "python", "code": GOOD_PY},
                              headers=h)).json()
            assert (r["passed"], r["total"]) == (2, 2) and r["cases"][0]["expected"] == [0, 1]

            s = await c.post(f"/coding/attempts/{a['id']}/submit",
                             json={"language": "javascript", "code": GOOD_JS if shutil.which("node") else "x",
                                   "elapsed_s": 300}, headers=h)
            assert s.status_code == 200, s.text
            done = (await c.get(f"/coding/attempts/{a['id']}", headers=h)).json()
            assert done["status"] == "reviewed"
            assert done["review"]["follow_up"].startswith("How would you")
            assert done["scores"]["approach"] == 5 and done["scores"]["overall"] is not None
            hidden = [x for x in done["cases"] if x["hidden"]]
            assert hidden and all("args" not in x and "expected" not in x for x in hidden)
            if shutil.which("node"):
                assert done["tests_passed"] == done["tests_total"] == len(TESTS)
            again = await c.post(f"/coding/attempts/{a['id']}/submit", json={"code": GOOD_PY}, headers=h)
            assert again.status_code == 409
            other = await c.post("/auth/register", json={"email": "b@example.com", "password": "password123",
                                                          "consent": True})
            hb = {"Authorization": f"Bearer {other.json()['access_token']}"}
            assert (await c.get(f"/coding/attempts/{a['id']}", headers=hb)).status_code == 404

    asyncio.run(flow())



def test_untouched_starter_is_told_to_the_reviewer():
    starter = "def search(nums, target):\n    # Write your solution here\n    pass\n"
    assert review.untouched(starter)
    assert not review.untouched("def search(nums, target):\n    return -1\n")
    prob = {"title": "T", "difficulty": "easy", "statement": "s", "examples": [], "tests": []}
    run = {"passed": 0, "total": 3, "status": "ok", "results": []}
    msgs = review.review_messages(prob, "python", starter, run, said="")
    assert "Nothing was written" in msgs[1]["content"]
    other = review.review_messages(prob, "python", "def f():\n    return 1\n", run, said="")
    assert "Nothing was written" not in other[1]["content"]
