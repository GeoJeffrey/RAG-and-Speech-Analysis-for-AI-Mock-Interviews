"""The question bank (data/question_bank/*.yaml): size, ids, skills, fields and no near-duplicates."""
import itertools
import re
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

import yaml

from core.interviewer.policy import QuestionBank

ROOT = Path(__file__).resolve().parents[1]
BANK_DIR = ROOT / "data" / "question_bank"
STOP = set("a an the and or but of to in on at for with from by is are was were be been it its this that these "
           "those you your yours i me my we our they their them he she what which who how why when where would "
           "could should do does did can will have has had about into than then there so if as not no tell "
           "describe give example explain walk through time".split())


def raw_questions() -> list[dict]:
    out = []
    for path in sorted(BANK_DIR.glob("*.yaml")):
        for q in (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("questions", []):
            out.append({**q, "_file": path.name})
    return out


def content_words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9+#]+", text.lower()) if w not in STOP and len(w) > 1}


def test_bank_has_300_questions_with_unique_ids():
    qs = raw_questions()
    assert len(qs) >= 300, len(qs)
    dupes = [i for i, n in Counter(q["id"] for q in qs).items() if n > 1]
    assert not dupes, dupes
    assert len(QuestionBank.load().questions) == len(qs)        # the app loads every file


def test_every_skill_exists_in_skills_yaml():
    skills = {s["id"] for s in yaml.safe_load((ROOT / "data" / "skills.yaml").read_text(encoding="utf-8"))["skills"]}
    unknown = sorted({(q["id"], q["skill"]) for q in raw_questions() if q["skill"] not in skills})
    assert not unknown, unknown


def test_every_question_has_type_difficulty_and_a_rubric_hint():
    for q in raw_questions():
        assert q["type"] in {"behavioural", "technical", "situational"}, q["id"]
        assert q["difficulty"] in {1, 2, 3}, q["id"]
        assert q["text"].strip().endswith(("?", ".")), q["id"]
        assert 20 <= len(q.get("rubric_hint", "")) <= 200, q["id"]
    assert all(q.rubric_hint for q in QuestionBank.load().questions)


def test_role_families_and_difficulties_are_covered():
    qs = raw_questions()
    files = Counter(q["_file"] for q in qs)
    for family in ("behavioural_more.yaml", "backend.yaml", "frontend.yaml", "data.yaml", "devops_sre.yaml",
                   "ml.yaml", "system_design.yaml"):
        assert files[family] >= 20, (family, files[family])
    by_difficulty = Counter(q["difficulty"] for q in qs)
    assert min(by_difficulty.values()) >= 70, by_difficulty
    assert sum(q["skill"] == "system_design" for q in qs) >= 20


def test_no_near_duplicate_texts():
    qs = raw_questions()
    close = []
    for a, b in itertools.combinations(qs, 2):
        wa, wb = content_words(a["text"]), content_words(b["text"])
        jaccard = len(wa & wb) / len(wa | wb) if wa | wb else 0.0
        sm = SequenceMatcher(None, a["text"].lower(), b["text"].lower())
        # Upper bounds first: the full ratio only for the few pairs that could reach 0.85.
        ratio = sm.ratio() if sm.real_quick_ratio() >= 0.85 and sm.quick_ratio() >= 0.85 else 0.0
        if jaccard >= 0.6 or ratio >= 0.85:
            close.append((a["id"], b["id"], round(jaccard, 2), round(ratio, 2)))
    assert not close, close
