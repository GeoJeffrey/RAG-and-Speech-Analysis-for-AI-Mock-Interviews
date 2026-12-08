# AI Mock Interview

[![CI](https://github.com/GeoJeffrey/RAG-and-Speech-Analysis-for-AI-Mock-Interviews/actions/workflows/ci.yml/badge.svg?branch=master)](https://github.com/GeoJeffrey/RAG-and-Speech-Analysis-for-AI-Mock-Interviews/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A mock job interviewer that reads your resume and the job description, asks you questions out
loud about the skills the job needs (starting with the ones your resume shows least), listens
to your spoken or typed answers, and scores each answer against a rubric with quoted evidence.
It runs fully on your own computer with local models (Ollama), or with an API provider such
as Groq. It is also a research platform: the repository includes the harness used to measure
how well the AI's scores agree with human interviewers.

![The interview room: the interviewer asks a question, live captions show your answer](apps/web/screenshots/07-call-desktop.png)

| Report | Progress and practice plan |
|---|---|
| ![Report](apps/web/screenshots/10-report-desktop.png) | ![Dashboard](apps/web/screenshots/11-dashboard-desktop.png) |

## Features

- **Interviews from your documents.** Upload a resume and a job description (PDF, Word or
  text); the app finds the skill gap and writes questions for both documents.
- **Spoken or typed answers.** The interviewer speaks; you answer out loud with live captions,
  or type. Follow-up questions when an answer is thin; you can interrupt the interviewer.
- **Rubric scoring with evidence.** A judge model scores every answer on a rubric several
  times and keeps the median; evidence quotes must appear in your answer or they are dropped.
- **Delivery feedback.** Pace, pauses, filler words (in context: "I like Python" is not a
  filler) and pitch from the audio; eye contact and posture measured in the browser, where
  only numbers leave your device.
- **Report, PDF and progress.** Per-question feedback, what to practise next, per-skill
  progress over time and a spaced-repetition practice plan. The report downloads as a PDF.
- **Accounts and privacy.** Email or Google sign-in, per-user data isolation, export and
  delete-everything, automatic deletion of recordings after 30 days.
- **Local or API models.** Ollama on a laptop GPU or CPU, or Groq, OpenAI, Gemini or
  Anthropic, chosen per job in `config/models.yaml` or `.env`.
- **Optional, off by default:** a coding round, a voice-tone estimate (experimental), rate
  limiting with Prometheus metrics and a Grafana dashboard, and Kubernetes manifests.

## Quick start

You need Python 3.12-3.14, Node 20+ and [Ollama](https://ollama.com/download) (or a free
[Groq key](https://console.groq.com/keys) instead of Ollama, with `--profile api`).
`setup` checks these and tells you how to fix anything missing; it is safe to run again.

**Windows (PowerShell)**

```powershell
git clone https://github.com/GeoJeffrey/RAG-and-Speech-Analysis-for-AI-Mock-Interviews.git; cd RAG-and-Speech-Analysis-for-AI-Mock-Interviews
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

**macOS / Linux**

```bash
git clone https://github.com/GeoJeffrey/RAG-and-Speech-Analysis-for-AI-Mock-Interviews.git && cd RAG-and-Speech-Analysis-for-AI-Mock-Interviews
./scripts/setup.sh
./scripts/start.sh
```

Then open http://localhost:3000, create an account (or sign in as `demo@example.com` with the
`DEMO_PASSWORD` that setup wrote into `.env`), and start an interview with a sample resume
and job description from [`data/samples/`](data/samples/) (fictional people and companies).

`setup` creates `.venv`, installs the pinned backend and web packages, copies `.env.example`
to `.env` with a random `JWT_SECRET`, pulls the Ollama models for your profile, applies the
database migrations and creates the demo account. `start` runs the API, the worker (only
with `REDIS_URL`) and the web app and prints their addresses; `stop` stops them; `doctor`
checks everything (Ollama, models, database, ports) and prints fixes.

### Hardware profiles

Choose with `setup --profile <name>`; the default picks `gpu6` when an NVIDIA GPU is found,
else `cpu`. A profile writes model choices into `.env` only; `config/models.yaml` is unchanged.

| Profile | For | Models | Needs |
|---|---|---|---|
| `cpu` | any computer without an NVIDIA GPU | `qwen2.5:1.5b` for every language job, `nomic-embed-text` for search, Whisper `base.en` | 8 GB RAM or more; about 1.3 GB for the models; replies are slower than on a GPU (not measured) |
| `gpu6` | a 6 GB NVIDIA laptop GPU | the same models on the GPU, Whisper `small` on the CPU | an RTX 3060 6 GB with 16 GB RAM, as measured in [docs/LOCAL_MODELS.md](docs/LOCAL_MODELS.md) |
| `api` | no Ollama at all | Groq `gpt-oss-20b` (interviewer) and `gpt-oss-120b` (scoring); keyword search instead of embeddings | `GROQ_API_KEY` in `.env` and internet access |

Without a profile, `config/models.yaml` asks for `qwen3.5:4b` and `qwen3.5:9b`, which need
roughly 10 GB of GPU memory to stay loaded together. The app itself takes about 1.3 GB
of disk (0.8 GB of Python packages, 0.5 GB for the web app), plus the models.

### Docker

```bash
cp .env.example .env            # then set JWT_SECRET to a long random string
docker compose up --build                                            # NVIDIA GPU
docker compose -f docker-compose.yml -f docker-compose.cpu.yml up --build   # CPU only
```

This runs Postgres with pgvector, Redis, Ollama (it pulls the models on the first run), the
API on :8000 (docs at `/docs`), the worker and the web app on :3000. Create the demo account
with `docker compose exec api python seed_demo.py`.

## Feature flags

Each is off by default and changes nothing while off. Set it in `.env` and restart.

| Flag | What it adds | Docs |
|---|---|---|
| `CODING_ROUND=1` | A coding problem (15 problems, Python or JavaScript) run in a Docker sandbox (no network, 128 MB, 5 s) or, without Docker, a limited local process that is **not** a security boundary; then an AI review and a separate coding score | [docs/CODING_ROUND.md](docs/CODING_ROUND.md) |
| `VOICE_EMOTION=1` | A voice-tone estimate per spoken answer. **Experimental and not validated; never part of any score** | [docs/VOICE_EMOTION.md](docs/VOICE_EMOTION.md) |
| `RATE_LIMIT_REDIS=1` | Token-bucket rate limits per user and per IP (Redis, or memory) with 429 and `Retry-After` | [docs/SCALING.md](docs/SCALING.md) |
| `METRICS_ENABLED=1` | Prometheus metrics at `/metrics`; `docker-compose.observability.yml` adds Prometheus and Grafana | [docs/SCALING.md](docs/SCALING.md) |
| `STUDY_MODE=1` | Research only: consent before the first interview and balanced experiment conditions | [docs/RESEARCH.md](docs/RESEARCH.md) |

Every variable is listed, grouped and commented in [`.env.example`](.env.example).

## Architecture

```mermaid
flowchart LR
  subgraph Browser["Browser (Next.js, apps/web)"]
    UI["Interview room · report · dashboard<br/>coding editor"]
    MP["MediaPipe: eye contact, posture<br/>(numbers only leave the device)"]
  end
  subgraph API["API (FastAPI, apps/api)"]
    RL["Rate limiter<br/>(RATE_LIMIT_REDIS=1)"]
    R["Auth · documents · sessions · reports"]
    I["Interviewer: skill model,<br/>retrieval, question writer"]
    W["faster-whisper transcription"]
    C["Coding round (CODING_ROUND=1)"]
    M["/metrics (METRICS_ENABLED=1)"]
  end
  subgraph Jobs["Background jobs"]
    Q["Redis + arq worker<br/>(or in the API without Redis)"]
    J["Judge: rubric scoring, reports"]
    E["Voice tone, ONNX on CPU<br/>(VOICE_EMOTION=1)"]
  end
  DB[("Postgres + pgvector<br/>(SQLite for local use)")]
  LLM["Ollama (local) or Groq / OpenAI /<br/>Gemini / Anthropic"]
  SB["Sandbox: Docker (no network)<br/>or limited local process"]
  P["Prometheus → Grafana"]

  UI -- "HTTPS + WebSocket (live audio)" --> RL --> R
  MP --> UI
  R --> I --> LLM
  R --> W
  R --> C --> SB
  R --> DB
  R --> Q --> J --> LLM
  Q --> E
  J --> DB
  M -.-> P
```

The same services run on Kubernetes with `k8s/` (ingress, autoscaling for the API and the
workers), tested on a local kind cluster: [docs/KUBERNETES.md](docs/KUBERNETES.md).

How a turn works: the answer is transcribed while you speak; a quick check decides whether
to follow up; the skill model picks the next skill and difficulty; the question writer
phrases it from the resume and job description. Scoring and speech analysis run in a
background job, so they never delay the conversation.

## Research

The app supports a thesis study. Research questions (details and commands in
[docs/RESEARCH.md](docs/RESEARCH.md)):

- **RQ1** Are generated questions more relevant than hand-written bank questions, and does
  retrieval help?
- **RQ2** How well do the AI judge's scores agree with human raters, compared with
  human-human agreement?
- **RQ3** Does the adaptive interviewer find weak skills in fewer questions than a fixed
  order?
- **RQ4** Does telling the judge how the answer was spoken bring it closer to human raters?

| Question | Measure | Result |
|---|---|---|
| RQ1 | human relevance ratings, generated vs bank, retrieval on vs off | _to be added after the study_ |
| RQ2 | quadratic weighted kappa, Spearman, MAE vs the human-human ceiling | _to be added after the study_ |
| RQ3 | simulated candidates: estimate error, questions to find weak skills | adaptive lowers the final estimate error by 0.013 [0.006, 0.021]; both find the weak skills equally fast ([eval/results/simulate.md](eval/results/simulate.md)) |
| RQ4 | agreement with and without speech features | _to be added after the study_ |
| Load | 10 / 25 / 50 users on one laptop with SQLite | 7.0 / 6.2 / 5.3 requests/s, p95 2.8 / 7.6 / 22.1 s: laptop scale, not a capacity claim ([load/results/k6_report.md](load/results/k6_report.md)) |

Participant data, ratings, recordings and consent records are never in this repository.

## Fine-tuned models (optional)

The app works fully with the base models. Small fine-tuned models (interviewer, judge,
search) were trained on synthetic data only ([finetune/README.md](finetune/README.md)); they
are switched on only where the evaluation shows they help. To try them,
`scripts/pull-finetuned.ps1` or `scripts/pull-finetuned.sh` downloads them from Hugging Face
and registers them in Ollama; then set for example `LLM_CHAT_MODEL=ollama/interview-chat` in
`.env`.

## Project layout

```text
apps/api/        FastAPI app, Alembic migrations, demo seed
apps/web/        Next.js web app (interview room, report, dashboard, coding editor)
core/            AI core without web code: models, retrieval, scoring, speech, interviewer, coding sandbox
workers/         background worker (arq)
config/          model routing (models.yaml)
data/            question bank, rubrics, skills, coding problems, samples/ (fictional resumes and jobs)
eval/            research harness and results
finetune/        fine-tuning scripts and synthetic training data
scripts/         setup, start, stop, doctor, smoke test
docs/            guides: deployment, local models, research, optional features
k8s/, observability/, load/   Kubernetes, Prometheus/Grafana, k6 load test
tests/           Python tests (unit, API, scripts, docs)
```

More: [API overview](docs/API.md) · [Contributing](CONTRIBUTING.md) ·
[Deploying a public demo](docs/DEPLOY.md) · [Demo script](docs/DEMO_SCRIPT.md) ·
[Changelog](CHANGELOG.md) · [Security](SECURITY.md) · [Future work](docs/FUTURE_WORK.md)

## Troubleshooting

| Problem | Fix |
|---|---|
| "Ollama not reachable" | Start the Ollama app (or `ollama serve`), then run `doctor` again. Or use `--profile api` with a Groq key. |
| Model downloads fail (firewall, proxy) | `ollama pull` needs registry.ollama.ai; Whisper models come from huggingface.co on first use; the camera models from cdn.jsdelivr.net and storage.googleapis.com. Allow them, use a mirror (`HF_ENDPOINT`), or copy the model folders from another machine. The interview still works with typed answers and without the camera. |
| Microphone silent on Windows | Settings > Privacy & security > Microphone: allow desktop apps and your browser; check the input device is not muted (Sound > Input). Use headphones so the interviewer's voice does not interrupt you. |
| Camera black | Another app (Teams, Zoom, OBS) holds the camera; close it and reload. The interview works without the camera. |
| Port already in use | `start --api-port 8010 --web-port 3010`, or stop the other program. |
| GPU out of memory | Use `--profile gpu6` or `cpu` (one small model for every job), close other GPU programs, or put the judge on an API (`LLM_JUDGE_MODEL=groq/openai/gpt-oss-120b`). |
| Scripts blocked on Windows | Run them as shown, with `powershell -ExecutionPolicy Bypass -File ...`. |
| Anything else | `doctor` prints what is wrong and how to fix it; logs are in `.run/`. |

## Citing

If you use this in research, please cite it ([CITATION.cff](CITATION.cff)).

## Licence

[MIT](LICENSE) © 2026 Geo Jeffrey.
