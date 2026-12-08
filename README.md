# AI Mock Interview Engine

An adaptive, retrieval-grounded mock interviewer with rubric-based scoring and
speech analytics, built to run **fully locally** (Ollama) with API models as an option.
It is also a research platform: an evaluation harness measures how well the AI's
scores agree with human interviewers.

Built for a thesis project (submitted 11 December 2026). A 3-4 minute walkthrough is in
[docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md); deploying the public demo (Render, Groq only) is
in [docs/DEPLOY.md](docs/DEPLOY.md).

## Features

- **Interview from your documents.** Upload a resume and paste a job description; the app
  finds the skill gap and asks about it first, with questions written for both documents.
- **Live, spoken interview.** The interviewer speaks; you answer out loud (live captions)
  or by typing. Follow-ups when an answer is thin; barge-in; a question list and notes.
- **Rubric scoring with evidence.** A judge model scores every answer against a rubric,
  several times with the median kept; evidence quotes must appear in the answer.
- **Delivery feedback.** Pace, pauses, context-aware fillers and pitch from the audio; eye
  contact and posture measured in the browser (only numbers leave the device).
- **Report, PDF and progress.** Per-question feedback, "Practise next", a per-skill progress
  chart and a spaced-repetition practice plan; the report downloads as a PDF.
- **Accounts and privacy.** Email or Google sign-in, per-user isolation, export and
  delete-everything, a study mode with consent and condition assignment.
- **Runs locally or on APIs.** Ollama on a 6 GB laptop GPU, or Groq, OpenAI, Gemini or
  Anthropic, chosen per role in `config/models.yaml`.
- **Optional, off by default:** a coding round, a voice tone estimate, rate limiting with
  metrics and a Grafana dashboard, and Kubernetes manifests (see below).

## How it works

```text
Candidate answer ──► transcribe (faster-whisper, word timestamps)
                       │
         ┌─────────────┴──────────────────────────────┐
   fast path (blocks the turn)                async job (worker)
   quick check: follow-up needed?             speech signals: pace, pauses, fillers, pitch
   pick skill + difficulty: skill model       rubric judge: several samples, verified evidence
   write the question: qgen model + RAG       update the per-skill model ──► feeds later picks
   speak it
```

- **Local-first models.** Every LLM call names a role (`chat`, `qgen`, `judge`, `embed`).
  `config/models.yaml` maps each role to a model, Ollama by default. Adding an API key
  (Groq, OpenAI, Gemini, Anthropic) makes that provider available as a fallback or primary,
  with no code changes.
- **Retrieval.** Resumes and job descriptions are chunked by section, embedded and searched
  with hybrid BM25 + vector search fused by Reciprocal Rank Fusion (pgvector in Postgres).
- **Skill gap.** A skill taxonomy (`data/skills.yaml`) matches the resume against the JD
  before the interview starts.
- **Adaptive interviewer.** Each skill has a mastery estimate and an uncertainty, updated
  after every scored answer (1-D Kalman update). The next question targets the most
  important, most uncertain skill, at a difficulty matching the current estimate.
  A fixed-order policy is included as the experimental baseline.
- **Questions written for you.** The policy decides the skill, difficulty and question type;
  a model (`qgen` role, `core/interviewer/qgen.py`) writes the question from the job
  description and resume lines about that skill, avoiding anything already asked, with two
  hand-written bank questions as style examples. A question must be one question ending in
  "?", 8-60 words and not a near-duplicate of an earlier one; the resume or JD words it is
  based on are kept only if they really appear there, and the report shows them
  ("Based on your resume: …"). If a question fails these checks twice, the interviewer asks
  a bank question instead.
- **Rubric scoring.** Answers are scored 1–5 per criterion (`data/rubrics.yaml`) by a judge
  model, several times; the median is kept and the spread becomes a confidence value.
  Evidence quotes must appear in the answer or they are dropped. A failed scoring call
  is stored as *failed*, never as zero.
