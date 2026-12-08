"""Download the fine-tuned models from Hugging Face and register them in Ollama.

Optional: the app works fully with the base models. Use a fine-tuned model only where the
evaluation shows it helps (finetune/README.md, docs/RATING.md).

    python -m finetune.pull_hf                         # every model in the repository
    python -m finetune.pull_hf --only interview-chat
    python -m finetune.pull_hf --repo someone/ai-mock-interview-models

Files go to models/finetuned/<name>/ (git-ignored); then `ollama create <name> -f Modelfile`.
Then point a role at it in .env, e.g. LLM_CHAT_MODEL=ollama/interview-chat. Uses plain HTTPS
(no Hugging Face client); set HF_ENDPOINT for a mirror and HF_TOKEN for a private repository.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "models" / "finetuned"
DEFAULT_REPO = os.getenv("FINETUNED_HF_REPO", "GeoJeffrey/ai-mock-interview-models")
NAMES = ("interview-chat", "interview-judge", "interview-embed")


def _request(url: str) -> urllib.request.Request:
    headers = {"User-Agent": "ai-mock-interview"}
    if os.getenv("HF_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['HF_TOKEN']}"
    return urllib.request.Request(url, headers=headers)


def list_files(endpoint: str, repo: str) -> list[str]:
    with urllib.request.urlopen(_request(f"{endpoint}/api/models/{repo}"), timeout=60) as r:
        return [s["rfilename"] for s in json.load(r).get("siblings", [])]


def download(url: str, path: Path) -> None:
    if path.exists():
        print(f"  have {path.name}")
        return
    part = path.with_suffix(path.suffix + ".part")
    print(f"  downloading {path.name} ...", flush=True)
    with urllib.request.urlopen(_request(url), timeout=120) as r, open(part, "wb") as f:
        shutil.copyfileobj(r, f, length=1 << 20)
    part.replace(path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=DEFAULT_REPO)
    ap.add_argument("--only", nargs="+", choices=NAMES)
    args = ap.parse_args(argv)
    endpoint = os.getenv("HF_ENDPOINT", "https://huggingface.co").rstrip("/")
    ollama = shutil.which("ollama")
    if not ollama:
        print("Ollama not found: install it from https://ollama.com/download")
        return 1
    try:
        files = list_files(endpoint, args.repo)
    except OSError as e:
        print(f"Could not list {args.repo} on {endpoint}: {e}. Behind a firewall, download the folders by hand "
              f"into {DEST} and run `ollama create <name> -f Modelfile` in each.")
        return 1
    done = 0
    for name in args.only or NAMES:
        mine = [f for f in files if f.startswith(f"{name}/")]
        if f"{name}/Modelfile" not in mine:
            print(f"{name}: not in {args.repo}, skipped")
            continue
        print(name)
        folder = DEST / name
        folder.mkdir(parents=True, exist_ok=True)
        for f in mine:
            download(f"{endpoint}/{args.repo}/resolve/main/{f}", folder / Path(f).name)
        subprocess.run([ollama, "create", name, "-f", "Modelfile"], cwd=folder, check=True)
        print(f"  registered ollama/{name}")
        done += 1
    print(f"{done} model(s) registered. Switch one on in .env, e.g. LLM_CHAT_MODEL=ollama/interview-chat")
    return 0 if done else 1


if __name__ == "__main__":
    sys.exit(main())
