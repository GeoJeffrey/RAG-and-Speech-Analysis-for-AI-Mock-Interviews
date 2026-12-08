"""Every relative link in the Markdown docs points at a file or folder that exists."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP = {"node_modules", ".next", ".venv", ".git", ".run", "test-results", "playwright-report"}
LINK = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)|!\[[^\]]*\]\(([^)\s]+)\)")


def markdown_files():
    for path in ROOT.rglob("*.md"):
        if not SKIP & set(path.relative_to(ROOT).parts):
            yield path


def broken_links():
    for path in markdown_files():
        text = re.sub(r"```.*?```", "", path.read_text(encoding="utf-8"), flags=re.S)   # skip code blocks
        for m in LINK.finditer(text):
            target = (m.group(1) or m.group(2)).split("#")[0]
            if not target or re.match(r"^[a-z][a-z0-9+.-]*:", target):     # anchors, http(s), mailto
                continue
            if not (path.parent / target).exists():
                yield f"{path.relative_to(ROOT).as_posix()}: {target}"


def test_relative_links_in_docs_resolve():
    broken = sorted(broken_links())
    assert not broken, "broken links:\n" + "\n".join(broken)


# Repository paths written in backticks, such as `docs/DEPLOY.md`, must exist too, except
# outputs that are created when something runs and are not committed.
PATH = re.compile(r"`((?:apps|core|data|docs|eval|finetune|k8s|load|observability|scripts|tests|workers|config)"
                  r"/[A-Za-z0-9_./\[\]-]+)`")
GENERATED = ("apps/web/node_modules", "eval/ratings", "eval/rating_sheets", "eval/speech", "eval/runs", "finetune/out", "finetune/cache",
             "eval/results/judge_compare", "load/results/k6_report.tables", "models/")


def missing_paths():
    for path in markdown_files():
        for m in PATH.finditer(path.read_text(encoding="utf-8")):
            target = m.group(1).rstrip("/.")
            if any(c in target for c in "*<>{}") or target.startswith(GENERATED):
                continue
            if not (ROOT / target).exists() and not (path.parent / target).exists():
                yield f"{path.relative_to(ROOT).as_posix()}: {target}"


def test_repository_paths_in_docs_exist():
    missing = sorted(missing_paths())
    assert not missing, "paths that do not exist:\n" + "\n".join(missing)
