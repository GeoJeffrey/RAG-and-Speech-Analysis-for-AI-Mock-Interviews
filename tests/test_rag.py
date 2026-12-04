from core.rag import BM25, HybridIndex, chunk_markdown, rrf_fuse, skill_gap, tokenize
from core.rag.skills import find_skills

RESUME = """# Geo Jeffrey
## Skills
Python, FastAPI, React, Docker, PyTorch, YOLOv8, Git

## Projects
**Mango harvesting drone**
Built a YOLOv8 detector and a MiDaS depth model in AirSim simulation. Led a team of 3.

**AI mock interview engine**
FastAPI backend with an LLM interviewer and speech analysis.
"""

JD = """Backend Engineer
Requirements: Python, REST APIs, SQL, system design, AWS.
Nice to have: Kubernetes and C++ experience.
Strong communication skills."""


def test_chunks_follow_sections():
    chunks = chunk_markdown(RESUME)
    sections = [c.section for c in chunks]
    assert "Skills" in sections
    assert "Mango Harvesting Drone" in sections
    drone = next(c for c in chunks if c.section == "Mango Harvesting Drone")
    assert "YOLOv8" in drone.text


def test_long_text_is_split_with_limit():
    text = "## Experience\n" + " ".join(f"Sentence number {i} about work." for i in range(200))
    chunks = chunk_markdown(text, max_chars=300, overlap=40)
    assert len(chunks) > 5
    assert all(len(c.text) <= 340 for c in chunks)


def test_tokenize_keeps_tech_terms():
    assert tokenize("C++ and C# with Node.js") == ["c++", "c#", "node.js"]


def test_bm25_ranks_relevant_doc_first():
    bm = BM25(["the cat sat", "python fastapi backend", "react frontend"])
    scores = bm.scores("fastapi backend")
    assert scores.index(max(scores)) == 1


def test_rrf_prefers_items_ranked_well_by_both():
    fused = rrf_fuse([["a", "b", "c"], ["b", "c", "a"]])
    assert fused[0][0] == "b"


def test_hybrid_index_modes():
    ix: HybridIndex[str] = HybridIndex()
    ix.add(["drone", "api"], ["yolo object detection drone", "fastapi rest backend"],
           vectors=[[1.0, 0.0], [0.0, 1.0]])
    assert ix.search("object detection", mode="bm25")[0].key == "drone"
    assert ix.search("anything", [0.1, 0.9], mode="vector")[0].key == "api"
    assert ix.search("drone", [0.0, 1.0], mode="hybrid", k=2)[0].key in {"drone", "api"}


def test_skill_gap():
    gap = skill_gap(RESUME, JD)
    required = {h.skill.id: h.weight for h in gap.required}
    assert required["python"] == 1.0
    assert required["cpp"] == 0.5 and required["devops"] == 0.5   # "nice to have" line
    missing = {h.skill.id for h in gap.missing}
    assert {"sql", "system_design", "cloud"} <= missing
    assert "python" not in missing and "communication" not in missing
    assert 0 < gap.coverage < 1


def test_alias_boundaries():
    ids = {h.skill.id for h in find_skills("Used C++ and C# daily; javascript is fine")}
    assert {"cpp", "csharp", "javascript"} <= ids
    assert "java" not in ids   # 'javascript' must not count as Java
