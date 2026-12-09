# Changelog

All notable changes to this project. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Removed
- Removed Dependabot config

## [1.0.0] - 2026-12-08

First public release.

### Interview
- Resume and job description upload (PDF, Word, text), parsed and searched with hybrid
  retrieval (embeddings plus keyword search); the skill gap between them drives the questions.
- Adaptive interviewer: a per-skill model picks the next skill and difficulty; a question
  writer phrases each question from the resume and job description, with a 319-question
  hand-written bank as the fallback and baseline.
- Live interview over a WebSocket: spoken replies, live captions while you answer,
  transcription at pauses (faster-whisper), barge-in, a panel round with two personas, typed
  answers as an alternative.
- Rubric judge: several samples with the median kept, evidence quotes checked against the
  answer.
- Delivery feedback: pace, pauses, context-aware fillers, pitch; eye contact, posture and
  fidgeting from MediaPipe in the browser.
- Report with per-question feedback and "practise next", PDF download, per-skill progress,
  spaced-repetition practice plan.

### Accounts, privacy, operations
- Email and Google sign-in, per-user data isolation, data export and delete-everything,
  recordings deleted after 30 days.
- Local-first model layer (Ollama) with Groq, OpenAI, Gemini and Anthropic as options per
  role; every model call traced with tokens, latency and cost (optional Langfuse).
- FastAPI, SQLite or Postgres with pgvector, Alembic migrations, Redis and arq worker (or
  in-process jobs), Docker Compose (GPU or CPU-only), Render Blueprint for a public demo.
- One-command setup, start, stop and doctor scripts for Windows, macOS and Linux with
  hardware profiles (`cpu`, `gpu6`, `api`); fictional sample resumes and job descriptions.

### Optional features (off by default)
- Coding round (`CODING_ROUND=1`): 15 problems, Docker sandbox or a limited local process,
  AI review, separate coding score.
- Voice-tone estimate (`VOICE_EMOTION=1`): experimental, not validated, never a score.
- Rate limiting (`RATE_LIMIT_REDIS=1`) and Prometheus metrics (`METRICS_ENABLED=1`) with a
  Grafana dashboard; a k6 load test with laptop-scale results.
- Kubernetes manifests with autoscaling, tested on kind in CI.

### Research
- Evaluation harness: agreement metrics (QWK, Spearman, MAE, bootstrap CIs, human ceiling),
  blind rating sheets, question relevance (RQ1), judge agreement (RQ2), simulated adaptive vs
  fixed questioning (RQ3, results included), speech ablation (RQ4), fairness check, speech
  recognition accuracy.
- Study mode: consent screen and balanced experiment conditions.
- Fine-tuning pipeline for small local models (judge, interviewer, embeddings) on synthetic
  data, with GGUF export and Hugging Face publish and pull scripts. The fine-tuned models are
  optional; none is switched on by default.

### Known limits
- The voice-tone estimate is not validated against human labels.
- The load test ran on one laptop with SQLite: its numbers are not a capacity claim.
- The local-process coding sandbox (without Docker) is not a security boundary.

[1.0.0]: https://github.com/GeoJeffrey/RAG-and-Speech-Analysis-for-AI-Mock-Interviews/releases/tag/v1.0.0
