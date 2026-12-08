"""Merge a LoRA adapter into its 16-bit base model without loading the model.

    finetune/.venv/Scripts/python -m finetune.merge_lora --adapter finetune/out/judge-3b/adapter \
        --base unsloth/Qwen2.5-3B-Instruct --out finetune/out/judge-3b/merged

The usual merge (load the model in 16-bit, merge, save) needs about twice the
model's size in RAM, which a 16 GB laptop with other programs open does not
have. Here the base weights are read one tensor at a time, the adapter's
update (scale * B @ A) is added to each targeted weight, and every layer is
written to its own small safetensors file with an index, so memory stays at
about one layer. The result is a normal Hugging Face folder that llama.cpp's
convert_hf_to_gguf.py reads.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
from collections import defaultdict
from pathlib import Path

if os.getenv("FT_CACHE_DIR"):   # optional: keep model downloads off a full system drive
    os.environ.setdefault("HF_HOME", os.path.join(os.environ["FT_CACHE_DIR"], "hf"))
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

_LORA = re.compile(r"^base_model\.model\.(?P<module>.+)\.lora_(?P<ab>[AB])\.weight$")
_LAYER = re.compile(r"\.layers\.(\d+)\.")


def lora_pairs(adapter_tensors: dict) -> dict[str, tuple]:
    """{base weight name: (A, B)} from PEFT adapter tensors."""
    parts: dict[str, dict] = defaultdict(dict)
    for key, tensor in adapter_tensors.items():
        m = _LORA.match(key)
        if m:
            parts[f"{m['module']}.weight"][m["ab"]] = tensor
    missing = [k for k, v in parts.items() if set(v) != {"A", "B"}]
    if missing:
        raise ValueError(f"adapter is missing A or B for {missing[:3]}")
    return {k: (v["A"], v["B"]) for k, v in parts.items()}


def lora_scale(config: dict) -> float:
    r, alpha = config["r"], config.get("lora_alpha", config["r"])
    return alpha / (r ** 0.5) if config.get("use_rslora") else alpha / r


def merged_weight(weight, a, b, scale: float):
    """W + scale * B @ A, computed in float32 and returned in W's dtype."""
    return (weight.float() + scale * (b.float() @ a.float())).to(weight.dtype)


def shard_of(name: str) -> str:
    m = _LAYER.search(name)
    return f"layer-{int(m.group(1)):03d}" if m else "other"


def base_index(base_dir: Path) -> dict:
    """The base model's {"weight_map": {tensor name: file}}: from its index when the
    weights are split over several files, else from the single model.safetensors."""
    index_file = base_dir / "model.safetensors.index.json"
    if index_file.exists():
        return json.loads(index_file.read_text(encoding="utf-8"))
    from safetensors import safe_open

    with safe_open(str(base_dir / "model.safetensors"), "pt") as f:
        return {"weight_map": {name: "model.safetensors" for name in f.keys()}}


def merge(adapter: Path, base_dir: Path, out: Path) -> dict:
    import torch  # noqa: F401
    from safetensors import safe_open
    from safetensors.torch import load_file, save_file

    config = json.loads((adapter / "adapter_config.json").read_text(encoding="utf-8"))
    pairs = lora_pairs(load_file(str(adapter / "adapter_model.safetensors")))
    scale = lora_scale(config)
    index = base_index(base_dir)
    by_shard: dict[str, list[str]] = defaultdict(list)
    for name in index["weight_map"]:
        by_shard[shard_of(name)].append(name)
    out.mkdir(parents=True, exist_ok=True)
    handles = {f: safe_open(str(base_dir / f), "pt") for f in set(index["weight_map"].values())}
    weight_map, merged = {}, 0
    for shard, names in sorted(by_shard.items()):
        tensors = {}
        for name in names:
            w = handles[index["weight_map"][name]].get_tensor(name)
            if name in pairs:
                w = merged_weight(w, *pairs[name], scale)
                merged += 1
            tensors[name] = w.contiguous()
        filename = f"model-{shard}.safetensors"
        save_file(tensors, str(out / filename), metadata={"format": "pt"})
        weight_map.update({n: filename for n in names})
        del tensors
    unused = sorted(set(pairs) - set(index["weight_map"]))
    if unused:
        raise ValueError(f"adapter targets weights not in the base model: {unused[:3]}")
    (out / "model.safetensors.index.json").write_text(json.dumps({"metadata": {}, "weight_map": weight_map}, indent=1),
                                                      encoding="utf-8")
    for f in base_dir.iterdir():
        if f.is_file() and not f.name.endswith(".safetensors") and f.name != "model.safetensors.index.json":
            shutil.copyfile(f, out / f.name)
    return {"merged_weights": merged, "lora_scale": scale, "files": len(by_shard)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--adapter", type=Path, required=True)
    ap.add_argument("--base", required=True, help="Hugging Face id or folder of the 16-bit base model")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    base = Path(args.base)
    if not base.exists():
        from huggingface_hub import snapshot_download

        base = Path(snapshot_download(args.base, allow_patterns=["*.json", "*.safetensors", "*.txt", "*.model"]))
    print(merge(args.adapter, base, args.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
