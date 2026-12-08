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
  merge_lora.py             merge a LoRA adapter into the 16-bit base, one tensor at a time
  export_ollama.py          GGUF Q4_K_M with llama.cpp, register in Ollama
  cache/                    every teacher reply (git-ignored)
  out/                      adapters, merged weights, GGUF files (git-ignored)
eval/judge_compare.py       step 3: compare judges on the human-rated answers
```

## 1. Training environment (once)

Python 3.11 in its own environment (the app's environment is 3.14, which PyTorch and Unsloth
do not support yet). Native Windows works: Unsloth runs with `triton-windows`. Model
downloads are several GB; to keep them off a full system drive, set `FT_CACHE_DIR` (the
scripts then use `$FT_CACHE_DIR/hf` as `HF_HOME`) and point the uv cache there too.

```bash
export FT_CACHE_DIR=/path/with/space UV_CACHE_DIR=/path/with/space/uv   # optional
uv venv -p 3.11 finetune/.venv
uv pip install -p finetune/.venv/Scripts/python.exe unsloth triton-windows "bitsandbytes>=0.45" pyyaml pydantic python-dotenv httpx pytest
# Unsloth pulls in a CPU-only PyTorch; replace it with the CUDA build of the same version:
uv pip install -p finetune/.venv/Scripts/python.exe "torch==2.14.1" torchvision \
    --index-url https://download.pytorch.org/whl/cu130 --reinstall-package torch --reinstall-package torchvision
