"""Serve the fine-tuned embedding model through Ollama, like the app's current one.

    finetune/.venv/Scripts/python -m finetune.export_embed     # finetune/out/embed-minilm -> ollama/interview-embed

llama.cpp's convert_hf_to_gguf.py turns the sentence-transformers model (a BERT
encoder with mean pooling) into a GGUF file (F16; it is only ~45 MB), and
`ollama create` registers it. The app then uses it through the same
/v1/embeddings call (LLM_EMBED_MODEL=ollama/interview-embed); vectors keep 384
dimensions. After switching, re-embed the stored chunks:
    python apps/api/reindex_embeddings.py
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

LLAMA_CPP = Path(os.getenv("LLAMA_CPP_DIR", "D:/Tools/llama.cpp"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", type=Path, default=Path("finetune/out/embed-minilm"))
    ap.add_argument("--name", default="interview-embed")
    args = ap.parse_args(argv)
    gguf = args.model / f"{args.name}-f16.gguf"
    subprocess.run([sys.executable, str(LLAMA_CPP / "src" / "convert_hf_to_gguf.py"), str(args.model),
                    "--outtype", "f16", "--outfile", str(gguf)], check=True)
    mf = args.model / f"Modelfile.{args.name}"
    mf.write_text(f"FROM {gguf.resolve().as_posix()}\n", encoding="utf-8")
    ollama = shutil.which("ollama") or "D:/Tools/Ollama/ollama.exe"
    subprocess.run([ollama, "create", args.name, "-f", str(mf)], check=True)
    body = json.dumps({"model": args.name, "input": ["Built a REST API in FastAPI"]}).encode()
    data = json.loads(urllib.request.urlopen(urllib.request.Request(
        "http://localhost:11434/v1/embeddings", data=body, headers={"Content-Type": "application/json"}), timeout=120).read())
    print(f"Registered {args.name} ({gguf.stat().st_size / 2**20:.0f} MB); embedding dimensions: "
          f"{len(data['data'][0]['embedding'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
