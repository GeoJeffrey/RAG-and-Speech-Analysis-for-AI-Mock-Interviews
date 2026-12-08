# Future work

## Fine-tuning Whisper (speech-to-text)

Not done in this project. The app uses faster-whisper `small` for the final transcript and
`base.en` for live captions, unchanged.

Why it was left out:

- **Data.** Fine-tuning speech recognition needs recorded speech with exact transcripts: at
  least a few hours of Indian-English interview answers, corrected by hand. The project has
  a handful of recordings (`docs/SPEECH_EVAL.md` describes recording and correcting 10).
  Synthetic speech would teach the model a text-to-speech voice, not candidates.
- **Hardware.** Even `small` (244M parameters) needs most of a 6 GB GPU to fine-tune, and
  the training would have to be repeated for the caption model.
- **Need.** With the interview's hotwords (skills from the resume and job description),
  `small` already reached about 1-2% word error rate on clear answers; the remaining errors
  are mostly rare names ("pytest"). Measuring on real participants' answers first
  (`eval/speech_wer.py`) would show whether fine-tuning is worth it.

What it would take:

1. Record 3-5 hours of consenting participants answering interview questions, through the
   app (study mode), and correct the transcripts with the procedure in `docs/SPEECH_EVAL.md`.
2. Fine-tune `small` with LoRA (e.g. Hugging Face PEFT on `openai/whisper-small`), convert
   it to CTranslate2 for faster-whisper, and compare word error rate, filler recall and time
   to the final transcript with `eval/speech_wer.py` on held-out speakers.
3. Switch only if word error rate drops without slowing the final transcript.

## Kubernetes with autoscaling

The app runs today as one Docker Compose stack (`docker-compose.yml`: Postgres with pgvector,
Redis, Ollama, the API, the arq worker and the web app), which is enough for a laptop or one
server. Kubernetes would let each part scale on its own: the API and the web app are
stateless and could run as Deployments behind an Ingress, scaled by a HorizontalPodAutoscaler
on CPU or request rate; the arq worker, which scores answers and builds reports, could scale
on the length of its Redis queue with KEDA, since scoring is where load builds up after a
busy hour of interviews. Postgres would move to a managed service (or a StatefulSet with
backups), uploads from the local `STORAGE_DIR` to object storage, and local models to a GPU
node pool with Ollama or vLLM, scaled separately from the cheap CPU pods. Before that is worth
doing, the two pieces of in-process state have to go: the rate limiter (next section) and the
live session's in-memory audio buffer, which would need sticky WebSocket routing or a shared
store.

## Redis rate limiting, load tests with k6, Prometheus and Grafana

The rate limiter in `apps/api/app/security.py` is a sliding window kept in process memory:
correct for one API replica, but each replica would count separately. Moving it to Redis
(a sorted set per user and window, or a token bucket in a small Lua script so the check and
the update are atomic) would make the limit hold across replicas, and Redis is already in
the stack for the job queue. To know what the limits should be, a k6 script would replay
realistic interviews (sign in, upload a resume, answer eight questions with pauses, fetch
the report) at rising concurrency and record the reply-time median and p95 per step, the
same numbers the report page already shows from `model_calls`. Exposing those as Prometheus
metrics (request latency per route, model-call latency and tokens per role and provider,
queue length, failed scorings) with a Grafana dashboard would show where time goes under
load and set alerts, for example when the judge's p95 passes the time a candidate will wait.

## A coding round

Interviews today are spoken: technical questions are answered out loud and scored with the
technical rubric. A coding round would add a code editor to the call room (Monaco), a small
set of problems per skill and difficulty with hidden tests, and a sandbox that runs the
candidate's code safely, for example in a short-lived container with no network, a CPU and
memory limit and a time limit (or a hosted judge such as Judge0). Scoring would combine the
tests passed with a rubric the judge applies to the code and to the candidate's spoken
explanation (approach, complexity, edge cases), and the skill model would treat a solved
problem as strong evidence for that skill. The interviewer could ask follow-ups about the
code ("what happens with an empty list?") the way it does for spoken answers.

## Emotion from voice

The app measures how an answer was spoken (pace, pauses, fillers, pitch variation) but not
the speaker's emotional state. Speech emotion recognition models (for example wav2vec 2.0 or
HuBERT fine-tuned on acted emotion datasets) could estimate nervousness or confidence from
the audio, but they are trained mostly on actors and Western English, are unreliable for
Indian English and spontaneous speech, and their labels are easy to over-interpret. If added,
it should be optional and opt-in, shown to the candidate only as a coaching hint ("you
sounded rushed in the first minute") rather than a score, never passed to the judge, and
checked first against participants' own ratings of how they felt; the fairness check in
`eval/fairness.py` would need an audio counterpart to show it treats accents alike.

## Other ideas

- Re-run the judge comparison with more human raters per answer, to narrow the confidence
  intervals.
