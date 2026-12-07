"""finetune/embed_data.py: embedding pairs from a profile (no models)."""
from finetune import embed_data as ed
from finetune.judge_data import load_profiles

PROFILE = next(p for p in load_profiles() if p.id == "backend-fresher")


def test_evidence_lines_and_requirements():
    lines = ed.resume_lines(PROFILE)
    assert any("Hostel complaint tracker" in ln for ln in lines)
    assert not any(ln.startswith("#") or ln.lower().startswith("python, fastapi") for ln in lines)
    reqs = ed.jd_requirements(PROFILE)
    assert reqs and not any(r.startswith("Backend Engineer (0-1") for r in reqs)
    prompt = ed.pairs_prompt(PROFILE)[1]["content"]
    assert "1. " in prompt and "Job requirements:" in prompt


def test_pairs_are_checked_and_get_a_hard_negative_from_the_same_resume():
    lines = ed.resume_lines(PROFILE)
    tracker = next(i for i, ln in enumerate(lines, 1) if "Hostel complaint tracker" in ln)
    out = ed.PairsOut(matches=[{"requirement": 1, "line": tracker}, {"requirement": 2, "line": None},
                               {"requirement": 1, "line": 99}],
                      queries=[{"line": tracker, "question": "How did you secure the complaint API?",
                                "requirement": "Experience building REST APIs"},
                               {"line": tracker, "question": "not a question", "requirement": ""}])
    pairs = ed.make_pairs(PROFILE, out)
    assert [p["kind"] for p in pairs] == ["jd_requirement", "question", "requirement"]   # bad numbers dropped
    for p in pairs:
        assert p["positive"] == lines[tracker - 1]
        assert p["negative"] in lines and p["negative"] != p["positive"]
        assert p["profile"] == "backend-fresher"


def test_one_in_five_generated_profiles_is_kept_for_testing():
    from finetune.build_embed_data import embed_test_extra

    assert embed_test_extra("gen-000") and embed_test_extra("gen-095")
    assert not embed_test_extra("gen-001") and not embed_test_extra("backend-fresher")
    assert sum(embed_test_extra(f"gen-{i:03d}") for i in range(100)) == 20
