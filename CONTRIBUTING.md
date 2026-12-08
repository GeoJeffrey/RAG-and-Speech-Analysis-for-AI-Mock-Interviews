# Contributing

Thanks for helping. Issues and pull requests are welcome; for a large change, open an issue
first so we can agree on the approach.

## Set up

Follow the Quick start in the [README](README.md): `scripts/setup.ps1` on Windows or `scripts/setup.sh`
elsewhere installs everything into `.venv` and `apps/web/node_modules`. For development
without Ollama or a key, use the fake model server, which answers every model call with
fixed replies:

```bash
python tests/fake_llm_server.py                    # port 11999
# in another terminal, point every role at it:
OLLAMA_BASE_URL=http://127.0.0.1:11999/v1 LLM_CHAT_MODEL=ollama/fake LLM_QGEN_MODEL=ollama/fake \
  LLM_JUDGE_MODEL=ollama/fake LLM_EMBED_MODEL=ollama/fake scripts/start.sh
```

For hot reload, run the API with `uvicorn app.main:app --reload` in `apps/api` and the web
app with `npm run dev` in `apps/web`.

## Tests

```bash
python -m pytest -q tests                 # Python: unit, API, scripts, docs (use the .venv Python)
cd apps/web && npm run typecheck && npm run test     # TypeScript and unit tests (vitest)
cd apps/web && npx playwright install chromium && npm run e2e   # browser tests, fake model
python scripts/smoke_test.py --api http://127.0.0.1:8000 --web http://localhost:3000   # a running app
```

CI runs all of these, plus a fresh-clone setup on Ubuntu and Windows, migrations on Postgres,
a Docker Compose boot and a Kubernetes deploy on kind (when `k8s/` changes). A pull request
is merged only when CI is green.

Add tests with every change: a unit test in `tests/` for Python, a vitest next to the code in
`apps/web/lib` for TypeScript, an e2e spec in `apps/web/e2e` for a user-visible flow.

## Branches and commits

- Branch from `master`; one topic per branch and pull request.
- Commit messages: a short imperative summary line ("Add X", "Fix Y"), then why, if it is not
  obvious. Keep commits focused; do not mix refactoring with behaviour changes.
- Never commit secrets (`.env`), personal data, interview recordings, ratings, consent
  records or model weights. `.gitignore` covers the usual paths; check `git status` anyway.
- New database tables or columns go in a new Alembic migration
  (`alembic revision -m "..."` in `apps/api`); do not edit old migrations.
- New environment variables go in `.env.example` with a comment (a test checks this).
- Every new optional feature is off by default behind a flag.

## Research code

The judge, interviewer, prompts, rubrics, question bank and retrieval are what the study
measures. Changes to them must keep results comparable: version prompts (`core/llm/prompts.py`
has a version per prompt that is stored with every score) rather than editing them in place,
and say in the pull request which research question the change affects.

## Adding content

**A question** (`data/question_bank/<family>.yaml`): add a line with a unique `id`, a `skill`
id from `data/skills.yaml`, `type` (`technical`, `behavioural` or `situational`),
`difficulty` (1 easy, 2 medium, 3 hard), the question `text` and a `rubric_hint` (what a
strong answer covers). `python -m pytest -q tests` checks the bank.

**A skill** (`data/skills.yaml`): add `{id, name, category, aliases}`. Aliases are matched as
whole words, case-insensitively, in resumes and job descriptions. Never rename an id that
sessions may already use. Add at least a few questions for the new skill.

**A coding problem** (`data/coding_problems_gen.py`): add a `problem(...)` call with the
statement, a reference solution in Python, two visible examples and at least six hidden
tests (inputs only: expected outputs are computed from the reference solution), then
regenerate the YAML files:

```bash
python data/coding_problems_gen.py data/coding_problems
python -m pytest -q tests/test_coding.py
```

**A sample document** (`data/samples/make_samples.py`): fictional people and companies only,
marked as fictional.

## Code style

Python: type hints, small functions, no new heavy dependencies without discussion; pinned
versions in `apps/api/requirements.txt`. TypeScript: strict mode, no `any` without a reason.
Write docs and UI text in plain, short sentences.

## Conduct

Everyone taking part follows the [code of conduct](CODE_OF_CONDUCT.md).