```

For the export: llama.cpp release b13045 or later in `LLAMA_CPP_DIR` (default `./llama.cpp`), with the Windows
CPU build in `bin\` (for `llama-quantize.exe`) and the source in `src\` (for the converter
scripts), plus
`uv pip install -p finetune/.venv/Scripts/python.exe -e $LLAMA_CPP_DIR/src/gguf-py sentencepiece protobuf`.

Hugging Face's "xet" download protocol hung on the development network; the scripts set
`HF_HUB_DISABLE_XET=1`, which uses plain HTTPS. If native Windows fails, the same commands
work in WSL2 (Ubuntu) with `bin/python` paths.

## 2. Build the judge data

Needs `GROQ_API_KEY` in `.env` (the teacher is `groq/openai/gpt-oss-120b`).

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

| Variable | Default (Groq free tier, `openai/gpt-oss-120b`) |
|---|---|
| `TEACHER_RPM` | 30 requests/minute |
| `TEACHER_TPM` | 8,000 tokens/minute |
| `TEACHER_RPD` | 1,000 requests/day |
| `TEACHER_TPD` | 5,000,000 tokens/day (Groq does not report its daily token cap; the run stops when Groq says so) |

The teacher is `groq/openai/gpt-oss-120b` with `reasoning_effort: low` (Groq retired
Llama 3.3 70B). One judge call is about 550 tokens in and 350 out. A full run is about
5,800 calls: at 1,000 requests a day, about 6 days on the free tier if Groq's daily token
cap allows it, a few hours on a paid key. To get a usable set sooner, use fewer answers per
question (`--answers-per-question 5`) or fewer questions (`--max-questions`).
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

`--base qwen3-4b` trains Qwen3-4B-Instruct-2507 instead (it fits; see below).

## 4. Export to Ollama

```bash
finetune/.venv/Scripts/python -m finetune.export_ollama --base-only --name interview-judge-base   # once: the baseline
finetune/.venv/Scripts/python -m finetune.export_ollama --adapter finetune/out/judge-3b/adapter --name interview-judge
```

`merge_lora.py` merges the adapter into the 16-bit base one layer at a time; the usual merge
needs about twice the model's size in RAM, and it crashed on the laptop. llama.cpp then
converts the merged model to GGUF and quantises it to Q4_K_M, and `ollama create` registers
it (ChatML template as in training, 4,096 context, temperature 0.2). The 16-bit
intermediates are deleted as they are used; peak disk use is about 12 GB. Ollama cannot do
these steps itself for Qwen2 any more: its `--quantize` only makes its own formats and
rejects Qwen2, and it no longer accepts LoRA adapters.

## 5. Compare

```bash
python -m eval.judge_compare
```

See `eval/judge_compare.py`. It writes `eval/results/judge_compare.md` and `.csv` when it runs (not run yet: it needs the human ratings).
The app's judge role points at `ollama/interview-judge` only if it beats the base model.

## Measured on the development laptop

RTX 3060 Laptop (6 GB), 16 GB RAM with 2-4 GB free, native Windows, PyTorch 2.14.1 + CUDA
13.0, Unsloth 2026.12.

| | Qwen2.5-3B-Instruct | Qwen3-4B-Instruct-2507 |
|---|---|---|
| Peak GPU memory, 4,096-token examples, batch 1 | 2.98 GB | 3.80 GB |
| Time per optimiser step (2 examples, ~2,200 tokens each) | ~10 s | ~14 s |
| Estimated full training (1,350 examples, 2 epochs) | ~3.5-4 h | ~5 h |

- Export (streaming merge, GGUF, Q4_K_M, register): 6.5 minutes; 1.8-1.9 GB GGUF.
- `interview-judge-base` (plain Qwen2.5-3B, Q4_K_M) is registered as the baseline.
- First comparison run, on the 2 answers in `eval/gold/sample_gold.csv` only (not evidence):
  plain 3B QWK 0.87, MAE 0.5, 14.7 s per answer, 2.2 GB GPU; current 1.5B QWK -0.15,
  MAE 1.75, 8.0 s per answer, 1.2 GB GPU.

Still needed: the teacher's data (`GROQ_API_KEY`), then training, export, and a comparison
on the real human-rated answers.

### First trained judge (8 December 2026)

| | |
|---|---|
| Data | 400 examples (360 train, 40 validation, split by question); answers by gpt-oss-20b, scored by gpt-oss-120b (331) and, after its daily limit, qwen3.8-27b (69) |
| Label consistency | 39 answers re-scored: 78.5% of criterion scores identical, 97.4% within one point |
| Training | Qwen2.5-3B-Instruct, QLoRA r=16, 2 epochs, 90 steps, 22.7 minutes; train loss 0.685, validation loss 0.495 |
| Peak GPU memory | 3.87 GB |
| Export | GGUF Q4_K_M, 1.9 GB, registered as `ollama/interview-judge` (6 minutes) |
| `try_judge.py` | valid JSON with every criterion 5/5; criteria scored differently 5/5; 6-13 s per answer |

Not yet compared with human ratings; the app's judge stays unchanged until that comparison.

## The interviewer model (chat + question writing)

One small model for every fast-path call, so only one model sits in GPU memory during an
interview: writing questions (qgen), follow-up decisions, acknowledgements, and the panel
personas' voices.

```bash
python -m finetune.build_chat_data          # Groq: gpt-oss-120b (questions, follow-ups), gpt-oss-20b (profiles, acks)
finetune/.venv/Scripts/python -m finetune.train_chat
finetune/.venv/Scripts/python -m finetune.export_ollama --adapter finetune/out/chat-1.5b/adapter --name interview-chat --base qwen2.5-1.5b --temperature 0.6
finetune/.venv/Scripts/python -m finetune.export_ollama --base-only --name interview-chat-base --base qwen2.5-1.5b --temperature 0.6
python -m eval.chat_compare                 # 20 held-out sessions, base vs fine-tuned
```

- **Profiles.** The 8 sample profiles plus ~100 fictional ones written by gpt-oss-20b
  (`finetune/profiles.py`, saved in `finetune/data/profiles/generated.yaml`).
  `qa-automation-fresher` and `data-analyst-fresher` are held out of all training and
  used only for testing.
- **Examples** (`finetune/chat_data.py`), in the app's exact prompts: about 320 questions
  (one per required skill of a profile, random round type, a quarter in a panel persona's
  voice, half with a previous answer so the acknowledgement field is trained too), 240
  follow-up decisions on candidate answers of every quality (from the judge data), 240
  acknowledgements.
- **Filters** reject questions over 30 words, two-part questions (two '?' or "and also"),
  questions whose grounding quote is not in the resume or JD, and acknowledgements that
  praise, score, ask a question, run over 20 words or mention nothing from the answer.
  `finetune/data/chat/stats.json` has the rejection rate per kind and reason.
- **Comparison** (`eval/chat_compare.py`): question length, single-part rate, grounding
  rate, relevance 1-5 rated by gpt-oss-120b, agreement with the teacher's follow-up
  decisions, first-token time and tokens/s. This automatic comparison is a screen: it
  needs relevance and single-part rate both higher and the first token at most 20% slower.
- **Switch rule (final, human-rated).** Both models' questions from the 20 held-out
  sessions go into the blind RQ1 rating sheets, mixed with the app's questions, so raters
  do not know which model (or the bank) wrote a question
  (`python -m eval.question_relevance export --blind --round rq1 --include-compare
  eval/results/chat_compare.csv`; see `docs/RATING.md`). The app switches `chat` and `qgen`
  to `ollama/interview-chat` **only if its mean human RQ1 relevance is higher than
  `interview-chat-base`'s and the 95% bootstrap interval of the difference is above 0**
  (`python -m eval.question_relevance report --key ...` prints the decision).

### Training run (8 December 2026)

| | |
|---|---|
| Data | 591 examples (496 train, 95 validation, split by profile): 135 questions, 216 follow-up decisions, 240 acknowledgements; 86 in a panel persona's voice. Teachers: gpt-oss-120b (questions, follow-ups), gpt-oss-20b (profiles, acknowledgements). The build stopped below the ~800 target when every key reached gpt-oss-120b's daily limit |
| Filter rejection rate | questions 49%, follow-ups 19%, acknowledgements 20% (`finetune/data/chat/stats.json`) |
| Training | Qwen2.5-1.5B-Instruct, QLoRA r=16, 2 epochs, 124 steps, 41 minutes (the laptop was on battery for the first 20, which capped the GPU at 20 W); train loss 1.19 at the start, 0.727 averaged over the run, about 0.53 at the end; validation loss 0.805 after epoch 1, 0.792 after epoch 2 |
| Peak GPU memory | 2.46 GB |
| Export | GGUF Q4_K_M, 0.99 GB, registered as `ollama/interview-chat`; the untrained base as `ollama/interview-chat-base` |

Validation loss barely moved in the second epoch while train loss kept falling, so a third
epoch would mostly memorise.

### Comparison (8 December 2026): the app keeps its current interviewer

20 held-out sessions on the 2 held-out sample profiles, up to 4 questions each, through the
app's own question path. **Relevance was rated by gpt-oss-20b, not the planned gpt-oss-120b**:
every key had reached gpt-oss-120b's daily limit, and the comparison had to run before the
day's interviews. Follow-up agreement is measured against the same gpt-oss-20b. Both models
were unloaded from Ollama afterwards.

| | base (`interview-chat-base`) | fine-tuned (`interview-chat`) |
|---|---|---|
| questions written (of 80) | 69 | 80 |
| question-writer failures (app falls back to the question bank) | 11 | 0 |
| mean words per question | 19.0 | 19.2 |
| single-part rate | 1.00 | 1.00 |
| grounded in the resume or JD | 4.3% | 95% |
| mean relevance 1-5 (gpt-oss-20b) | 3.49 | 4.21 |
| follow-up agreement with the teacher (60 answers) | 71.7% | 68.3% |
| first-token time | 0.379 s | 0.350 s |
| tokens per second | 80.2 | 70.8 |
| GPU memory | 1.27 GB | 1.27 GB |

Decision by the rule: **not switched**. Relevance is higher and latency is within 20%, but
the single-part rate is 1.00 for both, so it is not higher. The fine-tuned model is clearly
better at writing grounded, relevant questions and never fails, while its follow-up
decisions agree slightly less often with the teacher; the rule was fixed in advance, so
`chat` and `qgen` stay on their current models. Full table: `eval/results/chat_compare.md`,
per-question rows in `.csv`.

The final decision is the human one above: the 80 + 69 questions are in the blind RQ1
sheets, and `interview-chat` is switched on only if human relevance is higher with the 95%
interval of the difference above 0. Until those ratings are in, it stays off.

## The embedding model

```bash
python -m finetune.build_embed_data          # Groq: gpt-oss-20b
finetune/.venv/Scripts/python -m finetune.train_embed
finetune/.venv/Scripts/python -m eval.retrieval_compare --model base=sentence-transformers/all-MiniLM-L6-v2 --model tuned=finetune/out/embed-minilm
finetune/.venv/Scripts/python -m finetune.export_embed      # -> ollama/interview-embed
python apps/api/reindex_embeddings.py                        # after switching LLM_EMBED_MODEL
```

- **Pairs** (`finetune/embed_data.py`): (JD requirement or interviewer question, the resume
  line that answers it) plus a hard negative, another line of the same resume. The teacher
  reads each profile once; every line number it returns is checked.
- **Held out:** the same 2 sample profiles (`test.jsonl`), and one in five generated profiles
  (`test_extra.jsonl`) so the test corpus has realistic distractors.
- **Model:** the app's current `all-minilm` is all-MiniLM-L6-v2 (384 dimensions), fine-tuned
  with MultipleNegativesRankingLoss in sentence-transformers. It keeps 384 dimensions, so the
  local SQLite database needs only a re-embed. A Postgres deployment configured for 768
  dimensions (`nomic-embed-text`, `EMBED_DIM` in `apps/api/app/models.py`) would need its
  vector column changed first.
- **Serving:** llama.cpp converts it to GGUF and Ollama serves it as `ollama/interview-embed`
  through the same `/v1/embeddings` call.
- **Comparison** (`eval/retrieval_compare.py`): recall@5 and MRR, dense only and hybrid with
  BM25, base vs fine-tuned, on both held-out query sets, with 95% bootstrap intervals (2,000
  resamples of the queries) and a paired bootstrap interval for the difference. The 2 sample
  profiles give only 16 queries, so the 289 queries from held-out generated profiles are
  reported too. Switched only if the fine-tuned model wins on both sets: higher recall@5 and
  higher MRR with hybrid retrieval, as the app searches.

### Result (8 December 2026): the app keeps the base model

| | |
|---|---|
| Data | 1,308 training pairs from 84 profiles (teacher gpt-oss-20b); held out: 16 pairs from the 2 sample profiles, 289 from 20 generated profiles |
| Training | all-MiniLM-L6-v2, MultipleNegativesRankingLoss with the hard negative, 3 epochs, batch 32, 123 steps, 10 seconds; final train loss 0.876 |
| Peak GPU memory | 0.98 GB |
| Export | GGUF F16, registered as `ollama/interview-embed` (not switched on) |

Hybrid retrieval (as in the app), corpus of 140 resume lines; brackets are 95% bootstrap intervals:

| Query set | Model | recall@5 | MRR |
|---|---|---|---|
| sample profiles (16) | base | 0.812 [0.625, 1.0] | 0.649 [0.443, 0.839] |
| sample profiles (16) | fine-tuned | 0.625 [0.375, 0.875] | 0.627 [0.409, 0.829] |
| generated profiles (289) | base | 0.727 [0.671, 0.779] | 0.612 [0.564, 0.661] |
| generated profiles (289) | fine-tuned | 0.747 [0.696, 0.796] | 0.630 [0.586, 0.679] |

Fine-tuned minus base (paired bootstrap): on the sample profiles recall@5 -0.187
[-0.375, 0.0] and MRR -0.022 [-0.090, +0.041]; on the generated profiles recall@5 +0.020
[+0.003, +0.042] and MRR +0.018 [-0.001, +0.037]. Dense-only retrieval on the generated
profiles gains more (recall@5 +0.055 [+0.028, +0.087]), but BM25 already finds much of it.

The fine-tuned model is slightly better on profiles that look like its training data and
worse on the two hand-written sample profiles; with only 16 queries that loss is uncertain,
but the rule needs a win on both sets, so the app keeps `all-minilm` and no re-index is
needed. Full tables: `eval/results/retrieval_compare.md` and `.csv`.

Whisper is not fine-tuned: see `docs/FUTURE_WORK.md`.
