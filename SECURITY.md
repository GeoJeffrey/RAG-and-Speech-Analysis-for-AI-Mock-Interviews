# Security

## Reporting a vulnerability

Please report security problems privately, not in a public issue: use GitHub's
**Report a vulnerability** button on the repository's Security tab (private vulnerability
reporting). Include what you found, how to reproduce it and what it affects. You will get an
answer within a week. Please give a reasonable time to fix the problem before you disclose it.

Supported: the latest release (`v1.x`) and `master`.

## Notes for people running the app

- **Secrets** live in `.env`, which is git-ignored. `setup` generates a random `JWT_SECRET`;
  in `ENVIRONMENT=production` the API refuses a weak one. Never commit `.env`.
- **Coding round sandbox** (`CODING_ROUND=1`, off by default). With Docker, candidate code runs
  in a throwaway container with no network, 128 MB of memory, half a CPU, a 5 s limit, a
  read-only file system, no capabilities and a non-root user; only the test inputs go in. The
  fallback without Docker is a limited local process (time and memory limits, empty
  environment, temporary folder) and is **not a security boundary**: use it only for your own
  practice, never with untrusted users. Code never runs inside the API process.
- **`/metrics`** (`METRICS_ENABLED=1`) has no login: keep it on a private network.
- **Rate limits**: per-endpoint limits on sign-in and model calls are always on;
  `RATE_LIMIT_REDIS=1` adds per-user and per-IP limits. Behind a proxy, run uvicorn with
  `--proxy-headers` so the per-IP limit sees real client addresses.
- **Uploads** are limited to PDF, Word, text and Markdown, 10 MB by default, stored outside the
  web root and served only to their owner.
- **Camera**: video is analysed in the browser; only numbers are sent to the server.

## Past incident

An API key was committed in an early prototype (June 2026) and removed in a later commit, but
it remains in the git history. That key has been revoked and no longer works. No other secret
has been found in the history (scanned with gitleaks and a pattern search before v1.0.0).
