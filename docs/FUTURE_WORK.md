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

## Beyond the optional features

The coding round, voice tone, Kubernetes, rate limiting, metrics and the load test are built
(README, "Feature flags"). What they still lack:

- **Scaling.** Run the load test against Postgres and several API replicas on Kubernetes,
  with a realistic model delay; scale workers on queue length (KEDA) rather than CPU; shared
  storage for a multi-node cluster; alerts on the judge's p95 latency and the scoring backlog.
- **Coding round.** Feed a solved problem into the skill model as evidence for that skill,
  and review the candidate's spoken explanation of the code as well as the code.
- **Voice tone.** Collect participants' own ratings of how they felt and run
  `eval/emotion_check.py` on them; add an audio counterpart to `eval/fairness.py` to check the
  estimate treats accents alike.

## After the first participant interviews

Found in the v1 self-test (9 Dec) and deliberately left until after the interviews, because they do not
change the questions or scores a participant sees:

- **Pitch variation is null.** `pitch_variation_st` came back null for recorded answers. Add a real
  audio fixture (a spoken clip with a known pitch range) and a test that the value is a number, then
  find why the estimate returns nothing for short or quiet clips.
- **Abandoned practice sessions.** A one-question practice session that was left open should be marked
  `abandoned` and hidden from the dashboard and the progress page (it currently counts as a session).
- **Whisper hotwords.** Ship a built-in hotword list for common technical terms (HashiCorp Vault,
  SHA-256, concat, SQL joins, Kubernetes, Argon2, bcrypt, pandas, Terraform, Prometheus, and so on) on
  top of the per-session list built from the job description, then measure the word error rate on the
  technical-term clips in `eval/`.

## Other ideas

- Re-run the judge comparison with more human raters per answer, to narrow the confidence
  intervals.
