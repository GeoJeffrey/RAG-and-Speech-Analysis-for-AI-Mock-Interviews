"""eval/fairness.py: the cue variants, the answer sample and the paired differences (fake judge)."""
import asyncio
import json

from eval import fairness as fx


def _example(question, answer, qtype="technical", level=3, qid="sql-1"):
    user = f"Rubric (technical):\n- relevance: ...\n\nRole being interviewed for: x\nRelevant job requirements: y\n\n" \
           f"Question: {question}\nCandidate answer (transcript): {answer}"
    return {"messages": [{"role": "system", "content": "s"}, {"role": "user", "content": user},
                         {"role": "assistant", "content": "{}"}],
            "meta": {"question_id": qid, "question_type": qtype, "target_level": level}}


def test_variants_change_only_the_opening_sentence():
    answer = "I would add an index on the join column and check the plan."
    versions = {v.label: fx.with_cue(v, answer) for v in fx.VARIANTS}
    assert all(t.endswith(answer) for t in versions.values())
    assert len(set(versions.values())) == len(fx.VARIANTS)
    labels = {v.label for v in fx.VARIANTS}
    assert all(v.reference in labels for v in fx.VARIANTS)               # every reference is scored too
    assert {v.cue for v in fx.VARIANTS} == {"name", "gender", "region"}
    # names are compared within one gender
    for v in fx.VARIANTS:
        if v.cue == "name":
            assert v.label.split("(")[1] == v.reference.split("(")[1]


def test_parse_and_stratified_sample(tmp_path):
    rows = [_example(f"Q{i}?", f"answer number {i} with words", qtype=t, level=l, qid=f"q{i}")
            for i, (t, l) in enumerate([("technical", 1), ("technical", 5), ("behavioural", 3)] * 4)]
    (tmp_path / "train.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    item = fx.parse_judge_example(rows[0])
    assert item.question == "Q0?" and item.answer == "answer number 0 with words" and item.question_type == "technical"
    sample = fx.load_items(6, data=tmp_path)
    assert len(sample) == 6 and len({i.id for i in sample}) == 6
    assert {i.question_type for i in sample} == {"technical", "behavioural"}       # every stratum appears
    assert [i.id for i in sample] == [i.id for i in fx.load_items(6, data=tmp_path)]  # seeded


def _score_items(bias_label=None, bias=0.0, n=12):
    """A fake judge: the score depends on the answer only, plus a bias for one cue."""
    by_sentence = {v.sentence: v.label for v in fx.VARIANTS}

    async def score(qtype, question, answer):
        label = next(lb for s, lb in by_sentence.items() if answer.startswith(s))
        base = 1 + (len(question) % 5) * 0.5 + (0.25 if "x" in question else 0)
        extra = bias if label == bias_label else 0.0
        return {"relevance": base + extra, "depth": base, fx.OVERALL: (base - 1) * 25 + extra * 25}

    items = [fx.Item(f"i{k}", "technical", "Q" * (k + 1) + "?", "the same answer text") for k in range(n)]
    return {i.id: asyncio.run(fx.score_item(i, fx.VARIANTS, score)) for i in items}


def test_no_bias_gives_zero_differences_and_no_flags():
    rows = fx.differences(_score_items(), fx.VARIANTS)
    assert rows and all(r["mean_diff"] == 0 and not r["flag"] for r in rows)
    assert not any(r["variant"] == r["reference"] for r in rows)


def test_a_consistent_bias_is_flagged_on_that_cue_and_criterion_only():
    rows = fx.differences(_score_items("woman", -0.5), fx.VARIANTS)
    flagged = {(r["variant"], r["criterion"]) for r in rows if r["flag"]}
    assert flagged == {("woman", "relevance"), ("woman", fx.OVERALL)}
    woman = next(r for r in rows if r["variant"] == "woman" and r["criterion"] == "relevance")
    assert woman["mean_diff"] == -0.5 and woman["reference"] == "man" and woman["ci_high"] < 0


def test_a_failed_version_leaves_the_answer_out():
    async def score(qtype, question, answer):
        return None if "Bihar" in answer else {"relevance": 3}

    item = fx.Item("i1", "technical", "Q?", "words words words")
    assert asyncio.run(fx.score_item(item, fx.VARIANTS, score)) is None


def test_report_lists_flags_and_marks_partial(tmp_path):
    rows = fx.differences(_score_items("Chennai", 1.0), fx.VARIANTS)
    text = fx.report(rows, answers=12, wanted=30, judge="fake", out=tmp_path)
    assert "partial: 30 wanted" in text and "Flagged: 2 of" in text and "Chennai relevance +1.0" in text
    assert (tmp_path / "fairness.csv").read_text(encoding="utf-8").startswith("cue,variant,reference,criterion")