- **Live mode.** The interview room talks to the API over a WebSocket
  (`/sessions/{id}/live`). Recorded audio streams up in 250 ms chunks; after each answer the
  server transcribes it, then streams a one-sentence acknowledgement from the chat model while
  the follow-up check and next question are planned in parallel. The browser speaks each
  sentence as soon as it arrives, so the interviewer starts talking before the reply is complete.
  If the socket cannot connect, the page falls back to plain HTTP requests.
- **Live transcription.** While an answer is spoken, the server decodes the audio received so
  far every second, finds pauses with Silero VAD, and transcribes each finished piece with the
  final model (`WHISPER_MODEL`, default `small`) in a background thread. On `answer_end` only
  the tail is left; the pieces are joined with their word times shifted to the answer's clock,
  and if the join looks wrong (a failed piece, times out of order, audio that decoded
  differently) one pass over the whole answer is used instead. Captions come from a smaller
  model (`WHISPER_PARTIAL_MODEL`, default `base.en`) and are shown Meet-style: words that two
  passes in a row agree on are solid and never change, the rest is grey. Captions are never
  scored. Both passes get hotwords from the skills in the resume and job description
  (`core/speech/vocabulary.py`), so "FastAPI" and "PostgreSQL" come out spelled right. Code:
  `core/speech/streaming.py`.
- **Microphone and camera.** One shared media layer (`apps/web/lib/media/`) opens the devices
  once on the join screen and shares the stream with the recorder, level meter, barge-in
  detector and MediaPipe. You can pick the microphone, camera and speaker (remembered). It
  explains problems in plain words: blocked access, no device, device in use by another app,
  device unplugged, page not on `http://localhost`, a microphone muted in Windows (the browser
  then records pure silence), and a camera that only shows black (privacy shutter). Recordings
  under half a second are not sent; if the server hears nothing usable it asks you to try again
  and keeps the same question. Add `?debug=1` to the join or call URL for a diagnostics overlay,
  and run `node scripts/probe-devices.mjs` in `apps/web` (with the app running) to measure every
  microphone and camera in Chrome.
- **Barge-in.** While the interviewer speaks, a small voice-activity detector watches the
  microphone (noise floor learned first, ~150 ms smoothing, ~300 ms of speech to trigger).
  Talking over the interviewer stops the speech and starts recording your answer; the turn is
  marked `interrupted`. A level meter shows the mic is live. Use headphones: laptop speakers
  can trigger it, so it can be switched off in the room.
- **Panel round.** Two interviewers from `data/personas.yaml`: Priya, Technical Lead (technical
  and situational questions, direct) and Arjun, HR Manager (behavioural, warm). The policy's
  question type decides who asks; that persona's style goes into the question and
  acknowledgement prompts, each speaks with a different browser voice, and the room and the
  report show who asked. The other rounds keep a single interviewer.
- **Camera feedback (opt-in, in the browser only).** MediaPipe face and pose landmarks run in
  the page (GPU, CPU fallback, at most ~10 frames per second). Per answer the browser computes
  eye contact (% of frames with head yaw and pitch within ±15° and both irises centred), a 0-100
  posture score (level shoulders, head over shoulders) and a fidget index (nose and wrist
  movement); only these three numbers are sent. Video never leaves the browser. The maths is in
  `apps/web/lib/vision.ts` with unit tests. The runtime and models are self-hosted, so run
  `npm run fetch-models` once in `apps/web` (it copies the wasm from `node_modules` and downloads
  the two `.task` models into `public/mediapipe/`, which is git-ignored).
- **Tracing, tokens, latency and cost.** Every model attempt (failed ones included) is stored
  in `model_calls` with role, model, provider, tokens, latency and cost, attributed to the user,
  interview and question it was made for. Prices live in `config/models.yaml` (`pricing`, USD per
  million tokens; local models cost 0) and are shown in rupees and dollars (`USD_TO_INR`). The
  report shows the interview's tokens, cost and median / p95 reply time; Settings shows the total
  so far. Set `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_HOST` to also send each
  call to Langfuse as a generation (through its public ingestion API; nothing to install).
