# Coding round

Two ways to meet it:

1. **Inside an interview** (technical, mixed and panel rounds): a checkbox, *Include a coding
   question*, on the setup page (on by default, with a language choice). Not shown in study mode
   (`STUDY_MODE=1`), never in an HR or stress round.
2. **On its own**: *Or practise a coding problem* on the documents step.

`CODING_ROUND=0` is the global kill switch (the checkbox and the standalone round disappear).

## The coding question inside an interview

The interviewer brings it in after 2 to 3 spoken questions (technical), mid-interview (mixed) or
after 2 (panel, where the technical lead asks it). The problem is chosen from the job's and the
resume's skills and the candidate's level (fresher: easy, easy-medium; 3+ years: medium), never one
from the candidate's last three sessions.

What happens, in order:

1. The interviewer says: "Let's do a short coding problem. You have 20 minutes. I'll put it on the
   screen. ..." The statement, two examples, an editor and **Run examples** take the screen; the
   interviewers shrink to a strip and the captions stay.
2. Limits: easy 15, medium 20, hard 25 minutes (`CODING_MINUTES_*`). A countdown is shown; the
   interviewer says "About N minutes left." at the halfway point and "Two minutes left; start
   wrapping up." at two minutes. For a quick try, set `CODING_TIME_LIMIT_S=60`.
3. The candidate may think aloud (the microphone is transcribed, saved and given to the reviewer),
   ask clarifying questions by voice or in the *Ask* box (short answers about the problem only: the
   reply is checked and never contains code or the algorithm), take up to **two hints** (recorded and
   counted against the coding score), run the examples as often as they like, or press **I'm done**.
4. Quiet for three minutes with no code change: one gentle "Want to talk me through what you're
   thinking?" (`CODING_SILENCE_S`).
5. At zero: "Time's up, let's look at what you have." The current code is submitted even if it is
   unfinished and tested against the hidden tests in the sandbox. The interviewer speaks a short
   review (what works, the approach, time and space complexity, one thing to improve) and asks at
   most one follow-up question, then says "Thanks. Let's move on." and asks the next question. "I'm
   done" does the same, with "Thanks, let's look at what you have."

The clock is the **server's** (`coding_attempts.deadline_at`): a refresh or a reconnect restores
the problem, the code (autosaved) and the remaining time. Leaving the interview submits what was
saved and reviews it in the background.

The coding score (tests passed with partial credit, approach, complexity, clarity, communication,
minus hints) is kept in `coding_attempts`, separate from the answer rubric and the research tables.
The report has a **Coding question** section: the problem, time used against the limit, tests
passed, hints used, the final code, the interviewer's review and a stronger approach.

### Sandbox

Candidate code runs in a throwaway Docker container (no network, 128 MB, half a CPU, 5 s, read-only
file system, non-root user) when Docker works, otherwise in a limited local subprocess. The screen
says which, and it never runs inside the API process.

## Standalone round

An optional round: one programming problem in Python or JavaScript, run on tests in a
sandbox, then short feedback from the interviewer model and a coding score.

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
