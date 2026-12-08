# Load test report (k6)

Run on Tue 8 Dec with `load/run_load_test.ps1`: `load/k6_interview.js` at 10, 25 and 50
concurrent virtual users, 60 s per level. Each user signs up, pastes a resume and a job
description, waits for them to be read, runs a 4-question interview with typed answers and
waits for the report, then starts again.

**Setup (all on one laptop, nothing touched the study):**

- i7-12650H (16 logical CPUs), 15.7 GB RAM, Windows 11. k6 v0.57.0 ran on the same machine.
- The API: one uvicorn process on port 8001, scoring jobs in-process (no Redis), with a new
  **SQLite** database in a temporary folder that was deleted afterwards. The study database
  and the running app on port 8000 were never opened.
- The fake model server (`tests/fake_llm_server.py`) answering instantly, so this measures
  the app and not a model. No Groq, GPU or Ollama.
- Both servers at below-normal CPU priority; `METRICS_ENABLED=1`, rate limiter off, the
  per-endpoint auth and model limits raised so they did not refuse the test users.

## Results

| Users | Requests/s | p50 (ms) | p95 (ms) | Error rate | Requests | Interviews finished |
|---:|---:|---:|---:|---:|---:|---:|
| 10 | 7.0 | 315 | 2838 | 1.54% | 518 | 23 |
| 25 | 6.2 | 1198 | 7645 | 2.14% | 747 | 18 |
| 50 | 5.3 | 4505 | 22096 | 4.55% | 638 | 24 |

Per step, p50 / p95 in ms (requests):

| Users | register | document | document_status | start | answer | report |
|---:|---|---|---|---|---|---|
| 10 | 752 / 5804 (35) | 363 / 4104 (64) | 134 / 606 (118) | 478 / 3545 (29) | 629 / 5948 (106) | 269 / 629 (166) |
| 25 | 3763 / 7867 (42) | 1876 / 7201 (74) | 2171 / 6561 (74) | 2535 / 8396 (33) | 4137 / 8795 (113) | 130 / 5315 (411) |
| 50 | 5247 / 15578 (65) | 3353 / 13789 (114) | 3212 / 7668 (116) | 3983 / 9069 (56) | 13629 / 30040 (180) | 4464 / 16436 (107) |

Server side (the API's /metrics, all levels together), slowest routes by mean time:

| Route | Mean (ms) | Requests |
|---|---:|---:|
| `POST /sessions/{session_id}/answer` | 7828 | 402 |
| `POST /auth/register` | 4517 | 133 |
| `POST /sessions` | 3257 | 118 |
| `POST /documents/text` | 3237 | 250 |
| `GET /documents/{document_id}` | 2128 | 308 |
| `GET /sessions/{session_id}/report` | 1661 | 687 |
| `GET /health` | 13 | 1 |

"Error rate" is failed HTTP requests out of all requests. Raw data: `k6_summary_10.json`,
`k6_summary_25.json`, `k6_summary_50.json`, `server_metrics.txt` (the API's `/metrics` at the
end) and `api_errors_summary.txt`.

## What the bottleneck was

**The app was saturated by 10 users on this setup, and the laptop setup is the main limit.**
Throughput fell as users were added (7.0 → 6.2 → 5.3 requests/s) while the median latency
rose 14 times, so extra users only queued.

1. **SQLite's single write lock.** Every answer, sign-up and document writes to the
   database, and SQLite lets one writer in at a time. The API logged 136 tracebacks, almost
   all `database is locked` (122), plus 12 connection-pool timeouts (pool of 5 + 10 overflow)
   and 2 rolled-back sessions. These are the failed requests in the error rate.
2. **One process, one event loop.** Password hashing (scrypt) runs on the event loop and
   blocks it for every sign-up, which is why `register` is slow even though it is simple.
   Scoring jobs run in the same process and compete with requests.
3. **The laptop itself.** k6, the fake model server and the API shared one machine, at low
   priority, beside the normal desktop.

So these numbers are a floor for one SQLite process on a laptop, not the capacity of the
design.

## What would raise it

- Postgres instead of SQLite (already used by `docker-compose.yml` and the Kubernetes
  manifests). This removes the lock errors.
- Several API processes or replicas, with scoring on Redis workers (`docs/KUBERNETES.md`
  autoscales both from 1 to 5).
- Hash passwords in a thread pool (`run_in_threadpool`) so sign-ups do not block other
  requests.
- Run k6 from another machine.

Not repeated against Postgres in this project: there was no time before submission.
