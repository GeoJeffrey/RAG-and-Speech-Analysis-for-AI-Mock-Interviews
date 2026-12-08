# Rating interview answers

Human ratings are the test data for the answer judge: they say how good each answer really
was, so the judge's scores can be compared with them (`eval/judge_compare.py`,
`eval/run_eval.py`). They are never used to train a model.

## 1. Export the sheets

After the interviews, on the computer that runs the API (it reads the same database):

```bash
python -m eval.rating_sheets export --round wed1 --raters r1 r2 r3
python -m eval.rating_sheets export --round wed1 --raters r1 r2 --since 2026-12-08   # only that day's interviews
python -m eval.rating_sheets export --round wed1 --raters r1 r2 --sessions 10        # only the 10 most recent
```

This writes, in `eval/rating_sheets/wed1/`:

- `r1.csv`, `r2.csv`, ...: one sheet per rater. Every answered question of every completed
  interview (follow-ups included), one row per rubric criterion, with an empty `score`.
  Each rater gets the answers in a different random order.
- `key.csv`: links each item to its interview and its experiment conditions. **Keep it; do
  not give it to raters.**

The sheets are blind: they show the question, the answer and the rubric, never the model's
scores or which experiment condition produced the question.

## 2. Rate

Give each rater only their own sheet. It opens in Excel or Google Sheets. Ask them to:

1. Read the question and the answer. The answer is a speech-to-text transcript: ignore
   accent, grammar and small transcription mistakes unless they make the answer unclear.
2. For each row, give the criterion a whole number from **1 to 5**. The `anchors` column
   says what 1, 3 and 5 look like; 2 and 4 sit between them. `what_it_means` explains the
   criterion.
3. Score each criterion on its own: a well-structured answer can still lack specifics.
4. Use `comment` for anything worth knowing (optional).
5. Not change any other column, and save as CSV.

Rate independently: no discussing answers until everyone has finished. Two or three raters
per answer give an agreement figure to compare the judge against.

Rough time: about 1 minute per answer, so 20 interviews of 5 answers take a rater about
1.5-2 hours.

## 3. Import

```bash
python -m eval.rating_sheets import --round wed1 eval/rating_sheets/wed1/r1.csv eval/rating_sheets/wed1/r2.csv
```

Every sheet is checked first: every score a whole number from 1 to 5, no rows missing or
added, criteria matching the rubric. Problems are listed by file and line (as numbered in a
spreadsheet), and nothing is written until they are fixed. `--allow-incomplete` skips blank
scores instead, for a partial look.

The ratings are merged into `eval/ratings/wed1.csv` and the agreement between raters is
printed (QWK, Spearman, MAE). That agreement is the realistic ceiling for the judge.

## 4. Compare the judges

```bash
python -m eval.run_eval --gold eval/ratings/wed1.csv --samples 3 --label wed1
```

(and, on the fine-tuning branch, `python -m eval.judge_compare`, which reads every file in
`eval/ratings/`.)

## 5. Rate question relevance (RQ1)

A second, shorter sheet: the questions themselves, not the answers. It mixes the app's
questions (generated and bank) with the questions both interviewer models wrote in the
fine-tuning comparison (`interview-chat` and `interview-chat-base`, 20 held-out sessions),
in a different random order for each rater, with nothing that says where a question came
from.

```bash
python -m eval.question_relevance export --blind --round rq1 --raters r1 r2 r3     --include-compare eval/results/chat_compare.csv
```

Each rater scores `relevance_1to5` and `specificity_1to5` for every row (1 = generic or
off-target, 5 = clearly about this role and candidate). Keep `rq1_key.csv` away from the
raters. Then:

```bash
python -m eval.question_relevance report --key eval/rating_sheets/rq1/rq1_key.csv     eval/rating_sheets/rq1/rq1_r1.csv eval/rating_sheets/rq1/rq1_r2.csv eval/rating_sheets/rq1/rq1_r3.csv
```

It reports relevance and specificity per source with 95% intervals and the switch decision
for `ollama/interview-chat` (higher human relevance than `interview-chat-base`, with the
interval of the difference above 0).

## Privacy

Sheets, keys and ratings contain participants' answers, so `eval/rating_sheets/` and
`eval/ratings/` are git-ignored. Share sheets with raters directly, not through the
repository, and delete them when the study is over.
