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

## Kubernetes with autoscaling (built)

Built for a local kind cluster: see `docs/KUBERNETES.md` (manifests in `k8s/`, autoscalers
for the API and workers on CPU, deployed for real in CI). Still open: scaling workers on queue
length (KEDA), shared storage for a multi-node cluster, and a managed database.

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

## A coding round (built)

Built behind `CODING_ROUND=1`: see `docs/CODING_ROUND.md`. Still open: feed a solved problem
into the skill model as evidence for that skill, and review the candidate's spoken
explanation of the code as well as the code.

## Emotion from voice (built, experimental)

Built behind `VOICE_EMOTION=1` as an experimental signal on the report, never a score: see
`docs/VOICE_EMOTION.md`. Still open: collect participants' own ratings of how they felt and
run `eval/emotion_check.py` on them, and add an audio counterpart to `eval/fairness.py` to
check the estimate treats accents alike.

## Other ideas

- Re-run the judge comparison with more human raters per answer, to narrow the confidence
  intervals.