- **Speech.** Context-aware filler detection ("I like Python" is not a filler), hedges,
  words per minute, pauses and pitch variation.
- **Privacy.** Accounts with hashed passwords and JWTs, per-user data isolation, private
  file storage, data export and delete-everything endpoints. Video analysis is designed to
  run in the browser so only numbers leave the device.

## Architecture

Solid boxes always run; dashed ones are the optional features, each behind one switch.

```text
                 Browser (Next.js, apps/web)
                 interview room · report · dashboard · coding editor
                 MediaPipe eye contact/posture in the page (numbers only)
                        │ HTTPS + WebSocket (live audio)
                        ▼
   ┌───────────────── API (FastAPI, apps/api) ─────────────────┐   ┌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌┐
   │ rate limiter ╌╌ RATE_LIMIT_REDIS=1 (token bucket)          │◄──╎ Prometheus ─► Grafana    ╎
   │ auth · documents · sessions · reports · /metrics ╌╌╌╌╌╌╌╌╌╌│   ╎ METRICS_ENABLED=1        ╎
   │ interviewer: skill model + RAG + question writer          │   └╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌┘
   │ faster-whisper transcription                               │
   │ coding round ╌╌ CODING_ROUND=1 ──► sandbox: Docker (no net,│
   │                                   128 MB, 5 s) or local    │
   └───────┬────────────────────┬──────────────────┬───────────┘
           │ SQL                │ jobs              │ model calls (by role)
           ▼                    ▼                   ▼
   Postgres + pgvector    Redis ──► arq worker    Ollama (local) or Groq / OpenAI /
   (SQLite for dev)       scoring, reports,       Gemini / Anthropic
                          ingestion; without
                          Redis: in the API
                          ╎ voice tone (VOICE_EMOTION=1): ONNX model on CPU,
                          ╎ stored apart from every score

   Kubernetes (k8s/, optional): the same API, worker, web, Postgres and Redis, with an
   ingress and autoscalers for the API and workers (1-5 pods on CPU). Local: kind.
```

## Optional features (off by default)

Each is switched on with one environment variable and changes nothing while it is off.

- **Coding round** (`CODING_ROUND=1`, `docs/CODING_ROUND.md`). One problem (15 in
  `data/coding_problems`: 5 easy, 7 medium, 3 hard) in a CodeMirror editor, Python or
  JavaScript, with a timer. Code runs in a throwaway Docker container (no network, 128 MB,
  half a CPU, 5 s, read-only, non-root) or, without Docker, a limited local process (the page
  says so). Then the interviewer model reviews approach, complexity and edge cases and asks
  one follow-up; the coding score is stored on its own, apart from the interview scores.
- **Rate limiting and metrics** (`RATE_LIMIT_REDIS=1`, `METRICS_ENABLED=1`, `docs/SCALING.md`).
  A token-bucket limiter per IP and per user (Redis Lua script, in-memory fallback) answers
  429 with `Retry-After`; `/metrics` exports request, latency, error, model-call and queue
  metrics for Prometheus; `docker-compose.observability.yml` adds Prometheus and a provisioned
  Grafana dashboard. `load/k6_interview.js` runs up to 50 concurrent interviews against the
  fake model (results in `load/results/k6_report.md`).
- **Kubernetes** (`k8s/`, `docs/KUBERNETES.md`). Manifests for the API, workers, web,
  Postgres with pgvector, Redis, an ingress and autoscalers (API and workers, 1-5 pods on
  CPU). `k8s\kind-up.ps1` runs it all on a local kind cluster; CI deploys it to kind on every
  change to the manifests.
- **Voice tone** (`VOICE_EMOTION=1`, `docs/VOICE_EMOTION.md`). A small speech-emotion model
  (wav2vec2-base, ONNX, CPU only) estimates each spoken answer's strongest emotion and a
  calm / nervous / confident indicator in the background. The report shows it as an
  "experimental signal, not a score"; it never enters any score. `eval/emotion_check.py`
  measures agreement with rater labels; it is not validated yet.

