# Speech-to-text evaluation

How to measure, for the report, how well the interview hears answers: word error rate (WER),
the wait from the end of an answer to its final transcript, and how well fillers ("um", "uh",
filler "like") are found. The script is `eval/speech_wer.py`; it runs everything on this
computer.

## 1. Record 10 answers

Use the app itself, so the audio is exactly what the server gets (webm/opus from Chrome, your
microphone, your room).

1. Start an interview with your resume and a job description, and answer by voice.
   Aim for a mix: four short answers (10 to 20 s), four of about 30 s, two long ones (60 s or
   more). Talk normally. Do not remove your "um"s; the filler check needs them.
2. Each spoken answer is saved under `STORAGE_DIR/<your user id>/audio/<session id>/` as a
   `.webm` file, oldest first. Recordings are deleted after `AUDIO_RETENTION_DAYS` (30 by
   default), so copy them out soon.
3. Copy the 10 files into a new folder, for example `eval/speech/answers/` (git-ignored, as it
   holds your voice), and name them `01.webm` to `10.webm` in the order you answered.

Any other recorder works too (`.wav`, `.mp3`, `.m4a`, `.ogg`, `.flac`), but browser recordings
are what the app sees.

## 2. Write the correct transcript of each answer

For each `NN.webm`, write `NN.txt` next to it with exactly what you said:

- Listen to the recording, ideally at 0.75x, and type every word, including fillers, false
  starts and repeated words ("I, I built").
- Write fillers the same way each time: `um`, `uh`, `hmm`. Filler "like" and "you know" are
  written as said.
- Write numbers as digits, as Whisper does: `5,000 users`, `40%`, `2023`. The scorer reads
  "5,000" as 5000 and "40%" as "40 percent", but it does not turn "five thousand" into digits.
- Spell technical terms the way they are normally written: `FastAPI`, `PostgreSQL`, `pytest`.
- Punctuation and capital letters do not matter; the scorer ignores them.

A quick way to start: run the script once, copy each `hypothesis` from the saved JSON into the
`.txt`, then correct it while listening. Check it carefully; a lazy correction makes Whisper
look better than it is.

### Hand-counted fillers (optional)

By default the reference filler counts are taken from your `.txt` with the same detector the
app uses. If you counted them by hand instead, write `NN.fillers.json`:

```json
{"um": 3, "uh": 1, "like": 2}
```

The keys are the detector's: `um`, `uh`, `hmm`, `like`, `you know`, `i mean`, `so`, `okay`, `well`, `right?`.

## 3. Run it

Word error rate and time to the final transcript, one pass per model, as if each answer had
just ended (models are loaded before timing starts):

```bash
python -m eval.speech_wer eval/speech/answers --models tiny.en base.en small \
    --resume my_resume.md --jd my_jd.md --label ten-answers
```

`--resume` and `--jd` add the interview's hotwords, as the server does; leave them out to
measure without them.

The live wait, with and without transcribing at pauses. Each answer is replayed in real time
as 250 ms chunks, like the browser sends it, through the server's own streaming transcriber:

```bash
python -m eval.speech_wer eval/speech/answers --live --captions --repeat 3 --models small \
    --resume my_resume.md --jd my_jd.md --label ten-answers-live
```

`--captions` runs the caption model at the same time, as in a real call (it competes for the
CPU). `--repeat 3` replays each answer three times and reports the median. `--min-segment`
changes the shortest piece cut at a pause (default 6 s, as on the server).

Results print as a table and are saved in `eval/runs/speech-<time>-<label>.json`, with every
answer's hypothesis and timings.

## 4. What the numbers mean

| Column | Meaning |
|---|---|
| WER | (substitutions + insertions + deletions) / words in your transcript, after lower-casing and removing punctuation. Mean over answers. |
| final (median / max) | Seconds from the end of the answer to the final transcript. One-pass mode: decoding plus transcribing the whole answer. Live mode: what is left after `answer_end` (the tail, plus any backlog). |
| filler P | Of the fillers found in Whisper's text, the share that you also counted (per kind, up to your count). |
| filler R | Of the fillers you counted, the share Whisper's text kept. Whisper tends to drop "um" and "uh"; the filler prompt pushes back on that. |
| (one pass) | Live mode only: the same answer replayed with no transcription during the answer, for comparison. |

Report the machine and its state with the numbers: CPU, RAM free, plugged in or on battery,
and other heavy programs. On a laptop the same answer can take twice as long when it is hot,
on battery, or short of memory; `--repeat` and the median help.

## 5. Measured so far

Development laptop: 16 logical cores, 16 GB RAM with about 2 GB free, on mains power, Whisper on
the CPU with int8 (the chat model sits in Ollama on the 6 GB GPU), VS Code and a browser open.
One synthetic 32 s answer (Windows text-to-speech, with an "um" and an "uh"), so the WER is a
smoke test only; the report should use your 10 recorded answers.

One pass, answer complete, with the interview's hotwords:

| model | WER | time to final | filler P / R |
|---|---|---|---|
| tiny.en | 0.095 | 2.7 s to 24 s* | 1.00 / 1.00 |
| base.en | 0.059 | 7.4 s to 24 s* | 1.00 / 1.00 |
| small | 0.012 | 8.2 s to 22 s* | 1.00 / 1.00 |

\* The same file took up to three times longer when the laptop was busy; see the live runs
below for medians.

Hotwords matter: without them `small` scored WER 0.118 on the same answer ("Fast API",
"Reedy's" for Redis, "P-test"); with them only "pytest" was still wrong ("ptest").

Live replay of the same answer in real time, `small` for the final transcript, `base.en`
captions running at the same time, 3 runs each, time from the end of the answer to the
final transcript:

| | runs | median |
|---|---|---|
| one pass after the answer | 10.6, 8.8, 7.8 s / 17.5, 6.8, 7.1 s | 8.8 s / 7.1 s |
| segmented, pieces of 3 s or more (5 pieces) | 4.0, 3.2, 18.1 s | 4.0 s |
| segmented, pieces of 6 s or more (4 pieces, the default) | 2.9, 2.8, 2.6 s | 2.8 s |

With 3 s pieces the background queue sometimes fell behind (the 18 s run): every piece
costs about 2 s however short it is, because Whisper pads its input to 30 s. Six-second pieces
keep up. The tail left at the end was 4.4 s of audio in every segmented run, and the joined
transcript matched the one-pass text (WER 0.012 vs 0.024).
