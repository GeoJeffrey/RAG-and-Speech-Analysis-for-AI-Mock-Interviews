"""Export to Ollama as GGUF Q4_K_M, with llama.cpp's tools.

    # the base model (also the baseline for eval/judge_compare.py)
    finetune/.venv/Scripts/python -m finetune.export_ollama --base-only --name interview-judge-base
    # a fine-tuned adapter on top of it
    finetune/.venv/Scripts/python -m finetune.export_ollama --adapter finetune/out/judge-3b/adapter --name interview-judge

1. The base model's 16-bit weights (Hugging Face) are converted to GGUF with
   llama.cpp's convert_hf_to_gguf.py (it streams tensors, so it needs little
   RAM), then quantised to Q4_K_M with llama-quantize. Done once per base and
   kept in finetune/out/base/.
2. A LoRA adapter is merged into the 16-bit base with finetune/merge_lora.py,
   which streams one tensor at a time (a normal 16-bit merge needs more RAM
   than the laptop has free), then converted and quantised the same way. The
   16-bit intermediates are deleted as soon as they are used (D: is small).
   Current Ollama releases no longer accept LoRA adapters (Modelfile ADAPTER),
   so the adapter has to be merged.
3. `ollama create` registers the model with a ChatML template (the format used
   in training), a 4,096-token context and the app's judge temperature.

Needs llama.cpp (release b13045 or later) in LLAMA_CPP_DIR (bin\ and src\; default ./llama.cpp),
or set LLAMA_CPP_DIR; and `pip install -e <llama.cpp>/src/gguf-py` in the
training environment. Ollama's own --quantize cannot do this for Qwen2 models.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

if os.getenv("FT_CACHE_DIR"):   # optional: keep model downloads off a full system drive
    os.environ.setdefault("HF_HOME", os.path.join(os.environ["FT_CACHE_DIR"], "hf"))
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")       # the xet download protocol hangs on this network

LLAMA_CPP = Path(os.getenv("LLAMA_CPP_DIR", "llama.cpp"))
BASES = {"qwen2.5-3b": "unsloth/Qwen2.5-3B-Instruct", "qwen2.5-1.5b": "unsloth/Qwen2.5-1.5B-Instruct",
         "qwen3-4b": "unsloth/Qwen3-4B-Instruct-2507"}

TEMPLATE = '''{{- range $i, $_ := .Messages }}
{{- $last := eq (len (slice $.Messages $i)) 1 -}}
<|im_start|>{{ .Role }}
{{ .Content }}{{ if not $last }}<|im_end|>
{{ end }}
{{- if and (ne .Role "assistant") $last }}<|im_end|>
<|im_start|>assistant
{{ end }}
{{- end }}'''


def modelfile(base_gguf: Path, adapter_gguf: Path | None, num_ctx: int, temperature: float) -> str:
    lines = [f"FROM {base_gguf.resolve().as_posix()}"]
    if adapter_gguf is not None:
        lines.append(f"ADAPTER {adapter_gguf.resolve().as_posix()}")
    return "\n".join(lines) + "\n" + (
        f'TEMPLATE """{TEMPLATE}"""\n'
        'PARAMETER stop "<|im_end|>"\n'
        'PARAMETER stop "<|im_start|>"\n'
        f"PARAMETER num_ctx {num_ctx}\n"
        f"PARAMETER temperature {temperature}\n")


def ollama() -> str:
    return shutil.which("ollama") or "ollama"


def run(cmd: list[str]) -> None:
    print("+", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], check=True)


def hf_dir(repo: str) -> Path:
    from huggingface_hub import snapshot_download

    return Path(snapshot_download(repo, allow_patterns=["*.json", "*.safetensors", "*.txt", "*.model"]))


def base_gguf(repo: str, out_dir: Path) -> Path:
    """Q4_K_M GGUF of a Hugging Face model, made once and reused."""
    name = repo.split("/")[-1].lower()
    target = out_dir / f"{name}-q4_k_m.gguf"
    if target.exists():
        return target
    out_dir.mkdir(parents=True, exist_ok=True)
    f16 = out_dir / f"{name}-f16.gguf"
    run([sys.executable, LLAMA_CPP / "src" / "convert_hf_to_gguf.py", hf_dir(repo), "--outtype", "f16", "--outfile", f16])
    run([LLAMA_CPP / "bin" / "llama-quantize.exe", f16, target, "Q4_K_M"])
    f16.unlink()   # 6 GB; only the quantised file is kept
    return target


def merged_gguf(adapter: Path, repo: str, name: str) -> Path:
    """Merge the adapter (streaming), convert to GGUF and quantise to Q4_K_M."""
    from finetune.merge_lora import merge

    out = adapter.parent
    target = out / f"{name}-q4_k_m.gguf"
    merged, f16 = out / "merged", out / f"{name}-f16.gguf"
    print(merge(adapter, hf_dir(repo), merged), flush=True)
    try:
        run([sys.executable, LLAMA_CPP / "src" / "convert_hf_to_gguf.py", merged, "--outtype", "f16", "--outfile", f16])
    finally:
        shutil.rmtree(merged, ignore_errors=True)
    try:
        run([LLAMA_CPP / "bin" / "llama-quantize.exe", f16, target, "Q4_K_M"])
    finally:
        f16.unlink(missing_ok=True)
    return target


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--name", required=True, help="Ollama model name, e.g. interview-judge")
    ap.add_argument("--adapter", type=Path, help="LoRA adapter folder from train.py")
    ap.add_argument("--base-only", action="store_true", help="register the base model with no adapter")
    ap.add_argument("--base", default="qwen2.5-3b", help=f"one of {list(BASES)} or a Hugging Face id (16-bit weights)")
    ap.add_argument("--base-dir", type=Path, default=Path("finetune/out/base"))
    ap.add_argument("--num-ctx", type=int, default=4096)
    ap.add_argument("--temperature", type=float, default=0.2)
    args = ap.parse_args(argv)
    if bool(args.adapter) == args.base_only:
        ap.error("give --adapter or --base-only")
    if not (LLAMA_CPP / "bin" / "llama-quantize.exe").exists():
        raise SystemExit(f"llama.cpp not found in {LLAMA_CPP} (see this file's docstring)")
    repo = BASES.get(args.base, args.base)

    gguf = merged_gguf(args.adapter, repo, args.name) if args.adapter else base_gguf(repo, args.base_dir)
    out = args.adapter.parent if args.adapter else args.base_dir
    mf = out / f"Modelfile.{args.name}"
    mf.write_text(modelfile(gguf, None, args.num_ctx, args.temperature), encoding="utf-8")
    run([ollama(), "create", args.name, "-f", mf])
    print(f"Registered in Ollama as {args.name}: {gguf} (GGUF Q4_K_M, {gguf.stat().st_size / 2**30:.2f} GB). "
          f"Use it with LLM_JUDGE_MODEL=ollama/{args.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
