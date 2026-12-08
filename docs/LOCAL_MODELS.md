# Local model usage

What runs on the computer during a live interview, how much it costs in time and resources,
and how good each model is. Measured on the development laptop during one live interview
(8 spoken answers, 342 s of speech, 6.5 minutes), with CPU, RAM and GPU sampled every second
and every model call recorded in the `model_calls` table.

Laptop: RTX 3060 Laptop GPU (6 GB), 16 logical CPU cores, 16 GB RAM (about 1.4 GB free on
average, with a browser, VS Code and other programs open), on mains power.

## 1. Models

| Job | Model | Size, format | Runs on | Disk |
|---|---|---|---|---|
| Interviewer replies (`chat`) | `qwen2.5:1.5b` (Ollama) | 1.5B, Q4_K_M, 4,096-token context | GPU | ~1 GB |
| Writing questions (`qgen`) | `qwen2.5:1.5b` | same loaded copy | GPU | – |
| Scoring answers (`judge`) | `qwen2.5:1.5b` | same loaded copy | GPU | – |
| Resume / job description search (`embed`) | `all-minilm` (Ollama) | 23M, F16 | GPU | ~45 MB |
| Final transcript (scored) | Whisper `small` (faster-whisper) | int8 | CPU | 464 MB |
| Live captions | Whisper `base.en` (faster-whisper) | int8 | CPU | 141 MB |
| Pause detection | Silero VAD (in faster-whisper) | – | CPU | – |

`config/models.yaml` names larger models (`qwen3.5:4b` for chat and questions, `qwen3.5:9b`
for scoring, `nomic-embed-text`). They could not be downloaded on the development network, so
the local `.env` puts every language-model job on `qwen2.5:1.5b`. One model for all jobs also
means Ollama never swaps models in and out of the 6 GB GPU. `qwen3:4b` is on disk but unused:
it writes its reasoning before every reply, which is too slow for a live turn.

The `all-minilm` embedding model returns 384 dimensions, while `config/models.yaml` (and the
Postgres vector column) expect 768; the development laptop sets 384 in a local, untracked
copy of the model config (`MODELS_CONFIG`). The setup profiles (`scripts/setup --profile
cpu|gpu6`) use `nomic-embed-text` instead, which matches the default 768 dimensions.

## 2. Language-model calls

49 calls in the interview, all successful, cost $0.00.

| Job | Calls | Latency, median (range) | Prompt tokens, mean (max) | Output tokens, mean (max) | Output speed |
|---|---|---|---|---|---|
| Replies (`chat`, streamed) | 16 | 1.1 s (0.7–1.7 s) | 212 (389) | 47 (95) | ~41 tok/s* |
| Writing questions (`qgen`) | 7 | 0.8 s (0.7–1.0 s) | 967 (1,153) | 63 (74) | ~74 tok/s |
| Scoring (`judge`, background) | 10 | 6.5 s (2.9–10.5 s) | 845 (1,813) | 582 (900) | ~83 tok/s |
| Search (`embed`) | 16 | 17 ms (13–455 ms) | 29 (47) | – | – |
| Total | 49 | | 19,061 | 7,005 | |

\* Streamed replies include the wait for the first token; the reply's first word reached the
browser 0.5–0.7 s after the final transcript.

Scoring is the longest call but runs in a background job, so it never delays the conversation.

## 3. Whisper

| | Value |
|---|---|
| Whisper passes | 201 |
| Final-transcript passes (`small`) | 42 pieces |
| Caption passes (`base.en`) | ~159 |
| Audio processed | 1,858 s for 342 s of speech |
| Final-model compute | 163 s for 342 s of speech (real-time factor 0.48) |
| Fallbacks to one full pass | 0 |
| Final transcript after the answer ended | 1.9–5.2 s |

Captions read the audio about four times over (each pass reads up to the last 12 s); one pass
at a time, and a busy tick is skipped, so they never queue up.

## 4. Latency per answer

| Answer | Spoken | Pieces | Final transcript | Interviewer's first word | Whole turn |
|---|---|---|---|---|---|
| 1 | 150 s | 19 | 5.2 s | 5.8 s | 7.0 s |
| 2 | 46 s | 5 | 3.0 s | 3.6 s | 6.4 s |
| 3 | 58 s | 7 | 1.9 s | 2.5 s | 3.3 s |
| 4 | 34 s | 4 | 3.1 s | 3.7 s | 5.9 s |
| 5 | 23 s | 2 | 5.2 s | 5.8 s | 6.5 s |
| 6 | 21 s | 3 | 2.3 s | 2.8 s | 4.5 s |
| 7 | 6 s | 1 | 2.2 s | 2.7 s | 3.5 s |
| 8 | 6 s | 1 | 2.5 s | 3.0 s | 3.9 s |

