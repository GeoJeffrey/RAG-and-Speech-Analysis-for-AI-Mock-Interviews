# Deploying the public demo

The demo runs the API, the web app and Postgres with pgvector on a free host, uses Groq for
every model call, and has a shared demo account with one finished example interview and its
report. Everything needed is in the repository:

| File | What it does |
|---|---|
| `render.yaml` | Render Blueprint: the API (Docker), the web app (Node), Postgres 16, environment |
| `apps/api/Dockerfile` | The API image |
| `apps/api/start.sh` | The API's start command on a host: migrations, the demo seed, the server |
| `apps/api/seed_demo.py` | Creates the demo account and its example interview (`--reset` recreates it) |
| `data/demo/example_interview.yaml` | The example interview: a fictional candidate, written by hand |

**Status (8 December 2026): not deployed; you create the Render account and deploy.** The
Blueprint was re-checked against the final `master` (with the coding round, voice tone,
rate limiting, metrics and Kubernetes merged): `tests/test_render_demo.py` checks that Groq
serves every chat role, no secret value is in `render.yaml`, the demo account is seeded on
every start, and the optional features stay off. The browser test `apps/web/e2e/demo.spec.ts`
seeds the demo account with the same script and signs in to its dashboard, report and PDF.
The steps below take about 20 minutes on Render. For the live demo, see `docs/DEMO_SCRIPT.md`.

## What runs where

- **API**: a free Render web service built from `apps/api/Dockerfile`. On every start
  `apps/api/start.sh` runs `alembic upgrade head`, then `python seed_demo.py --reset` (while
  `DEMO_RESET_ON_START=1`; without `--reset` otherwise; skipped when `DEMO_EMAIL` is empty),
  then `uvicorn` on Render's `$PORT`.
- **Worker**: not a separate service. Render's background workers are paid; without
  `REDIS_URL` the API runs the same jobs (scoring, reports) in-process, which is enough for a
  demo. To use the arq worker instead, add a Render Key Value (Redis) instance and a
  background worker with the command `arq workers.worker.WorkerSettings` (paid plan), and set
  `REDIS_URL` on both.
- **Web**: a free Render web service with the Node runtime (`npm ci && npm run build`,
  `npm start`) in `apps/web`.
- **Database**: Render Postgres 16 (free). The first migration runs
  `CREATE EXTENSION IF NOT EXISTS vector`; Render's Postgres supports pgvector.
- **Models**: Groq: `gpt-oss-20b` for the interviewer (chat and question writing) and
  `gpt-oss-120b` for scoring and reports. Groq has no embedding models, so documents are
  stored without vectors and retrieval uses keyword search (BM25). The app already falls back
  to it whenever embeddings are unavailable; dense retrieval would need an embeddings API.
- **Speech**: faster-whisper runs inside the API with `WHISPER_MODEL=base.en`. A free
  instance has 512 MB of memory, so spoken answers may be slow or fail under load; typed
  answers always work. A paid instance with 2 GB can use the default `small` model.

