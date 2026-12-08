# API overview

The API serves interactive docs at `/docs` (OpenAPI) when it runs.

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

