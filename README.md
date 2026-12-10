<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="apps/web/public/brand/wordmark-dark.svg">
    <img src="apps/web/public/brand/wordmark.svg" alt="Rehearse.ai" width="300">
  </picture>
</p>

# Rehearse.ai

**Multimodal AI Mock Interview Engine with RAG, Speech & Eye-Tracking Analysis**

[![CI](https://github.com/GeoJeffrey/RAG-and-Speech-Analysis-for-AI-Mock-Interviews/actions/workflows/ci.yml/badge.svg?branch=master)](https://github.com/GeoJeffrey/RAG-and-Speech-Analysis-for-AI-Mock-Interviews/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/GeoJeffrey/RAG-and-Speech-Analysis-for-AI-Mock-Interviews?label=release)](https://github.com/GeoJeffrey/RAG-and-Speech-Analysis-for-AI-Mock-Interviews/releases/tag/v1.0.0)
[![License: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)
[![Python 3.12-3.14](https://img.shields.io/badge/python-3.12--3.14-blue.svg)](https://www.python.org/downloads/)
[![Node 20+](https://img.shields.io/badge/node-20%2B-blue.svg)](https://nodejs.org/)

![Joining an interview and answering the first question in the call room](docs/media/hero.gif)

## What it is

Rehearse.ai is a mock job interviewer that runs as a video call in the browser. It reads your resume and
the job description, then asks you questions out loud about the skills the job needs,
starting with the ones your resume shows least. You answer by speaking or typing. Each answer
is scored against a rubric, and the score must quote what you said. Afterwards you get a
report: the evidence the judge used is highlighted in your own words, and the report also
covers pace, filler words, eye contact and posture.

It runs on your own computer with local models (Ollama), or with an API provider such as
Groq. It is also the research platform for an MSc thesis. The repository contains the harness
that measures how well the AI's questions and scores agree with human interviewers.

## Features

**An interview that sounds like one.** The interviewer reads each question aloud. In a panel
round, two interviewers take turns. They follow up when an answer is thin, and you can
interrupt them. Live captions show your answer while you speak. You can type any answer
instead, and the camera is optional.

**Questions from your documents.** Upload a resume and a job description as PDF, Word or text.
The app finds the gap between the two and writes questions that refer to both. A skill model
picks the next skill and its difficulty after every answer.

**Scores you can check.** A judge model scores every answer on a rubric several times and keeps
the median. Each criterion must quote your answer, and quotes that are not in the answer are
dropped. The report marks up each answer like a rehearsal script: the evidence is highlighted
and numbered against its note, counted fillers are struck through, and hedges are dotted.

![The report: a tape mark per answer, eye contact and posture, then each answer marked up with its notes](docs/media/report.gif)

**Delivery feedback.** Pace, pauses, filler words and pitch come from the audio. Filler
detection uses context, so "I like Python" does not count as a filler. Eye contact and posture
are measured in the browser with MediaPipe, and only the numbers leave your device.

**Progress and a practice plan.** Per-skill estimates with their uncertainty, the overall score
over time, and a spaced-repetition plan that brings back weak skills. The report also
downloads as a PDF.

![The dashboard: skills weakest first with their uncertainty, and the practice plan](docs/media/dashboard.gif)

**A coding round** (optional, `CODING_ROUND=1`). 15 problems in Python or JavaScript, run in a
Docker sandbox with no network. The code is tested on the examples and on hidden tests, then
reviewed by the interviewer, and gets a separate coding score.

![The coding round: write a solution, run the examples, submit, read the result and the review](docs/media/coding.gif)

**Accounts and privacy.** Email or Google sign-in, per-user data isolation, export, and a
delete-everything button. Recordings are deleted automatically after 30 days.

**Local or API models.** Ollama on a laptop GPU or CPU, or Groq, OpenAI, Gemini or Anthropic,
chosen per job in `config/models.yaml` or `.env`.

### Screenshots

| Setup | Pre-join | Settings |
|---|---|---|
| ![Setup: resume and job description, and how they match](apps/web/screenshots/04-new-interview-documents-desktop.png) | ![Pre-join: camera, microphone and the panel](apps/web/screenshots/06-join-desktop.png) | ![Settings: data export and deletion](apps/web/screenshots/12-settings-desktop.png) |

All pages at 1440x900 and 375x812 are in [`apps/web/screenshots/`](apps/web/screenshots/).
The design plan behind them is [`apps/web/DESIGN.md`](apps/web/DESIGN.md).

## Architecture

```mermaid
flowchart LR
  subgraph Browser["Browser (Next.js, apps/web)"]
    UI["Call room, report, dashboard,<br/>coding editor"]
    MP["MediaPipe: eye contact, posture<br/>(only numbers leave the device)"]
  end
  subgraph API["API (FastAPI, apps/api)"]
    R["Auth, documents, sessions, reports"]
    I["Interviewer: skill model,<br/>retrieval, question writer"]
    W["faster-whisper transcription"]
    C["Coding round (CODING_ROUND=1)"]
  end
  subgraph Jobs["Background jobs"]
    Q["Redis + arq worker<br/>(or in the API without Redis)"]
    J["Judge: rubric scoring, reports"]
  end
  DB[("Postgres + pgvector<br/>(SQLite for local use)")]
  LLM["Ollama (local) or Groq, OpenAI,<br/>Gemini, Anthropic"]
  SB["Sandbox: Docker, no network"]

  UI -- "HTTPS + WebSocket (live audio)" --> R
  MP --> UI
  R --> I --> LLM
  R --> W
  R --> C --> SB
  R --> DB
  R --> Q --> J --> LLM
  J --> DB
```

One answer in the call room, from the moment you start speaking:

```mermaid
sequenceDiagram
  participant B as Browser
  participant A as API (WebSocket)
  participant W as Whisper
  participant L as Language model
  participant Q as Job queue
  B->>A: audio while you speak
  A->>W: transcribe at each pause
  W-->>A: partial transcript
  A-->>B: live caption
  B->>A: answer finished (plus eye-contact and posture numbers)
  A->>W: final transcript
  A->>L: follow up, or move on?
  A->>A: skill model picks the next skill and difficulty
  A->>A: retrieve resume and job lines for that skill
  A->>L: write the next question
  A-->>B: next question (spoken by the browser)
  A->>Q: score this answer
  Q->>L: rubric scoring, several samples, median kept
  Note over Q,L: scoring never delays the conversation
```

The same services run on Kubernetes with `k8s/` (ingress, and autoscaling for the API and the
workers), tested on a local kind cluster: [docs/KUBERNETES.md](docs/KUBERNETES.md).

## Research

**Abstract.** Mock-interview tools built on language models are easy to make and hard to
trust. Their questions can be generic and their scores can be arbitrary. This project builds
an interviewer that grounds its questions in the candidate's resume and the job description
(retrieval-augmented generation), adapts the order of skills to the candidate's answers, and
scores each answer on a rubric with quoted evidence and speech features. It then asks whether
each of these choices helps, measured against human raters and simulated candidates. The study
with human participants ran in December 2026. Its ratings are being collected, so only the
simulation results are reported here so far.

### Research questions

1. **RQ1.** Are questions generated from the resume and job description more relevant than
   hand-written bank questions, and does retrieval make them more relevant?
2. **RQ2.** How closely do the AI judge's rubric scores agree with human raters, compared with
   how closely human raters agree with each other?
3. **RQ3.** Does the adaptive interviewer find a candidate's weak skills in fewer questions
   than a fixed order?
4. **RQ4.** Does telling the judge how an answer was spoken (pace, pauses, fillers) bring its
   scores closer to human raters?

### Methods

- **RQ1:** Participants are assigned to one of four conditions (generated or bank questions,
  with or without retrieval), balanced by study mode (`STUDY_MODE=1`). Raters score the
  questions blind on relevance. The analysis compares means with bootstrap 95% intervals
  (`eval/question_relevance.py`, [docs/RATING.md](docs/RATING.md)).
- **RQ2:** At least two people rate each answer on the rubric criteria. The judge is compared
  with them by quadratic weighted kappa (bootstrap 95% interval), Spearman correlation and MAE,
  with human-human agreement as the ceiling and a plain one-score judge as the baseline
  (`eval/run_eval.py`, `eval/metrics.py`).
- **RQ3:** Simulated candidates with known abilities per skill. A language model answers at
  each candidate's ability, and the app's own judge scores the answers. The adaptive and fixed
  policies are compared on the same candidates, 30 runs each, in two settings
  (`eval/simulate.py`).
- **RQ4:** The same answers are scored by the judge with and without the speech features, and
  each version is compared with the human ratings (`eval/speech_ablation.py`).
- **Fairness:** Differences in scores across participant groups (`eval/fairness.py`).

Full details and commands: [docs/RESEARCH.md](docs/RESEARCH.md).

### Results

| Question | Measure | Result |
|---|---|---|
| RQ1 | Human relevance ratings: generated vs bank, retrieval on vs off | Pending human ratings, 9 Dec |
| RQ2 | QWK, Spearman, MAE vs the human-human ceiling | Pending human ratings, 9 Dec |
| RQ3, 5 skills, 8 questions | Questions to find the weak skills; final estimate error | Both policies find the weak skills after the same 3.77 [3.43, 4.10] questions. With its 3 extra questions, the adaptive policy lowers the final estimate error from 0.102 to 0.089 (paired difference -0.013 [-0.021, -0.006]) |
| RQ3, 10 skills, 8 questions, overclaiming resume | Share of weak skills found; final estimate error | The adaptive policy finds fewer weak skills: 0.58 vs 0.63 (-0.056 [-0.122, 0.0]). It finds clearly fewer of the weak skills the resume claims: 0.54 vs 0.64 (-0.10 [-0.19, -0.03]). Its estimate error is slightly lower: 0.132 vs 0.141 (-0.009 [-0.014, -0.005]) |
| RQ4 | Agreement with humans, with vs without speech features | Pending human ratings, 9 Dec |
| Fairness | Score differences across groups | Pending human ratings, 9 Dec |

Brackets are 95% bootstrap intervals. Sources: [eval/results/simulate.md](eval/results/simulate.md)
and [eval/results/simulate_hard.md](eval/results/simulate_hard.md).

So far, RQ3's answer is no. The adaptive interviewer does not find weak skills sooner. When
a resume overclaims, it finds fewer of them, because a skill the resume claims starts with a
higher prior and is asked later. It does end with slightly better estimates of the candidate's
skills.

Participant data, ratings, recordings and consent records are never stored in this repository.

## Limitations

- Results for RQ1, RQ2, RQ4 and fairness depend on human ratings that are not finished yet.
- RQ3 uses simulated candidates: a language model answers and the app's judge scores. It shows
  how the policy behaves, not how real candidates fare.
- The small models in the `cpu` and `gpu6` profiles score less well. The general 1.5B model
  tends to give every criterion of an answer the same score
  ([finetune/README.md](finetune/README.md)), and a larger judge or an API judge is better.
- Eye contact and posture are rough estimates from face and pose landmarks. The voice-tone
  estimate (`VOICE_EMOTION=1`) is experimental, not validated, and never part of any score.
- Interviews, rubrics and the question bank are in English only.
- The load test ran on one laptop with SQLite, and it shows the limits of that setup rather
  than the design's capacity. It was not repeated on Postgres.
- Without Docker, the coding round runs code in a limited local process. That is not a
  security boundary, so it suits your own practice but not untrusted users.

## Quick start

You need Python 3.12-3.14, Node 20+ and [Ollama](https://ollama.com/download). Instead of
Ollama, you can use a free [Groq key](https://console.groq.com/keys) with `--profile api`.
`setup` checks all of these, tells you how to fix anything missing, and is safe to run again.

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

Then open http://localhost:3000 and create an account. You can also sign in as
`demo@example.com` with the `DEMO_PASSWORD` that setup wrote into `.env`. Start an interview
with a sample resume and job description from [`data/samples/`](data/samples/); the people and
companies in them are fictional.

`setup` creates `.venv` and installs the pinned packages. It copies `.env.example` to `.env`
with a random `JWT_SECRET`, pulls the models for your profile, migrates the database and
creates the demo account. `start` runs the API, the worker (only with `REDIS_URL`) and the web
app. `stop` stops them. `doctor` checks Ollama, the models, the database and the ports, and
prints fixes.

### Profiles and hardware

Choose a profile with `setup --profile <name>`. By default, setup picks `gpu6` when it finds an
NVIDIA GPU and `cpu` otherwise. A profile only writes model choices into `.env`.

| Profile | For | Models | Needs |
|---|---|---|---|
| `cpu` | any computer without an NVIDIA GPU | `qwen2.5:1.5b` for every language job, `nomic-embed-text` for search, Whisper `base.en` | 8 GB RAM or more, about 1.3 GB for the models; replies are slower than on a GPU |
| `gpu6` | a 6 GB NVIDIA laptop GPU | the same models on the GPU, Whisper `small` on the CPU | measured on an RTX 3060 6 GB with 16 GB RAM ([docs/LOCAL_MODELS.md](docs/LOCAL_MODELS.md)) |
| `api` | no Ollama | Groq `gpt-oss-20b` (interviewer) and `gpt-oss-120b` (scoring); keyword search instead of embeddings | `GROQ_API_KEY` in `.env` and internet access |

Without a profile, `config/models.yaml` asks for `qwen3.5:4b` and `qwen3.5:9b`, which need
about 10 GB of GPU memory to stay loaded together. The app itself takes about 1.3 GB of disk,
plus the models.

### Docker

```bash
cp .env.example .env            # then set JWT_SECRET to a long random string
docker compose up --build                                                    # NVIDIA GPU
docker compose -f docker-compose.yml -f docker-compose.cpu.yml up --build   # CPU only
```

This runs Postgres with pgvector, Redis, Ollama, the API on :8000, the worker and the web app on
:3000. Ollama pulls the models on the first run. Create the demo account with
`docker compose exec api python seed_demo.py`.

### Optional features

Each feature is off by default and changes nothing while it is off. To turn one on, set it in
`.env` and restart.

| Flag | What it adds | Docs |
|---|---|---|
| `CODING_ROUND=1` | The coding round | [docs/CODING_ROUND.md](docs/CODING_ROUND.md) |
| `VOICE_EMOTION=1` | A voice-tone estimate per spoken answer (experimental, never scored) | [docs/VOICE_EMOTION.md](docs/VOICE_EMOTION.md) |
| `RATE_LIMIT_REDIS=1` | Rate limits per user and per IP, with 429 and `Retry-After` | [docs/SCALING.md](docs/SCALING.md) |
| `METRICS_ENABLED=1` | Prometheus metrics at `/metrics`, and Grafana with `docker-compose.observability.yml` | [docs/SCALING.md](docs/SCALING.md) |
| `STUDY_MODE=1` | Research only: consent before the first interview, and balanced conditions | [docs/RESEARCH.md](docs/RESEARCH.md) |

Every variable is listed and commented in [`.env.example`](.env.example).

## Fine-tuned models

The app works fully with the base models. Three small models were fine-tuned on synthetic data
only, and each is switched on only if a comparison fixed in advance says it helps.

| Model | Base | Result | Used by the app |
|---|---|---|---|
| `interview-chat` (questions, follow-ups) | Qwen2.5-1.5B, QLoRA | Relevance 4.21 vs 3.49 and grounding 0.95 vs 0.04 (automatic rating); follow-up agreement 0.68 vs 0.72 ([chat_compare.md](eval/results/chat_compare.md)) | No, pending the human RQ1 ratings |
| `interview-embed` (search) | all-MiniLM-L6-v2 | Better on generated profiles, worse on the 16 sample-profile queries ([retrieval_compare.md](eval/results/retrieval_compare.md)) | No |
| `interview-judge` (scoring) | Qwen2.5-3B, QLoRA | Not yet compared with human ratings | No |

To try them, `scripts/pull-finetuned.ps1` or `scripts/pull-finetuned.sh` downloads them from
Hugging Face and registers them in Ollama. Then set, for example,
`LLM_CHAT_MODEL=ollama/interview-chat` in `.env`. Training, data and export:
[finetune/README.md](finetune/README.md).

## Load test

k6 at 10, 25 and 50 concurrent users, 60 s per level. Each user signs up, adds documents, runs a
4-question interview and waits for the report. Everything ran on one laptop: an i7-12650H,
SQLite, one API process, and the fake model server, so this measures the app and not a model.

| Users | Requests/s | p50 (ms) | p95 (ms) | Error rate | Interviews finished |
|---:|---:|---:|---:|---:|---:|
| 10 | 7.0 | 315 | 2838 | 1.54% | 23 |
| 25 | 6.2 | 1198 | 7645 | 2.14% | 18 |
| 50 | 5.3 | 4505 | 22096 | 4.55% | 24 |

The app was saturated at 10 users. Most errors were SQLite's single write lock (`database is
locked`), and password hashing also blocked the event loop. Postgres, several API processes
and hashing in a thread pool would lift both limits. Full report:
[load/results/k6_report.md](load/results/k6_report.md).

## Project layout

```text
apps/api/        FastAPI app, Alembic migrations, demo seed
apps/web/        Next.js web app (call room, report, dashboard, coding editor), Playwright tests
core/            AI core without web code: models, retrieval, scoring, speech, interviewer, sandbox
workers/         background worker (arq)
config/          model routing (models.yaml)
data/            question bank, rubrics, skills, coding problems, samples/ (fictional resumes and jobs)
eval/            research harness and results
finetune/        fine-tuning scripts and synthetic training data
load/            k6 load test and results
scripts/         setup, start, stop, doctor, smoke test
docs/            guides; docs/media/ holds the GIFs in this README
k8s/, observability/   Kubernetes manifests, Prometheus and Grafana
tests/           Python tests (unit, API, scripts, docs)
```

## Documentation

| | |
|---|---|
| [docs/RESEARCH.md](docs/RESEARCH.md) | Research questions, study design, running the evaluation |
| [docs/RATING.md](docs/RATING.md) | Blind rating sheets for human raters |
| [docs/SPEECH_EVAL.md](docs/SPEECH_EVAL.md) | Measuring transcription accuracy and filler detection |
| [docs/LOCAL_MODELS.md](docs/LOCAL_MODELS.md) | Local models on a 6 GB GPU, measured |
| [docs/API.md](docs/API.md) | API overview |
| [docs/DEPLOY.md](docs/DEPLOY.md) | Deploying a public demo |
| [docs/KUBERNETES.md](docs/KUBERNETES.md) | Kubernetes manifests, tested on kind |
| [docs/SCALING.md](docs/SCALING.md) | Rate limits, metrics, Grafana |
| [docs/CODING_ROUND.md](docs/CODING_ROUND.md) | The coding round and its sandbox |
| [docs/VOICE_EMOTION.md](docs/VOICE_EMOTION.md) | The experimental voice-tone estimate |
| [docs/GOOGLE_SIGNIN.md](docs/GOOGLE_SIGNIN.md) | Setting up Google sign-in |
| [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md) | A 3-4 minute demo |
| [docs/FUTURE_WORK.md](docs/FUTURE_WORK.md) | What is not done yet |
| [apps/web/DESIGN.md](apps/web/DESIGN.md) | The web app's design plan |
| [finetune/README.md](finetune/README.md) | Fine-tuning the models |
| [CHANGELOG.md](CHANGELOG.md), [SECURITY.md](SECURITY.md) | Releases, reporting a vulnerability |

### Troubleshooting

| Problem | Fix |
|---|---|
| "Ollama not reachable", or reports stay unscored | Start the Ollama app (or `ollama serve`), then run `doctor` again. Or use `--profile api` with a Groq key. |
| Model downloads fail (firewall, proxy) | `ollama pull` needs registry.ollama.ai; Whisper models come from huggingface.co. Allow them, use a mirror (`HF_ENDPOINT`), or copy the model folders from another machine. You can still type your answers. |
| Microphone silent on Windows | In Settings > Privacy & security > Microphone, allow desktop apps and your browser. Use headphones so the interviewer's voice does not interrupt you. |
| Camera black | Another app (Teams, Zoom, OBS) is holding the camera. Close it and reload. The interview works without the camera. |
| Port already in use | `start --api-port 8010 --web-port 3010`, or stop the other program. |
| GPU out of memory | Use `--profile gpu6` or `cpu`, or put the judge on an API (`LLM_JUDGE_MODEL=groq/openai/gpt-oss-120b`). |
| Anything else | `doctor` prints what is wrong and how to fix it. Logs are in `.run/`. |

## Contributing

Issues and pull requests are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) explains the setup, the
tests (pytest, vitest, Playwright) and the research freeze on prompts, models and rubrics.
Please follow the [Code of Conduct](CODE_OF_CONDUCT.md). To regenerate the pictures in this
README, run `npm run screenshots` and `npm run media` in `apps/web`. `npm run media` needs
ffmpeg.

## Citation

If you use this software in research, please cite it ([CITATION.cff](CITATION.cff)):

```bibtex
@software{jeffrey_ai_mock_interview_2026,
  author  = {Jeffrey, Geo},
  title   = {AI Mock Interview: an adaptive, retrieval-grounded mock interviewer with rubric scoring and speech analytics},
  year    = {2026},
  version = {1.0.0},
  url     = {https://github.com/GeoJeffrey/RAG-and-Speech-Analysis-for-AI-Mock-Interviews}
}
```

## Licence

[MIT](LICENSE) © 2026 Geo Jeffrey.

## Acknowledgements

Built on open-source work: [FastAPI](https://fastapi.tiangolo.com/), [Next.js](https://nextjs.org/),
[Ollama](https://ollama.com/), [faster-whisper](https://github.com/SYSTRAN/faster-whisper),
[MediaPipe](https://ai.google.dev/edge/mediapipe), [pgvector](https://github.com/pgvector/pgvector),
[sentence-transformers](https://www.sbert.net/), [Unsloth](https://github.com/unslothai/unsloth),
[llama.cpp](https://github.com/ggml-org/llama.cpp), [CodeMirror](https://codemirror.net/),
[Playwright](https://playwright.dev/) and [k6](https://k6.io/). The base models are from the
Qwen family and all-MiniLM-L6-v2. The type is Atkinson Hyperlegible Next (Braille Institute)
and Courier Prime.
