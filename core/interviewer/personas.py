"""Interviewer personas for the panel round (data/personas.yaml)."""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

DEFAULT_PERSONAS_PATH = Path(__file__).resolve().parents[2] / "data" / "personas.yaml"
PANEL = "panel"


@dataclass(frozen=True)
class Persona:
    id: str
    name: str
    title: str
    style: str
    asks: tuple[str, ...]
    voice_hint: dict[str, Any] = field(default_factory=dict)

    def public(self) -> dict[str, Any]:
        """What the browser needs: who is speaking and which voice to prefer."""
        return {"id": self.id, "name": self.name, "title": self.title, "voice_hint": self.voice_hint}


@lru_cache
def load_personas(path: str | Path | None = None) -> dict[str, Persona]:
    raw = yaml.safe_load(Path(path or DEFAULT_PERSONAS_PATH).read_text(encoding="utf-8")) or {}
    personas: dict[str, Persona] = {}
    owner: dict[str, str] = {}
    for p in raw.get("personas", []):
        persona = Persona(id=p["id"], name=p["name"], title=p["title"], style=" ".join(p["style"].split()),
                          asks=tuple(p["asks"]), voice_hint=dict(p.get("voice_hint") or {}))
        for qtype in persona.asks:
            if qtype in owner:
                raise ValueError(f"question type {qtype!r} is asked by both {owner[qtype]} and {persona.id}")
            owner[qtype] = persona.id
        personas[persona.id] = persona
    return personas


def persona_for(round_type: str, question_type: str) -> Persona | None:
    """Who asks a question of this type. Only the panel round has personas;
    the other rounds keep a single interviewer (None)."""
    if round_type != PANEL:
        return None
    personas = list(load_personas().values())
    return next((p for p in personas if question_type in p.asks), personas[0] if personas else None)


def get_persona(persona_id: str | None) -> Persona | None:
    return load_personas().get(persona_id) if persona_id else None