## Repository layout

```text
apps/api/        FastAPI app: auth, documents, sessions, progress; Alembic migrations
apps/web/        Next.js frontend: interview room, report, dashboard, coding editor
core/            Framework-free AI core, fully unit-tested
  llm/             model config + OpenAI-compatible client, prompts (versioned)
  rag/             chunking, hybrid retrieval, skill taxonomy + gap
  scoring/         rubrics, judge with repeated sampling
  speech/          fillers, prosody, faster-whisper transcription
  interviewer/     skill model, adaptive and fixed policies
  coding/          sandbox (Docker or local process), test harnesses, AI review
workers/         arq background worker (ingestion, scoring, reports)
eval/            agreement metrics and the gold-set evaluation runner
data/            skill taxonomy, rubrics, question bank, coding problems (YAML)
config/          model routing (models.yaml)
k8s/             Kubernetes manifests and kind scripts (optional)
observability/   Prometheus config and the Grafana dashboard (optional)
load/            k6 load test, its runner and results
docs/            deployment, demo script, optional features, rating guide
tests/           unit tests + an end-to-end API test
```

## Run it

### With Docker (recommended)

```bash
cp .env.example .env          # set JWT_SECRET; API keys are optional
docker compose up --build
```

This starts Postgres + pgvector, Redis, Ollama (with your NVIDIA GPU), the API on
`http://localhost:8000` (docs at `/docs`), the worker and the web app on `:3000`.
The first run pulls the local models.

**On a 6 GB GPU** the chat model (~3.5 GB) and the judge model (~6 GB) cannot both stay
loaded, so Ollama swaps them and scoring is slower. Options: set `LLM_JUDGE_MODEL` to the
same model as chat, run the judge on an API key, or accept the slower background scoring.

### Without Docker (quick local run)

```bash
pip install -r apps/api/requirements.txt
ollama pull qwen3.5:4b && ollama pull qwen3.5:9b && ollama pull nomic-embed-text
cd apps/api
uvicorn app.main:app --reload       # SQLite + in-process jobs, no Redis needed
```

Model tags change often; check `ollama list` and edit `config/models.yaml` to match.

### Design

The interface follows `apps/web/DESIGN.md`: a call room laid out like a video call (join screen,
interviewer tiles, captions, a bottom control bar), and plain paper pages that read like
documents. Screenshots of every page are in `apps/web/screenshots/`.

### Local models on a small GPU (6 GB)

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
  piece, not the whole answer (see [docs/SPEECH_EVAL.md](docs/SPEECH_EVAL.md)).
- Laptops throttle the GPU on battery or when hot; latency then rises sharply.

### Tests

```bash
python -m pytest -q tests
```

Core tests need only `pyyaml`, `numpy`, `pydantic` and `pytest`. The API test runs when the
API requirements are installed (CI installs them).

Browser test of a full interview (sign-up, pasted resume and JD, a typed 4-question interview,
report, progress page, account deletion) with Playwright:

```bash
cd apps/web
npm ci
npx playwright install chromium
npm run fetch-models          # MediaPipe models for the camera step
npm run test                  # unit tests (vitest)
npm run screenshots           # every page at 1440x900 and 390x844 into apps/web/screenshots/
npm run e2e
```

It starts a fake OpenAI-compatible model server (`tests/fake_llm_server.py`, port 11999), the
API on port 18000 with a fresh SQLite database in a temp folder, and a production build of the
web app on port 13000, so no GPU, Ollama or API key is needed. It uses the repo's `.venv` Python
if present, else `python`; set `E2E_PYTHON` to choose another. CI runs it in the `e2e` job.

## Evaluation (for the thesis)

