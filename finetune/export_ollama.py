"""Merge a LoRA adapter into its base model, quantise to GGUF Q4_K_M and
register it in Ollama.

    finetune/.venv/Scripts/python -m finetune.export_ollama \
        --adapter finetune/out/judge-3b/adapter --name interview-judge

1. Unsloth loads the base model in 16-bit with the adapter and saves the
   merged weights (safetensors) to <out>/merged.
2. `ollama create <name> --quantize q4_K_M` converts them to a Q4_K_M GGUF
   and registers the model, with a ChatML template (the format used in
   training), a 4,096-token context and the app's judge temperature.
3. The GGUF file is copied out of Ollama's store to <out>/<name>-q4_k_m.gguf.

Ollama does the GGUF conversion, so llama.cpp does not need to be built.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
from pathlib import Path

os.environ.setdefault("HF_HOME", "D:/Tools/ft-cache/hf")
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")       # the xet download protocol hangs on this network; plain HTTPS works

TEMPLATE = '''{{- range $i, $_ := .Messages }}
{{- $last := eq (len (slice $.Messages $i)) 1 -}}
<|im_start|>{{ .Role }}
{{ .Content }}{{ if not $last }}<|im_end|>
{{ end }}
{{- if and (ne .Role "assistant") $last }}<|im_end|>
<|im_start|>assistant
{{ end }}
{{- end }}'''


def modelfile(merged: Path, num_ctx: int, temperature: float) -> str:
    return (f"FROM {merged.resolve().as_posix()}\n"
            f'TEMPLATE """{TEMPLATE}"""\n'
            'PARAMETER stop "<|im_end|>"\n'
            'PARAMETER stop "<|im_start|>"\n'
            f"PARAMETER num_ctx {num_ctx}\n"
            f"PARAMETER temperature {temperature}\n")


def ollama() -> str:
    return shutil.which("ollama") or "D:/Tools/Ollama/ollama.exe"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--adapter", type=Path, help="LoRA adapter folder (from train.py)")
    ap.add_argument("--from-hf", metavar="REPO",
                    help="register a Hugging Face model as it is, no adapter (e.g. Qwen/Qwen2.5-3B-Instruct "
                         "as interview-judge-base), quantised the same way as the fine-tuned one")
    ap.add_argument("--name", required=True, help="Ollama model name, e.g. interview-judge")
    ap.add_argument("--out", type=Path, help="default: the adapter's parent folder")
    ap.add_argument("--num-ctx", type=int, default=4096)
    ap.add_argument("--temperature", type=float, default=0.2)
    ap.add_argument("--skip-merge", action="store_true", help="reuse <out>/merged")
    args = ap.parse_args(argv)
    if bool(args.adapter) == bool(args.from_hf):
        ap.error("give exactly one of --adapter or --from-hf")
    out = args.out or (args.adapter.parent if args.adapter else Path("finetune/out") / args.name)
    merged = out / "merged"

    if args.from_hf:
        from huggingface_hub import snapshot_download

        merged = Path(snapshot_download(args.from_hf, allow_patterns=["*.json", "*.safetensors", "*.txt", "merges.txt"]))
        out.mkdir(parents=True, exist_ok=True)
    elif not args.skip_merge:
        from unsloth import FastLanguageModel

        model, tokenizer = FastLanguageModel.from_pretrained(str(args.adapter), max_seq_length=args.num_ctx,
                                                             load_in_4bit=True)
        model.save_pretrained_merged(str(merged), tokenizer, save_method="merged_16bit")
        del model

    (out / "Modelfile").write_text(modelfile(merged, args.num_ctx, args.temperature), encoding="utf-8")
    subprocess.run([ollama(), "create", args.name, "-f", str(out / "Modelfile"), "--quantize", "q4_K_M"], check=True)

    shown = subprocess.run([ollama(), "show", args.name, "--modelfile"], capture_output=True, text=True,
                           encoding="utf-8", check=True).stdout
    blob = re.search(r"^FROM (.+)$", shown, re.M)
    if blob and Path(blob.group(1).strip()).exists():
        gguf = out / f"{args.name}-q4_k_m.gguf"
        shutil.copyfile(blob.group(1).strip(), gguf)
        print(f"GGUF: {gguf} ({gguf.stat().st_size / 2**30:.2f} GB)")
    print(f"Registered in Ollama as {args.name}. Use it with LLM_JUDGE_MODEL=ollama/{args.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
