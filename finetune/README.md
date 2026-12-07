# Fine-tuning task-specific local models

Small local models fine-tuned for one job each, so the app can run well on a laptop GPU
(6 GB). First target: the **answer judge** (`interview-judge`), which scores answers on the
rubric. The current general 1.5B model gives every criterion of an answer the same score.

Everything here runs without the API server. The training data is synthetic: an API
"teacher" model writes and scores answers. **Human-rated answers (`eval/gold/`,
`eval/ratings/`) are test data only**; the data builder and the trainer both refuse to run
if any of those answers appears in the training files.

```
finetune/
  samples/profiles.yaml     8 fictional resumes + job descriptions (role, level, skills)
  teacher.py                teacher client: disk cache, rate limits, daily budget, no fallbacks
  judge_data.py             pure functions: answer specs, agreement filter, targets, checks, split
  build_judge_data.py       step 1: build finetune/data/judge/{train,val}.jsonl + stats.json
  train.py                  QLoRA training with Unsloth (any task)
  train_judge.py            step 2: train the judge (Qwen2.5-3B-Instruct)
  export_ollama.py          merge, quantise to GGUF Q4_K_M, register in Ollama
  cache/                    every teacher reply (git-ignored)
  out/                      adapters, merged weights, GGUF files (git-ignored)
eval/judge_compare.py       step 3: compare judges on the human-rated answers
```

## 1. Training environment (once)

Python 3.11 in its own environment (the app's environment is 3.14, which PyTorch and Unsloth
do not support yet). Native Windows works: Unsloth runs with `triton-windows`. On the
development laptop the C: drive is full, so caches go to `D:\Tools\ft-cache`.

```bash
export UV_CACHE_DIR=D:/Tools/ft-cache/uv TMP=D:/Tools/ft-cache/tmp TEMP=D:/Tools/ft-cache/tmp HF_HOME=D:/Tools/ft-cache/hf
uv venv -p 3.11 finetune/.venv
uv pip install -p finetune/.venv/Scripts/python.exe torch torchvision --index-url https://download.pytorch.org/whl/cu124
uv pip install -p finetune/.venv/Scripts/python.exe unsloth triton-windows "bitsandbytes>=0.45" pyyaml pydantic python-dotenv httpx
```

If native Windows fails, the same commands work in WSL2 (Ubuntu) with `bin/python` paths.

## 2. Build the judge data

Needs `GROQ_API_KEY` in `.env` (the teacher is `groq/llama-3.3-70b-versatile`).

```bash
python -m finetune.build_judge_data --plan     # questions, answers, calls, tokens, days
python -m finetune.build_judge_data            # run; rerun any time to resume
```

- Questions: the 93 bank questions plus ~92 written by the teacher with the app's own
  question prompt, from each profile's job skills (2 per skill).
- Answers: 10 per question, quality levels 1-5 twice, in varied styles: short, rambling,
  confidently wrong, partly right, Indian-English phrasing, with fillers, transcript-like
  with no punctuation, structured STAR, conversational. Wrong and partly-right styles are
  only used for levels 1-3.
- Scores: the app's judge prompt (`core/scoring/judge.py`), with the job context built the
  way the app builds it, 3 samples each. An answer is kept only if every criterion's
  samples are within 1 point. The target is the app's JSON: median score per criterion,
  a quote that really appears in the answer (or empty), the reason, the hint and the feedback.
- Output: `finetune/data/judge/train.jsonl` and `val.jsonl` (90/10, **split by question**,
  so no question is on both sides), and `stats.json` with the score distribution per
  criterion, rejections and teacher usage.

**Rate limits.** Every call is cached, so rerunning never pays twice. Calls are paced to the
per-minute limits, and the run stops cleanly when the day's budget is used up. Set the
limits for your key in `.env`:

| Variable | Default (Groq free tier, llama-3.3-70b) |
|---|---|
| `TEACHER_RPM` | 30 requests/minute |
| `TEACHER_TPM` | 12,000 tokens/minute |
| `TEACHER_TPD` | 100,000 tokens/day |
| `TEACHER_RPD` | 1,000 requests/day |

A full run is about 5,800 calls and 9M tokens: around 90 days on the free tier, a few hours
and a few dollars on a paid key. To get a usable set sooner on the free tier, use fewer
answers per question (`--answers-per-question 5`) and fewer questions (`--max-questions`).
Training can start from whatever has been built, and continue when more data arrives.

`--teacher` takes any `provider/model` from `config/models.yaml`. A local model works for
checking the pipeline (`--teacher ollama/qwen2.5:1.5b --max-questions 3`), but its data is
not good enough to train on.

## 3. Train the judge

```bash
finetune/.venv/Scripts/python -m finetune.train_judge
```

QLoRA on `unsloth/Qwen2.5-3B-Instruct-bnb-4bit`: 4-bit base, LoRA rank 16 on all linear
layers, sequence length 4,096, batch size 1 with gradient accumulation 8 (effective 8),
Unsloth gradient checkpointing, 2 epochs, learning rate 2e-4 (cosine), loss on the
assistant's JSON only. Writes `finetune/out/judge-3b/adapter/` and `train_report.json`
(examples, steps, time, train and validation loss, peak GPU memory).

`--base qwen3-4b` tries Qwen3-4B; see the results below for whether it fits.

## 4. Export to Ollama

```bash
finetune/.venv/Scripts/python -m finetune.export_ollama --adapter finetune/out/judge-3b/adapter --name interview-judge
```

Merges the adapter into the 16-bit base, then `ollama create --quantize q4_K_M` turns it
into a Q4_K_M GGUF and registers `interview-judge` (ChatML template as in training, 4,096
context, temperature 0.2). The GGUF file is also copied to `finetune/out/judge-3b/`.

## 5. Compare

```bash
python -m eval.judge_compare
```

See `eval/judge_compare.py`. Results: `eval/results/judge_compare.md` and `.csv`.
The app's judge role points at `ollama/interview-judge` only if it beats the base model.
