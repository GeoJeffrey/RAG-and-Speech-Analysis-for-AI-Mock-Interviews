"""Resumes and job descriptions for building training data.

- The 8 hand-written sample profiles (finetune/samples/profiles.yaml).
- Generated variants: fictional resume/JD pairs written by a teacher model for
  a spread of roles and levels, cached in finetune/data/profiles/generated.yaml.

Two sample profiles are held out from every training set (interviewer and
embeddings) and used only for testing: HELD_OUT.
"""
from __future__ import annotations

import random
import re
from dataclasses import asdict
from pathlib import Path

import yaml
from pydantic import BaseModel

from core.rag.skills import skill_gap
from finetune.judge_data import Profile, load_profiles

ROOT = Path(__file__).resolve().parents[1]
GENERATED = ROOT / "finetune" / "data" / "profiles" / "generated.yaml"
HELD_OUT = ("qa-automation-fresher", "data-analyst-fresher")

ROLES = [
    "Backend Engineer", "Frontend Developer", "Full Stack Developer", "Data Analyst", "Data Engineer",
    "Machine Learning Engineer", "DevOps Engineer", "Cloud Engineer", "Site Reliability Engineer",
    "QA Automation Engineer", "Java Developer", "Python Developer", "Android Developer", "iOS Developer",
    "Security Analyst", "Business Analyst", "Database Administrator", "Embedded Software Engineer",
    "Product Analyst", "NLP Engineer", "Computer Vision Engineer", "Technical Support Engineer",
    "Salesforce Developer", "Game Developer", "Software Engineer (generalist)",
]
LEVELS = ["intern", "fresher", "junior"]
CITIES = ["Bengaluru", "Hyderabad", "Pune", "Chennai", "Kochi", "Mumbai", "Delhi", "Kolkata", "Ahmedabad",
          "Coimbatore", "Jaipur", "Indore", "Bhubaneswar", "Mysuru", "Nagpur"]


class _Written(BaseModel):
    resume: str
    jd: str


def profile_specs(n: int, seed: int = 11) -> list[dict[str, str]]:
    """Which profiles to write: roles cycled, levels and cities varied."""
    rng = random.Random(seed)
    specs = []
    for i in range(n):
        specs.append({"id": f"gen-{i:03d}", "role": ROLES[i % len(ROLES)], "level": rng.choice(LEVELS),
                      "city": rng.choice(CITIES)})
    return specs


def profile_messages(spec: dict[str, str]) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": (
            "You write realistic but fictional resumes and job descriptions for Indian candidates, used to "
            "train an interview practice app. No real people or companies. Keep them short and concrete.\n"
            "Resume: markdown with '# <name>', a one-line education or experience summary, '## Skills' "
            "(one comma-separated line), and '## Projects' and/or '## Experience' with 3-5 lines that each "
            "name a technology and a concrete detail (numbers, users, results). 8-14 lines in total.\n"
            "Job description: a title line, a 'Requirements:' line or bullets with 4-7 skills, one or two "
            "lines about the work, and optionally a 'Nice to have:' line. 4-8 lines.\n"
            "The resume should match some requirements and miss one or two.\n"
            'Reply with JSON only: {"resume": "<markdown>", "jd": "<text>"}')},
        {"role": "user", "content": f"Role: {spec['role']}\nLevel: {spec['level']}\nCandidate's city: {spec['city']}"},
    ]


def usable_profile(spec: dict[str, str], written: _Written) -> Profile | None:
    """A generated profile, if it is long enough and the JD names known skills."""
    resume, jd = written.resume.strip(), written.jd.strip()
    if len([ln for ln in resume.splitlines() if ln.strip()]) < 6 or len(jd.splitlines()) < 2:
        return None
    if len(skill_gap(resume, jd).required) < 2:
        return None
    return Profile(spec["id"], spec["role"], spec["level"], resume, jd)


def load_generated(path: Path = GENERATED) -> list[Profile]:
    if not path.exists():
        return []
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return [Profile(**p) for p in raw.get("profiles", [])]


def save_generated(profiles: list[Profile], path: Path = GENERATED) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"profiles": [asdict(p) for p in profiles]}, sort_keys=False,
                                   allow_unicode=True, width=120), encoding="utf-8")


def training_profiles() -> list[Profile]:
    """Every profile that training may use (sample profiles minus HELD_OUT, plus generated)."""
    return [p for p in load_profiles() if p.id not in HELD_OUT] + load_generated()


def held_out_profiles() -> list[Profile]:
    return [p for p in load_profiles() if p.id in HELD_OUT]


async def generate(client, n: int, have: list[Profile]) -> list[Profile]:
    """Write the missing generated profiles (cached calls); returns all usable ones."""
    from core.llm.client import LLMError

    done = {p.id for p in have}
    out = list(have)
    for spec in profile_specs(n):
        if spec["id"] in done:
            continue
        try:
            # A small max_tokens: Groq counts the whole allowance against the per-minute token limit.
            written, _ = await client.chat_json("chat", profile_messages(spec), _Written, max_tokens=1200)
        except LLMError:
            continue
        p = usable_profile(spec, written)
        if p is not None:
            out.append(p)
    return out


_WORD = re.compile(r"[a-z0-9+#.]+")
