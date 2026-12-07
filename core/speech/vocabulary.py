"""Domain vocabulary for speech-to-text.

Whisper mishears technical terms it has rarely seen ("fast API", "kuber
netties", "post grass"). The terms a candidate is likely to say are already
known: the skills found in their resume and in the job description. This
module turns those into a short hotword list for faster-whisper.

Terms are taken as they are written in the documents ("FastAPI", "PostgreSQL"),
not as the taxonomy's lower-case aliases, because the spelling is what helps.
"""
from __future__ import annotations

import re

from core.rag.skills import Skill, find_skills, load_skills

# faster-whisper shares about 223 tokens between the prompt and the hotwords;
# the filler prompt uses ~20, and a technical term is often 3 to 5 tokens.
MAX_TERMS = 24
MAX_CHARS = 240
_MIN_ALIAS_LEN = 3          # "py", "ts", "go": too short to help and easy to over-trigger


def _as_written(alias: str, text: str) -> str | None:
    """The alias as it appears in the text (its first occurrence), or None."""
    m = re.search(r"(?<![A-Za-z0-9])" + re.escape(alias) + r"(?![A-Za-z0-9+#])", text, re.I)
    return m.group(0) if m else None


def _terms_for(text: str, skills: tuple[Skill, ...], *, detect_optional: bool) -> list[str]:
    out: list[str] = []
    for hit in find_skills(text, skills, detect_optional=detect_optional):   # required first
        if hit.skill.category == "behavioural":   # "communication", "teamwork": Whisper knows these
            continue
        for alias in hit.skill.aliases:
            if len(alias) < _MIN_ALIAS_LEN:
                continue
            written = _as_written(alias, text)
            if written:
                out.append(written)
    return out


def build_hotwords(resume_text: str | None, jd_text: str | None, *,
                   max_terms: int = MAX_TERMS, max_chars: int = MAX_CHARS,
                   skills: tuple[Skill, ...] | None = None) -> list[str]:
    """Terms from the job description (required skills first), then from the
    resume, without duplicates, capped at `max_terms` terms and `max_chars`
    characters when joined with ", "."""
    skills = skills or load_skills()
    candidates = (_terms_for(jd_text or "", skills, detect_optional=True)
                  + _terms_for(resume_text or "", skills, detect_optional=False))
    terms: list[str] = []
    seen: set[str] = set()
    length = 0
    for term in candidates:
        key = term.lower()
        if key in seen:
            continue
        extra = len(term) + (2 if terms else 0)
        if len(terms) >= max_terms or length + extra > max_chars:
            break
        seen.add(key)
        terms.append(term)
        length += extra
    return terms


def hotword_string(terms: list[str]) -> str | None:
    """The form faster-whisper's `hotwords` argument takes, or None if empty."""
    return ", ".join(terms) or None
