"""Split parsed Markdown (resume, JD) into retrievable chunks.

Chunks follow the document's own structure: a heading starts a new section,
and each chunk remembers its section ("Experience", "Projects"...), which
helps both retrieval and the interviewer ("in your Projects section...").
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*\S)\s*$")
_BOLD_LINE = re.compile(r"^\s*\*\*(.+?)\*\*\s*:?\s*$")
_CAPS_LINE = re.compile(r"^\s*([A-Z][A-Z &/]{2,40})\s*:?\s*$")


@dataclass
class Chunk:
    index: int
    section: str
    text: str

    @property
    def search_text(self) -> str:
        return f"{self.section}\n{self.text}" if self.section else self.text


def _section_title(line: str) -> str | None:
    for pattern, group in ((_HEADING, 2), (_BOLD_LINE, 1), (_CAPS_LINE, 1)):
        m = pattern.match(line)
        if m:
            return m.group(group).strip().strip("*#: ").title()
    return None


def _split_long(text: str, max_chars: int, overlap: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    sentences = re.split(r"(?<=[.!?])\s+|\n+", text)
    parts, current = [], ""
    for sent in sentences:
        if not sent.strip():
            continue
        if current and len(current) + len(sent) + 1 > max_chars:
            parts.append(current.strip())
            current = current[-overlap:] if overlap else ""
        current = f"{current} {sent}".strip()
    if current.strip():
        parts.append(current.strip())
    # A single sentence longer than max_chars: hard split.
    out = []
    for p in parts:
        while len(p) > max_chars:
            out.append(p[:max_chars])
            p = p[max_chars - overlap :]
        out.append(p)
    return out


def chunk_markdown(markdown: str, *, max_chars: int = 700, overlap: int = 80, min_chars: int = 40) -> list[Chunk]:
    section = ""
    blocks: list[tuple[str, str]] = []
    buffer: list[str] = []

    def flush() -> None:
        text = "\n".join(buffer).strip()
        if text:
            blocks.append((section, text))
        buffer.clear()

    for line in (markdown or "").splitlines():
        title = _section_title(line)
        if title:
            flush()
            section = title
            continue
        if not line.strip():
            flush()
            continue
        buffer.append(line.rstrip())
    flush()

    # Merge tiny blocks (single bullet lines) with neighbours in the same section.
    merged: list[tuple[str, str]] = []
    for sec, text in blocks:
        if merged and merged[-1][0] == sec and len(merged[-1][1]) + len(text) + 1 <= max_chars:
            merged[-1] = (sec, merged[-1][1] + "\n" + text)
        else:
            merged.append((sec, text))

    chunks: list[Chunk] = []
    for sec, text in merged:
        for piece in _split_long(text, max_chars, overlap):
            if len(piece) >= min_chars or not chunks:
                chunks.append(Chunk(index=len(chunks), section=sec, text=piece))
            else:
                chunks[-1].text += "\n" + piece
    return chunks
