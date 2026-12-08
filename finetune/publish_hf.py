"""Upload the fine-tuned models (merged GGUF files and Ollama Modelfiles) to Hugging Face.

Run it yourself, once the models are exported (finetune/README.md, "Export"); it never runs in
CI. Needs a Hugging Face token with write access in HF_TOKEN (.env) and the hub client:

    pip install huggingface_hub
    python -m finetune.publish_hf                      # all models found in finetune/out
    python -m finetune.publish_hf --only interview-chat --dry-run

The repository is <your username>/ai-mock-interview-models unless --repo says otherwise. Each
model goes in its own folder with a portable Modelfile (FROM ./<file>.gguf), so
finetune/pull_hf.py can download it and register it with `ollama create`. The weights are
never committed to git.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "finetune" / "out"
REPO_NAME = "ai-mock-interview-models"

# Ollama name -> what it is (the model card). The GGUF and Modelfile are found under finetune/out.
MODELS = {
    "interview-chat": "Interviewer replies and questions: Qwen2.5-1.5B-Instruct + LoRA, GGUF Q4_K_M.",
    "interview-judge": "Answer scoring on the rubric: Qwen2.5-3B-Instruct + LoRA, GGUF Q4_K_M.",
    "interview-embed": "Resume and job description search: all-MiniLM-L6-v2 fine-tuned, GGUF F16.",
}


def find_model(name: str) -> tuple[Path, Path] | None:
    """(gguf, Modelfile) for an exported model, or None."""
    for modelfile in OUT.rglob(f"Modelfile.{name}"):
        m = re.search(r"^FROM\s+(.+)$", modelfile.read_text(encoding="utf-8"), re.M)
        if m and Path(m.group(1).strip()).exists():
            return Path(m.group(1).strip()), modelfile
        candidates = sorted(modelfile.parent.glob(f"{name}*.gguf"))
        if candidates:
            return candidates[0], modelfile
    return None


def portable_modelfile(modelfile: Path, gguf: Path) -> str:
    text = modelfile.read_text(encoding="utf-8")
    return re.sub(r"^FROM\s+.+$", f"FROM ./{gguf.name}", text, count=1, flags=re.M)


def model_card(found: dict[str, tuple[Path, Path]], repo: str) -> str:
    rows = "\n".join(f"| `{name}` | {MODELS[name]} | `{gguf.name}` |" for name, (gguf, _) in found.items())
    return f"""---
license: apache-2.0
tags: [gguf, ollama, interview]
---
# AI Mock Interview: fine-tuned local models

Small models fine-tuned for one job each in the AI Mock Interview app
(https://github.com/GeoJeffrey/RAG-and-Speech-Analysis-for-AI-Mock-Interviews). Trained only on
synthetic data written by teacher models; no participant data.

| Ollama name | What | File |
|---|---|---|
{rows}

**Optional.** The app works fully with the base models. Switch a fine-tuned model on only
where the evaluation in the repository (eval/, docs/RATING.md) shows it is better.

Install into Ollama: `python -m finetune.pull_hf --repo {repo}` in the app's repository
(downloads each folder and runs `ollama create`), then for example
`LLM_CHAT_MODEL=ollama/interview-chat` in `.env`.
"""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", help=f"Hugging Face repository id (default <you>/{REPO_NAME})")
    ap.add_argument("--only", nargs="+", choices=list(MODELS), help="publish only these models")
    ap.add_argument("--private", action="store_true", help="create the repository as private")
    ap.add_argument("--dry-run", action="store_true", help="list what would be uploaded, upload nothing")
    args = ap.parse_args(argv)

    found = {name: m for name in (args.only or MODELS) if (m := find_model(name))}
    for name in (args.only or MODELS):
        print(f"{name}: " + (f"{found[name][0]} ({found[name][0].stat().st_size / 2**30:.2f} GB)"
                             if name in found else "not exported, skipped"))
    if not found:
        print("Nothing to publish: export the models first (finetune/README.md).")
        return 1

    load_dotenv(ROOT / ".env")
    token = os.getenv("HF_TOKEN")
    if args.dry_run:
        print(f"Dry run: would upload to {args.repo or '<you>/' + REPO_NAME}" + ("" if token else " (HF_TOKEN not set)"))
        return 0
    if not token:
        print("Set HF_TOKEN in .env (a token with write access: https://huggingface.co/settings/tokens).")
        return 1
    try:
        from huggingface_hub import HfApi
    except ImportError:
        print("pip install huggingface_hub")
        return 1

    api = HfApi(token=token)
    repo = args.repo or f"{api.whoami()['name']}/{REPO_NAME}"
    api.create_repo(repo, private=args.private, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        card = Path(tmp) / "README.md"
        card.write_text(model_card(found, repo), encoding="utf-8")
        api.upload_file(path_or_fileobj=str(card), path_in_repo="README.md", repo_id=repo)
        for name, (gguf, modelfile) in found.items():
            mf = Path(tmp) / f"Modelfile.{name}"
            mf.write_text(portable_modelfile(modelfile, gguf), encoding="utf-8")
            api.upload_file(path_or_fileobj=str(mf), path_in_repo=f"{name}/Modelfile", repo_id=repo)
            print(f"uploading {gguf.name} ...", flush=True)
            api.upload_file(path_or_fileobj=str(gguf), path_in_repo=f"{name}/{gguf.name}", repo_id=repo)
    print(f"Published to https://huggingface.co/{repo}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
