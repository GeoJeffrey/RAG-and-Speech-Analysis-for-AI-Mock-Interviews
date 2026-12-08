# Voice confidence and emotion estimate (experimental)

When `VOICE_EMOTION=1`, each spoken answer gets a rough estimate of how the voice sounded:
the strongest of eight emotions and a **calm / nervous / confident** indicator. The report
shows it under **Voice tone**, labelled *experimental signal, not a score*. It is **never**
part of the overall score, the judge, the skill model, the PDF or the research tables, and a
test checks that no scoring or report code reads it.

## Switch it on

```bash
# .env (API)
VOICE_EMOTION=1
# EMOTION_MODEL_DIR=./models/emotion   # where the model is kept (relative to where the API runs)
# EMOTION_THREADS=2                    # CPU threads for the model
```

Restart the API (and the worker, if you run one). Answers recorded after that get an
estimate; earlier ones do not.

## The model

[`onnx-community/Speech-Emotion-Classification-ONNX`](https://huggingface.co/onnx-community/Speech-Emotion-Classification-ONNX),
an ONNX export of `prithivMLmods/Speech-Emotion-Classification`: wav2vec2-base fine-tuned on
acted English emotional speech, with 8 classes (angry, calm, disgust, fearful, happy, neutral,
sad, surprised). It runs on the **CPU** with onnxruntime (already a dependency): no GPU, no
PyTorch, nothing competes with Ollama for the 6 GB card.

- **File:** `onnx/model.onnx` (fp32, about 380 MB). On this laptop's CPU, the fp32 file took
  about 0.3 s per second of audio on 2 threads; the int8 file (95 MB) took about 1 s, so fp32
  is the default (`EMOTION_MODEL_FILE=onnx/model_int8.onnx` to change it).
- **Amount of audio:** at most 30 s of each answer is analysed (three 10 s windows: start,
  middle, end; probabilities averaged), so one answer costs roughly 10 s of background CPU.
- **Indicator:** a fixed grouping of the eight classes, not a trained output:
  calm = calm + neutral; nervous = fearful + sad + surprised; confident = happy + angry;
  disgust counts for none.

## Download (and the firewall)

The model downloads on the first spoken answer, over plain HTTPS with Python's `urllib`, not
the Hugging Face client, so the "xet" protocol that hung on the development network is never
used. The download was tested from this laptop: the fp32 file and `config.json` arrived without
problems.

If the download is blocked, fetch the two files by hand and put them in `EMOTION_MODEL_DIR`:

```bash
mkdir -p apps/api/models/emotion
curl -L -o apps/api/models/emotion/config.json \
  https://huggingface.co/onnx-community/Speech-Emotion-Classification-ONNX/resolve/main/config.json
curl -L -o apps/api/models/emotion/model.onnx \
  https://huggingface.co/onnx-community/Speech-Emotion-Classification-ONNX/resolve/main/onnx/model.onnx
```

A mirror works too: set `HF_ENDPOINT`. If neither works, the job logs the error and the
report simply shows no Voice tone section; the interview is not affected.

## How it runs

After an answer is stored, the API queues `estimate_emotion` beside the usual scoring job
(the arq worker with Redis, otherwise a background task in the API process). The job decodes
the recording, runs the model in a worker thread and writes one row to `turn_emotions`
(migration 0013, a new table). The interview never waits for it. Typed answers have no audio
and get no estimate; answers under one second are skipped.

`GET /sessions/{id}/emotion` returns the estimates (404 while `VOICE_EMOTION=0`).

## Checking it against people: `eval/emotion_check.py`

```bash
python -m eval.emotion_check --ratings eval/ratings/emotion.csv --out eval/results/emotion_check.md
```

The CSV has one row per recording: `audio` (path), `rater_indicator` (calm, nervous or
confident, as a person heard it) and optionally `rater_emotion` (one of the eight). The
script runs the model on each recording and prints accuracy, Cohen's kappa, the confusion
matrix and the accuracy of always guessing the raters' most common label. No ratings file
is included, so the estimate is **not validated**.

## Limitations (read before showing it to anyone)

The model was trained on a small number of actors reading sentences with exaggerated,
deliberate emotion, mostly in North American English. Interview answers are spontaneous,
mostly neutral, and here often in Indian English; accent, a cheap laptop microphone, room
echo and background noise all change the sound in ways the model may read as emotion. Its
reported accuracy (about 84% on its own test set of acted clips) says nothing about this
setting. When tested on a synthetic wobbling tone, it said "fearful" with 97% confidence,
which shows how confidently it can be wrong. The calm / nervous / confident grouping is our
own mapping, not something the model learned. Nobody has yet checked it against how
candidates felt or how raters heard them. Treat it as a curiosity that might prompt
reflection ("I did feel rushed in answer 3"), never as a judgement about a person, and do
not use it for any decision.
