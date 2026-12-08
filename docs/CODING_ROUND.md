# Coding round

An optional round: one programming problem in Python or JavaScript, run on tests in a
sandbox, then short feedback from the interviewer model and a coding score. It is **off by
default** and does not touch the interview flow, the judge, the rubrics or the research tables.

## Switch it on

```bash
# .env (API)
CODING_ROUND=1
# CODING_SANDBOX=auto        # auto (default): Docker when `docker info` works, else a local process
# CODING_PYTHON_IMAGE=python:3.12-alpine
# CODING_NODE_IMAGE=node:20-alpine
```

Restart the API. On **New interview**, a **Coding** round appears (and a link on the documents
step: a coding round needs no resume or job description). Pick a difficulty and start.

With Docker, pull the two images once so the first run is not slow:
`docker pull python:3.12-alpine node:20-alpine`.

## What the candidate sees

- The problem, two worked examples, and how many hidden tests there are.
- A CodeMirror editor (Python or JavaScript), a timer (15, 25 or 40 minutes by difficulty;
  it keeps counting past zero), **Run examples** (the two visible examples, with input,
  expected and actual output, and anything printed) and **Submit**.
- After **Submit**: every test (examples and hidden) is run once. Hidden tests show only
  passed or failed and why (wrong answer, error, time limit), never their input.
- Then the interviewer's feedback: approach, time and space complexity, edge cases, and one
  follow-up question, plus the coding score.

## Problems

15 problems in `data/coding_problems/*.yaml`: 5 easy, 7 medium, 3 hard, covering arrays,
strings, hash maps, two pointers, a stack, binary search, dynamic programming, trees and
graphs. Each has 2 visible examples and 6-8 hidden tests. Expected outputs are computed by a
reference solution (`data/coding_problems_gen.py` writes the files), and a test runs every
reference solution against its own tests in the sandbox.

## The sandbox (`core/coding/sandbox.py`)

Candidate code never runs in the API process. Only the test **inputs** go into the sandbox;
expected outputs stay in the API and are compared after the run, so code cannot read them.

| | Docker (preferred) | Local process (fallback) |
|---|---|---|
| Network | none (`--network none`) | blocked inside the harness only (Python `socket` patched; JavaScript runs in a `vm` context without `require`) |
| Memory | 128 MB, no swap | 128 MB (rlimit on Linux/macOS, a Job Object on Windows; Node's heap flag) |
| CPU | 0.5 CPU, 64 processes | the CPU-time rlimit on Linux/macOS |
| Time | 5 s (`timeout -s KILL 5` in the container) | 5 s wall clock, then the process is killed |
| Filesystem | read-only root, 16 MB `noexec` /tmp, harness mounted read-only | a temporary folder as working directory |
| User | non-root (65534), all capabilities dropped, `no-new-privileges` | the API's user, empty environment |

**The local-process mode is not a security boundary.** A determined user can escape the
Python socket patch or Node's `vm` context. It is fine for practising on your own machine;
for anything public, run Docker. The page shows a notice whenever the fallback is in use.

At most two sandboxes run at once per API process; runs are rate-limited per user
(`CODING_RUNS_PER_MINUTE`, default 20).

## Review and score (`core/coding/review.py`)

After a submission, a background job asks the interviewer model (the `chat` role, through
the usual model client) for a short review with a new, versioned prompt
(`coding_review/v1`; the interview prompts are unchanged). The coding rubric
(`data/coding_rubric.yaml`) scores four criteria from 1 to 5:

| Criterion | Weight | From |
|---|---|---|
| correctness | 0.4 | the tests: 1 + 4 x passed / total |
| approach | 0.2 | the model |
| complexity | 0.2 | the model |
| clarity | 0.2 | the model |

If the model fails, the test result and correctness are kept, the overall is left empty and
the page says the feedback is missing. Everything is stored in `coding_attempts` (migration
0012, a new table only), never in turns, turn scores, sessions or the study tables.

## API

| Method | Path | |
|---|---|---|
| GET | `/coding/config` | Whether it is on, and which sandbox is in use |
| GET | `/coding/problems` | The 15 problems (titles only) |
| POST | `/coding/attempts` | Start: `{difficulty}` or `{problem_id}` |
| GET | `/coding/attempts`, `/coding/attempts/{id}` | Your attempts; one attempt with its result and review |
| POST | `/coding/attempts/{id}/run` | Run the two examples (not scored) |
| POST | `/coding/attempts/{id}/submit` | Run every test, then review in the background |

All of them answer 404 while `CODING_ROUND=0`.

## Tests

`tests/test_coding.py`: the problem bank; every reference solution passes; correct and
wrong answers; an infinite loop stopped at 5 s; a memory bomb stopped at 128 MB; a network
attempt blocked; a syntax error reported; expected outputs never sent into the sandbox; the
Docker command carries every limit; the rubric; and the API flow (hidden while off; start,
run, submit, review with a fake model; hidden tests never reveal their input). The sandbox
tests run on the local process everywhere and on Docker where a Docker daemon answers.

## Limits

- One problem per round; the coding score is not fed into the skill model.
- The review reads the code but not a spoken explanation.
- Python and JavaScript only.
