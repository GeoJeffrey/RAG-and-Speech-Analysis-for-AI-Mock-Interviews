## What and why

## How it was tested

- [ ] `python -m pytest -q tests`
- [ ] `npm run typecheck && npm run test` in `apps/web` (if the web app changed)
- [ ] New or changed behaviour has a test

## Checklist

- [ ] No secrets, personal data, recordings, ratings or model weights
- [ ] New environment variables are in `.env.example`; new features are off by default
- [ ] Database changes are in a new Alembic migration
- [ ] Docs updated (README, `docs/`, `CHANGELOG.md`)
- [ ] Research code (judge, interviewer, prompts, rubrics, question bank, retrieval): unchanged, or the effect on the study is explained above
