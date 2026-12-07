"""finetune/merge_lora.py: the LoRA maths and adapter key mapping (needs torch;
skipped where it is not installed, e.g. the app's CI job)."""
import pytest

torch = pytest.importorskip("torch")

from finetune.merge_lora import lora_pairs, lora_scale, merged_weight, shard_of  # noqa: E402


def test_merge_matches_peft_formula():
    torch.manual_seed(0)
    w = torch.randn(6, 4, dtype=torch.bfloat16)
    a, b = torch.randn(2, 4), torch.randn(6, 2)
    out = merged_weight(w, a, b, 0.5)
    assert out.dtype == torch.bfloat16
    assert torch.allclose(out.float(), (w.float() + 0.5 * b @ a).to(torch.bfloat16).float())


def test_adapter_keys_map_to_base_weights_and_scale():
    t = torch.zeros(1)
    pairs = lora_pairs({"base_model.model.model.layers.3.mlp.up_proj.lora_A.weight": t,
                        "base_model.model.model.layers.3.mlp.up_proj.lora_B.weight": t})
    assert list(pairs) == ["model.layers.3.mlp.up_proj.weight"]
    assert lora_scale({"r": 16, "lora_alpha": 16}) == 1.0
    assert lora_scale({"r": 16, "lora_alpha": 32, "use_rslora": True}) == 8.0
    assert shard_of("model.layers.12.self_attn.q_proj.weight") == "layer-012" and shard_of("lm_head.weight") == "other"
    with pytest.raises(ValueError):
        lora_pairs({"base_model.model.model.layers.0.mlp.up_proj.lora_A.weight": t})
