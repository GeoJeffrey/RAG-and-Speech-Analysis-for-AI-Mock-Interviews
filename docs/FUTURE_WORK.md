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

## Other ideas

- A larger shared question bank (the README asks for 300+ questions) would make the bank
  baseline in the question-relevance experiment stronger.
- Re-run the judge comparison with more human raters per answer, to narrow the confidence
  intervals.
