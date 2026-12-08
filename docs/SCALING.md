# Rate limiting, metrics and load testing

Three pieces, each off by default:

| What | Switch | Code |
|---|---|---|
| Token-bucket rate limiter on every request (per IP and per user) | `RATE_LIMIT_REDIS=1` | `apps/api/app/services/ratelimit.py` |
| Prometheus metrics at `GET /metrics` | `METRICS_ENABLED=1` | `apps/api/app/services/metrics.py` |
| Prometheus + Grafana with a ready dashboard | `docker compose -f docker-compose.observability.yml up -d` | `observability/` |
| k6 load test with up to 50 concurrent interviews | `.\load\run_load_test.ps1` | `load/` |

## Rate limiter

Every request (except `/health` and `/metrics`) takes one token from the bucket of its client
IP and, if it carries a valid access token, one from the bucket of that user. The user is read
from the token itself, without a database query. A bucket holds `burst` tokens and refills at
`per_minute / 60` tokens a second.

| Setting | Default |
|---|---|
| `RATE_LIMIT_USER_PER_MINUTE` / `RATE_LIMIT_USER_BURST` | 120 / 40 |
| `RATE_LIMIT_IP_PER_MINUTE` / `RATE_LIMIT_IP_BURST` | 300 / 100 |

An empty bucket answers **429** with `{"detail": "Too many requests. Try again in N s."}` and
a `Retry-After: N` header (whole seconds until a token is back). CORS stays the outermost
middleware, so the browser can read the 429 and its `Retry-After`.

- **With `REDIS_URL`**: buckets live in Redis, updated by one Lua script, so the check and
  the update are atomic and every API replica shares the same limits (needed once the API
  scales out, `docs/KUBERNETES.md`).
- **Without Redis**, or if Redis stops answering: the same token bucket in process memory,
  per replica (a warning is logged and requests are still limited).
- Behind a proxy or ingress, start uvicorn with `--proxy-headers` (and
  `--forwarded-allow-ips`) so the per-IP limit sees the client's address, not the proxy's.
- The existing per-endpoint limits (`AUTH_RATE_PER_MINUTE`, `LLM_RATE_PER_MINUTE`) still apply
  on top; while `RATE_LIMIT_REDIS=0` they are the only limits, exactly as before.

Tested in `tests/test_scale.py`: burst, refusal and refill; 429 with `Retry-After` and CORS
headers; `/health` never limited; one user's bucket separate from another's on the same IP;
nothing changes while off; and the Lua script against a real Redis (CI runs a Redis service),
with two "replicas" sharing one bucket under concurrent requests.

## Metrics

With `METRICS_ENABLED=1`, `GET /metrics` serves (Prometheus text format):

| Metric | Labels | What |
|---|---|---|
| `http_requests_total` | method, route, status | requests, by route **template** (`/sessions/{session_id}`) |
| `http_request_duration_seconds` | method, route | latency histogram |
| `http_errors_total` | route, kind | 5xx answers and unhandled exceptions |
| `rate_limited_total` | route | 429s from the limiter |
| `llm_request_duration_seconds`, `llm_requests_total` | role, provider, ok | every model attempt, failed ones too |
| `interview_active_sessions` | | sessions in progress (database, read at scrape time) |
| `scoring_queue_depth` | | answers waiting to be scored (database) |
| `arq_queue_length` | | jobs waiting in Redis (with `REDIS_URL`) |

The worker (`workers/worker.py`) serves its own model-call metrics on `WORKER_METRICS_PORT`
(default 9101), since the judge runs there when Redis is used. `/metrics` has no login: keep
it off the public internet (scrape it inside the cluster or network).

## Prometheus and Grafana

```bash
# API with METRICS_ENABLED=1 on port 8000, then:
docker compose -f docker-compose.observability.yml up -d
# Grafana http://localhost:3001 (opens on the dashboard), Prometheus http://localhost:9090
```

Prometheus scrapes `host.docker.internal:8000` and `:9101` every 5 s
(`observability/prometheus.yml`). Grafana is provisioned with the Prometheus data source and
the **AI Mock Interview: API** dashboard (`observability/grafana/dashboards/interview.json`):
active interviews, scoring backlog, requests per second, error rate, requests and p50/p95
latency by route, errors and 429s, model-call p95 by role, model calls ok/failed, and queues.
A test checks every dashboard query uses a metric the API exports. The compose file was not
started on this laptop (Docker was not running), so the dashboard has not been seen live.

## Load test (k6)

`load/k6_interview.js`: each virtual user signs up, pastes a resume and a job description,
waits until both are read, runs a 4-question interview with text answers (1-2 s of
"thinking" between answers) and waits for the report, then starts again.
`load/run_load_test.ps1` runs it at 10, 25 and 50 users for 60 s each against a throwaway
setup:

- the **fake model server** (`tests/fake_llm_server.py`): no Groq, no GPU, no Ollama;
- the API on **port 8001** with a **new SQLite database in a temporary folder**: the study
  database is never opened;
- `METRICS_ENABLED=1`, so the server's own per-route latency is saved too;
- both processes at **below-normal CPU priority**, stopped and deleted at the end.

```powershell
.\load\run_load_test.ps1 -Python path\to\python.exe -K6 path\to\k6.exe
```

Results: `load/results/k6_report.md` (with the raw k6 summaries, the server metrics and a
summary of the API's error log next to it). From the run on 8 Dec:

| Users | Requests/s | p50 (ms) | p95 (ms) | Error rate |
|---:|---:|---:|---:|---:|
| 10 | 7.0 | 315 | 2838 | 1.54% |
| 25 | 6.2 | 1198 | 7645 | 2.14% |
| 50 | 5.3 | 4505 | 22096 | 4.55% |

The single SQLite process was saturated by 10 users: SQLite's one write lock (`database is
locked` was nearly every error), one event loop doing password hashing and scoring, and k6
on the same laptop. Postgres, more API replicas with Redis workers, and hashing in a thread
pool are the next steps; the report has the details.
