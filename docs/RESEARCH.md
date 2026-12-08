# Research: questions, study design and evaluation

The app is also a research platform for a thesis on AI mock interviews. Four research
questions, each with its own harness in `eval/`:

| | Question | Harness | Status |
|---|---|---|---|
| RQ1 | Are generated questions more relevant and specific than hand-written bank questions, and does retrieval (resume and job description context) help? | `eval/question_relevance.py`, blind human ratings (`docs/RATING.md`) | needs the study's human ratings |
| RQ2 | How well do the AI judge's rubric scores agree with human raters, compared with human-human agreement? | `eval/run_eval.py`, `eval/metrics.py` | needs the study's human ratings |
| RQ3 | Does the adaptive interviewer find a candidate's weak skills in fewer questions than a fixed order? | `eval/simulate.py` (simulated candidates) | done: `eval/results/simulate.md`, `eval/results/simulate_hard.md` |
| RQ4 | Does telling the judge how an answer was spoken bring its scores closer to human raters? | `eval/speech_ablation.py` | needs the study's human ratings |

Also: score fairness across groups (`eval/fairness.py`), speech-to-text accuracy
(`eval/speech_wer.py`, `docs/SPEECH_EVAL.md`), retrieval quality (`eval/retrieval_compare.py`,
`eval/results/retrieval_compare.md`) and the interviewer models (`eval/chat_compare.py`,
`eval/results/chat_compare.md`).

Human-rated data (participants' answers, ratings, consent records) is never in this
repository; only the code and the synthetic or simulated results are.

## Running the evaluation

Running interviews with participants: set `STUDY_MODE=1`. Each participant reads and accepts
`data/consent.md` (fill in the researcher and supervisor contact lines first) before their first
interview; the accepted version and time are stored. Withdrawal is "Delete account and data".
Study mode also assigns each participant an experiment condition at their first interview
(`STUDY_FACTORS`, default question source x retrieval mode = 4 conditions), always the least-used one
with ties broken by a shuffled order per block, and keeps it for all their interviews; participants are
not told which. `python -m eval.study_status` shows how participants are spread over the conditions.

Human ratings of real interview answers: export blind rating sheets, rate, and import them
with `eval/rating_sheets.py` (see [RATING.md](RATING.md)).

1. Collect answers and have at least two people rate each one on the rubric criteria.
   Save them as `eval/gold/<name>.csv` (see `eval/gold/sample_gold.csv` for the columns).
2. Run the judge and compare with the humans:

```bash
python -m eval.run_eval --gold eval/gold/my_gold.csv --samples 3 --label local-9b
LLM_JUDGE_MODEL=groq/openai/gpt-oss-120b python -m eval.run_eval --gold eval/gold/my_gold.csv --label groq-120b
```

Each run reports quadratic weighted kappa (with a bootstrap 95% CI), Spearman and MAE for
AI vs human, alongside human vs human agreement as the ceiling, and saves full results in
`eval/runs/`. The fixed vs adaptive policies are switched per session (`policy` field).

Two more per-session switches drive the ablations; both are stored on the session and on
every score row:

- `retrieval_mode`: `hybrid` (default) or `none`. With `none`, the interviewer gets no resume
  context when phrasing or writing questions, and the judge gets no job-description context.
- `judge_mode`: `rubric` (default) or `plain`. `plain` is the baseline: one holistic 1-10 score,
  no rubric, no evidence, one sample (stored as a single `overall` criterion).

The same baseline runs on the gold set with `python -m eval.run_eval --gold ... --judge-mode plain`.
Its overall score is mapped to 1-5 and compared with each item's mean human score.

`question_source` is `generated` (default) or `bank` (hand-written questions only, the RQ1
baseline). Each turn records where its text came from (`generated`, `bank`, or `fallback`
when generation failed) and the resume/JD words it was based on. For RQ1, export questions
for human rating and summarise the ratings (mean and bootstrap 95% CI per source and per
retrieval mode):

```bash
python -m eval.question_relevance export --sessions 40 --out eval/gold/questions.csv
python -m eval.question_relevance report eval/gold/questions_r1.csv eval/gold/questions_r2.csv
```

