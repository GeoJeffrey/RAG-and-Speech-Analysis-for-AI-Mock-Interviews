import asyncio
import math
from pathlib import Path

import pytest

from eval.metrics import agreement_report, mae, quadratic_weighted_kappa, spearman

GOLD = Path(__file__).resolve().parents[1] / "eval" / "gold" / "sample_gold.csv"


def test_qwk_known_values():
    assert quadratic_weighted_kappa([1, 2, 3, 4, 5], [1, 2, 3, 4, 5]) == pytest.approx(1.0)
    assert quadratic_weighted_kappa([1, 5, 1, 5], [5, 1, 5, 1]) < 0
    near = quadratic_weighted_kappa([1, 2, 3, 4, 5], [2, 2, 3, 4, 4])
    far = quadratic_weighted_kappa([1, 2, 3, 4, 5], [5, 4, 3, 2, 1])
    assert near > 0.7 > far


def test_spearman_handles_ties_and_mae():
    assert spearman([1, 2, 2, 3], [10, 20, 20, 30]) == pytest.approx(1.0)
    assert mae([1, 2, 3], [2, 2, 5]) == pytest.approx(1.0)
    assert math.isnan(spearman([1, 1, 1], [1, 2, 3]))


def test_agreement_report_shape():
    r = agreement_report([1, 2, 3, 4, 5, 3], [1, 2, 4, 4, 5, 3])
    assert {"qwk", "qwk_ci_low", "qwk_ci_high", "spearman", "mae", "n"} <= set(r)
    assert r["qwk_ci_low"] <= r["qwk"] <= r["qwk_ci_high"]


def test_run_eval_end_to_end_with_fake_judge(monkeypatch, tmp_path, make_client):
    import eval.run_eval as run_eval
    from core.scoring import rubric_for

    from .conftest import chat_reply

    def handler(url, body):
        prompt = body["messages"][-1]["content"]
        qtype = "technical" if "process and a thread" in prompt else "behavioural"
        score = 2 if qtype == "technical" else 5
        return chat_reply({"criteria": [{"name": c.name, "score": score, "evidence": "", "reason": ""}
                                        for c in rubric_for(qtype).criteria]})

    client, _ = make_client(handler)
    monkeypatch.setattr(run_eval, "LLMClient", lambda cfg: client)
    monkeypatch.setattr(run_eval, "RUNS_DIR", tmp_path)
    summary = asyncio.run(run_eval.run(GOLD, samples=1, label="test", limit=None))
    assert summary["items"] == 2 and summary["failed_items"] == 0
    assert summary["ai_vs_human"]["n"] == 4
    assert summary["human_vs_human"]["n"] == 4
    assert Path(summary["output_file"]).exists()