Running interviews with participants: set `STUDY_MODE=1`. Each participant reads and accepts
`data/consent.md` (fill in the researcher and supervisor contact lines first) before their first
interview; the accepted version and time are stored. Withdrawal is "Delete account and data".
Study mode also assigns each participant an experiment condition at their first interview
(`STUDY_FACTORS`, default question source x retrieval mode = 4 conditions), always the least-used one
with ties broken by a shuffled order per block, and keeps it for all their interviews; participants are
not told which. `python -m eval.study_status` shows how participants are spread over the conditions.

Human ratings of real interview answers: export blind rating sheets, rate, and import them
with `eval/rating_sheets.py` (see [docs/RATING.md](docs/RATING.md)).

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

## Results

To be filled in from the study (11 December 2026). The analysis commands are in
"Evaluation" above.

| Question | Measure | Result |
|---|---|---|
| Does the AI judge agree with human raters? | QWK, Spearman, MAE vs. the human-human ceiling | _TBD_ |
| Adaptive vs. fixed questions | participant ratings, score change | _TBD_ |
| Retrieval on vs. off | question relevance ratings | _TBD_ |
| Fairness of scores across groups | `eval/fairness.py` | _TBD_ |
| Speech-to-text accuracy | word error rate, filler recall (`eval/speech_wer.py`) | _TBD_ |
| Load (one laptop, SQLite) | 10 / 25 / 50 users: 7.0 / 6.2 / 5.3 req/s, p95 2.8 / 7.6 / 22.1 s | `load/results/k6_report.md` |

## API overview

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/auth/register`, `/auth/login`, `/auth/refresh` | Accounts and tokens |
| GET / PATCH | `/me` | Profile |
| GET / DELETE | `/me/data` | Export or delete everything |
| POST | `/documents`, `/documents/text` | Upload or paste a resume / JD (parsed in the background) |
| GET / DELETE | `/documents/{id}`, `/documents/{id}/file` | Status, owner-only download, delete |
| POST | `/sessions` | Start an interview; returns the skill gap and first question |
| POST | `/sessions/{id}/answer`, `/sessions/{id}/answer/audio` | Text or spoken answer; returns the next question |
| WS | `/sessions/{id}/live` | Live interview: streamed audio in, streamed speech out (protocol in `apps/api/app/routers/live.py`) |
| POST | `/sessions/{id}/end` | End early and build the report |
| GET | `/sessions`, `/sessions/{id}`, `/sessions/{id}/report` | History, state, full report |
| GET | `/progress` | Per-skill trends and next-session recommendation |
| GET, POST | `/coding/...` | Coding round, when `CODING_ROUND=1` (docs/CODING_ROUND.md) |
| GET | `/health`, `/models`, `/models/usage` | Health; which model serves each role; your tokens and cost so far |

## Roadmap

- [x] Local-first model layer with optional API providers
- [x] Hybrid RAG, skill taxonomy and skill gap
- [x] Rubric judge with repeated sampling and verified evidence
- [x] Context-aware fillers, pace, pauses, pitch; faster-whisper transcription
- [x] Adaptive interviewer (skill model) + fixed baseline
- [x] Auth, data isolation, private storage, export/delete, rate limits
- [x] Postgres + pgvector, Alembic, Redis worker, Docker Compose, CI
- [x] Evaluation harness (QWK, Spearman, MAE, bootstrap CI, human ceiling)
- [x] New web frontend: interview room, report, progress dashboard, settings
- [x] Live interview over WebSocket with streamed replies and TTS
- [x] In-browser eye contact (MediaPipe)
- [x] Grow the question bank to 300+ questions (319: behavioural and situational, backend, frontend/full-stack, data, DevOps/SRE, ML and system design, each with a rubric hint)
- [ ] Gold set of human-rated answers; experiments; user study
- [x] Coding round behind `CODING_ROUND=1` (sandboxed tests, AI review, separate coding score)
- [x] Voice tone estimate behind `VOICE_EMOTION=1` (experimental, not a score)
- [x] Load test (k6), rate limiting, Prometheus metrics and a Grafana dashboard (off by default)
- [x] Kubernetes manifests with autoscaling, tested on kind
- [x] Public demo: Render Blueprint, seeded demo account, demo script

## License

MIT