Times are from the moment the candidate stops recording. For comparison, an earlier session with
Ollama not running took 23–24 s per turn: every model call failed and waited 2–5 s per fallback.

## 5. Resources

| | Mean | Peak | Notes |
|---|---|---|---|
| CPU, whole machine | 34% | 89% | |
| CPU, API (Whisper) | 15% | 55% | 6–32% while the candidate talks; highest just after they stop |
| CPU, Ollama | 1% | 7% | its work is on the GPU |
| GPU utilisation | 39% | 97% | short bursts while replying and scoring |
| GPU memory | 2.1 GB | 2.2 of 6 GB | chat model 1.36 GB, embedding model 27 MB |
| GPU clock / temperature | 518 MHz / 62 °C | 1,672 MHz / 67 °C | no throttling seen |
| RAM, API (both Whisper models) | 0.65 GB | 1.33 GB | peak during the 150 s answer |
| RAM, Ollama | 1.1 GB | 1.26 GB | |
| Free RAM | 1.4 GB | lowest 314 MB | the limiting resource |

Memory, not CPU or GPU, is the limit on this laptop: during the 150 s answer free RAM fell to
314 MB, close to the point where Windows starts paging and every timing gets worse (an offline
replay of the same audio took 7 s to 38 s depending on free memory; see SPEECH_EVAL.md).

## 6. Quality

- Questions and replies (`qwen2.5:1.5b`): usable. Questions were specific to the resume, and
  follow-ups made sense; some questions were long and had two parts.
- Search (`all-minilm`): fast and found the relevant resume sections.
- Final transcript (`small` with hotwords): good on clear speech; technical terms from the
  resume ("LangChain", "Docker", "Ollama") came out right. Errors seen: "mic testing" as
  "make testing", "Claude Code" as "cloud code". Fillers were kept.
- Captions (`base.en`): rougher, as expected; never scored.
- Scoring (`qwen2.5:1.5b`): not good enough. It gave the same score to every criterion of an
  answer (all 1/5 for six answers, all 3/5 for one), so it does not separate a partial answer
  from "I'm not sure how to answer that". The 150 s answer failed to score, cause not yet
  found: possibly the rubric, the answer and up to 900 output tokens exceeding the 4,096-token
  context. Each answer was scored once (`samples: 1`), so there is no confidence value.

## 7. Recommendations

1. A larger model for scoring only, such as a 3–4B instruction model (about 2 GB). With the
   1.5B chat model it would fit in the 6 GB GPU (about 3.4 GB), so nothing is swapped; scoring
   is a background job, so its slower speed does not affect the conversation. Or score with
   an API model (`groq/openai/gpt-oss-120b` is configured as the fallback).
2. Find the cause of the failed score for long answers; raise the scoring context if needed.
3. Free RAM before an interview (close Docker Desktop and other heavy programs), or use
   `WHISPER_PARTIAL_MODEL=tiny.en` for cheaper captions.
4. Warn in the call room when the model server is not running, and fail fast instead of
   waiting on each fallback.

## 8. How these numbers were collected

- Model calls: the `model_calls` table (role, model, tokens, latency, success) for the session.
- Whisper: the API log, which records each answer's duration, pieces, time to final
  transcript and real-time factor, and each Whisper pass.
- Resources: Windows performance counters (CPU and private memory per process, free memory)
  and `nvidia-smi` (GPU utilisation, memory, clock, temperature), sampled every second and
  matched to each answer by time.

## Tips for a small GPU (6 GB)

- Keep every role on one model while the live interview runs. When chat and judge use different
  models that do not fit in VRAM together, Ollama unloads and reloads them each time the
  background judge and the live turn alternate (one to two minutes per load on a laptop).
  Set for example `LLM_JUDGE_MODEL` to the chat model, or put the judge on an API key.
- Avoid reasoning-only builds for the `chat` and `qgen` roles: they write their reasoning
  before every reply, which is far too slow for a live turn.
- faster-whisper runs on the CPU with int8 while the chat model runs in Ollama, so the GPU stays
  free for it. With the chat model on an API, it uses the GPU (float16) when one is found.
  `WHISPER_DEVICE` and `WHISPER_COMPUTE` override this. Because answers are transcribed at
  their pauses while you talk, the wait after you stop is roughly the time for the last
  piece, not the whole answer (see [SPEECH_EVAL.md](SPEECH_EVAL.md)).
- Laptops throttle the GPU on battery or when hot; latency then rises sharply.