Free-tier limits to know (check Render's current terms): free web services sleep after about
15 minutes without traffic and take a minute to wake; free Postgres databases expire after a
limited period and must then be recreated or upgraded.

## Optional features on the demo

All stay off (they are unset in `render.yaml`, and unset means off):

- **Coding round** (`CODING_ROUND`): Render has no Docker inside a service, so code would run
  in the local-process fallback, which is not a security boundary for anonymous visitors.
- **Voice tone** (`VOICE_EMOTION`): the model file alone is about 380 MB, too much beside
  Whisper on a free instance with 512 MB of memory.
- **Rate limiter and metrics** (`RATE_LIMIT_REDIS`, `METRICS_ENABLED`): the per-endpoint
  limits are already on; `/metrics` has no login, so it should not be public.

Their database tables (migrations `0012_coding_attempts` and `0013_turn_emotions`) are still
created by `alembic upgrade head` on start; they stay empty and change nothing.

## Render, step by step

1. **Groq key.** Create an API key at https://console.groq.com/keys (a free account). Keep it
   for step 4.
2. **Render account.** Sign up at https://render.com with GitHub and allow access to the
   `RAG-and-Speech-Analysis-for-AI-Mock-Interviews` repository.
3. **Blueprint.** In the Render dashboard choose **New → Blueprint**, pick the repository and
   the `master` branch. Render reads `render.yaml` and lists `interview-db`, `interview-api`
   and `interview-web`.
4. **Values Render asks for** (the `sync: false` entries):
   - `GROQ_API_KEY`: the key from step 1.
   - `DEMO_PASSWORD`: the password visitors will use for the demo account (at least 8
     characters; it is public, so do not reuse a real password).
   - `CORS_ORIGINS`: `https://interview-web.onrender.com`.
   - `NEXT_PUBLIC_API_URL`: `https://interview-api.onrender.com`.
   - `GOOGLE_CLIENT_ID`: leave empty, or see `docs/GOOGLE_SIGNIN.md` and add
     `https://interview-web.onrender.com` to the client's JavaScript origins.

   Render names services `<name>.onrender.com` when the name is free. If it adds a suffix
   (for example `interview-api-x1y2.onrender.com`), the real addresses appear on each
   service's page once it exists.
5. **Apply** the Blueprint. The database starts first, then the API (about 5-10 minutes for
   the first Docker build), then the web app.
6. **Fix the addresses if Render changed them.** If either address differs from step 4,
   set `CORS_ORIGINS` on `interview-api` to the web address and `NEXT_PUBLIC_API_URL` on
   `interview-web` to the API address, then on `interview-web` choose **Manual Deploy →
   Clear build cache & deploy**: `NEXT_PUBLIC_API_URL` is read when the web app is built.
7. **Check it.**
   - `https://interview-api.onrender.com/health` returns `{"status": "ok"}`.
   - The API log shows `created demo account demo@example.com with one finished interview`.
   - Open the web address, sign in as `demo@example.com` with the demo password: the
     dashboard lists one Backend Engineer interview; its report shows the score, the rubric
     chart, every question and a **Download PDF** button; the practice plan lists a skill.
   - Create a new account and run a short interview to check Groq: questions should be
     written for the pasted resume and job description.

## Keeping the demo tidy

- The demo account is recreated on every API start while `DEMO_RESET_ON_START=1`, which
  removes whatever visitors did with it. Set it to `0` to keep their changes.
- Visitors cannot delete the demo account: the API refuses when the user is `DEMO_EMAIL`.
- To reset it by hand, restart the API service (or run `python seed_demo.py --reset` in a
  shell on the service, on plans that have one).

## Fly.io instead

Fly.io needs a payment card even for small machines. With an account and `flyctl`:

```bash
fly launch --no-deploy --dockerfile apps/api/Dockerfile --name interview-api
fly postgres create --name interview-db        # or Fly's managed Postgres; enable the vector extension
fly postgres attach interview-db -a interview-api
fly secrets set -a interview-api GROQ_API_KEY=... JWT_SECRET=$(openssl rand -hex 32) \
    LLM_CHAT_MODEL=groq/openai/gpt-oss-20b LLM_QGEN_MODEL=groq/openai/gpt-oss-20b \
    LLM_JUDGE_MODEL=groq/openai/gpt-oss-120b DEMO_EMAIL=demo@example.com DEMO_PASSWORD=... \
    DEMO_RESET_ON_START=1 WHISPER_MODEL=base.en CORS_ORIGINS=https://interview-web.fly.dev
fly deploy -a interview-api
```

Set the API's start command to `sh start.sh` (in `fly.toml`, `[processes] app = "sh start.sh"`,
with `PORT=8000` and the internal port 8000), and deploy the web app as a second
app from `apps/web` with `NEXT_PUBLIC_API_URL=https://interview-api.fly.dev` set at build
time.

## Locally, the same way

```bash
docker compose up --build                       # Postgres with pgvector, Redis, Ollama, API, worker, web
docker compose exec api python seed_demo.py     # the demo account
```
