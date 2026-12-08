# Demo script (3-4 minutes)

For a live demo of the deployed app (`docs/DEPLOY.md`) or a local run. Every step works
with Groq as the only model provider. Times are a guide; the whole run is about 3½ minutes.

**Before you start (2 minutes, not on camera)**
- Wake the free Render services: open the web address and `…/health` on the API a minute
  before; a sleeping free service takes about a minute to start.
- Have a resume (PDF) and a job description (text) ready to paste or upload.
- Use Chrome with headphones, so the interviewer's voice does not trigger barge-in.
- Keep the demo account's password at hand (`DEMO_PASSWORD`).

## 1. Sign in (0:00-0:20)

Open the web address. Say: *"A mock interviewer that reads your resume and the job
description, asks adaptive questions out loud, and scores answers against a rubric."*
Click **Sign in**, use `demo@example.com` and the demo password (or **Sign in with Google**
if it is set up).

## 2. Dashboard and practice plan (0:20-0:50)

The dashboard opens with one finished Backend Engineer interview, the per-skill progress
chart and the **practice plan**. Point at a weak skill: *"Skills scored low come back for
review after 1, 3, 7 and 14 days; each review is a three-question focused session."*

## 3. Upload a resume and a job description (0:50-1:20)

**New interview** → upload the resume PDF, paste the job description. When both are read,
show the match panel: *"Required skills on the resume, and the ones missing: the interviewer
knows least about those, so it asks there first."* Click **Continue**, keep **Mixed**, pick
**4 questions**, **Start interview**.

## 4. Interview (1:20-2:30)

On the join screen, click **Check my microphone**, then join. The interviewer speaks the first
question; answer one question out loud for about 20 seconds (captions appear as you speak).
Answer the second by typing (keyboard icon) to show both modes. Open the side panel to show
the question list. Then **Leave** → **Leave and see my report** (or finish the 4 questions).

Say while it scores: *"Each answer is scored in the background by a judge model, several
times, with the median kept; evidence quotes must appear in the answer or they are dropped."*

## 5. Report (2:30-3:10)

Back on the demo account's finished interview (Dashboard → the Backend Engineer interview)
if your own is still scoring. Show the overall score, **Practise next**, **How you came
across** (pace, fillers, eye contact, posture), the rubric chart, and one question with its
evidence quotes and "Based on your resume: …".

## 6. PDF export (3:10-3:30)

Click **Download PDF** on the report and open it: the same report, ready to share.

## 7. Close (3:30-3:40)

*"It runs fully locally on a 6 GB laptop GPU with Ollama, or on any API provider; this
demo uses Groq. The judge's agreement with human raters is measured in the evaluation
harness."*

## If something goes wrong

| Problem | Do this |
|---|---|
| The page spins for a minute | The free service was asleep; wait, or open `…/health` first |
| "Cannot reach the server" | `NEXT_PUBLIC_API_URL` or `CORS_ORIGINS` is wrong (`docs/DEPLOY.md`, step 6) |
| Microphone silent | Use the typed answer; on Windows check the input device is not muted |
| The report keeps "Scoring" | Groq's free limit may be hit; show the demo account's finished report instead |
| The demo account looks changed | Restart the API service: it recreates the account (`DEMO_RESET_ON_START=1`) |

## Screenshots for slides

`cd apps/web && npm run screenshots` refreshes every page at desktop and phone sizes in
`apps/web/screenshots/`, including the demo account's dashboard, practice plan and report
(`e2e/demo.spec.ts`). It runs against the fake model server: no key, no GPU, and it never
touches a real database.
