# Design note

**Subject.** A rehearsal space for job interviews, for students and early-career engineers.
**Its job.** Make practice feel serious but not scary, and make the feedback readable at a
glance. The report is the hero of the product: the page people come back to, and the one they
screenshot.

## Concept: the run-through and the notes

Actors do not perform a play cold. They do a run-through in a rehearsal room, and afterwards
the director gives notes: scene by scene, on the script itself, in pencil, with a highlighter
for what worked. Nobody is graded in that room; the notes are specific and there is always a
next rehearsal. That is the tone this product needs: serious (it is a real run-through, with a
real interviewer and a clock), not scary (it is a rehearsal, and the notes tell you what to do
next).

The concept gives the app three things from the rehearsal room's own world, and nothing else:

1. **The marked-up script.** Each answer in the report is set like a script page, with the
   editor's marks on it: the quote the judge used as evidence is highlighted, filler words are
   struck through in red, hedges are underlined with a dotted line, and the judge's reasons sit
   in the margin beside the answer. This is the screenshot moment.
2. **Spike tape.** In a rehearsal room, coloured tape on the floor marks where things happen.
   The report opens with a strip of tape marks, one per answer, laid along the run-through in
   order: its height is the score, and under it run eye contact and posture for the same
   answers. It shows the whole interview at a glance before you read any of it.
3. **The next rehearsal.** Notes always end with what to work on before the next run-through.
   "Practise next" sits directly under the tape strip, with the button that starts it.

The words in the interface stay plain; the concept is in the visual language, not in theatre
jargon. Nobody is asked to "take the stage".

The **call room keeps the layout of a video call** (Meet): interviewer tiles with a speaking
ring, the self-view in the corner, captions bottom centre, the round control bar at the bottom,
the side panel on the right. Only its colours and type change to match this system.

## Colour

Six named colours. Each one has a job; nothing is coloured for decoration.

| Name | Hex | Job |
|---|---|---|
| Graphite | `#232A33` | Text, the pencil of the notes. A blue-grey, not a tinted black. |
| Rehearsal white | `#F3F5F8` | App background. Cool, like a lit studio wall; deliberately not a warm paper. |
| Spike blue | `#2A4BD7` | The one action colour: buttons, links, focus, the tape marks, "this is live". |
| Highlighter | `#FFE066` | Evidence: the words in your answer that earned a score. Background only, never text. |
| Mark red | `#C0283F` | Struck filler words, leave, recording, errors. |
| Stage | `#1D2733` | The call room and the join screen. |

Derived shades, for contrast only:

| Token | Value | Why |
|---|---|---|
| `--muted` | `#56606C` | Secondary text: 5.85:1 on rehearsal white, 6.39:1 on white. |
| `--stage-text` / `--stage-muted` | `#EDF1F5` / `#A7B3C0` | Text on the stage: 13.31:1 and 7.09:1 (6.04:1 on raised tiles). |
| `--blue-on-stage` | `#8FA6FF` | Spike blue is 2.22:1 on the stage, too low even for a ring (3:1). The speaking ring, focus ring and links on the stage use this lighter blue (6.52:1). |
| `--red-on-stage` | `#FF8A98` | The recording dot and leave outline on the stage (mark red is 2.6:1 there). |
| `--yellow-on-stage` | `#F2C94C` | Warnings on the stage (9.52:1). |

Checked pairs (WCAG 2.1): graphite on rehearsal white 13.26:1; white on spike blue 6.80:1;
spike blue on rehearsal white 6.23:1; graphite on highlighter 11.10:1; mark red on white 5.81:1;
white on mark red 5.81:1. Every text pair is AA; every non-text mark is at least 3:1.

## Type

- **Atkinson Hyperlegible Next** (variable, self-hosted through fontsource) for the whole
  interface, the captions included. It was drawn for the Braille Institute to keep letters apart
  at a glance (I, l and 1; 0 and O), which is the second half of this product's job.
- **Courier Prime** for the script only: the interviewer's questions and the candidate's
  answers in the report, the side panel's question list, and the landing page's specimen. A
  script set in a typewriter face reads as a script; marks drawn on it read as notes. It is
  never used for labels, numbers or UI.
- Scale (a 1.25 ratio, rounded): 13, 16, 20, 25, 31, 39 px. Body 16 px, line-height 1.5;
  script 16 px, line-height 1.6, measure under 70 characters.
- Atkinson draws its zero with a slash, and it has no plain alternate. That is kept on
  purpose: in scores and timings, 0 and O never get mixed up.
- Weight 700 for titles, 600 for groups. Sentence case everywhere. No all-caps, no
  tracked-out labels, no eyebrows.

## Layout

Left-aligned throughout. One reading column (680 px) for documents; the report and the
dashboard widen to 1080 px because they carry a margin. Shapes vary with hierarchy: buttons and
inputs 6 px; the tape marks have square ends (they are tape); the call room's tiles 16 px;
nothing else is a box.

### Landing

```
  Interview practice                                    Sign in
  ------------------------------------------------------------------
  Practise a job interview as a real video call,
  then read notes on what you said.                    | Interviewer: How did you find
                                                       | the slow query?
  [Create an account]  [Sign in]                       | You: So I ran EXPLAIN, ~um~ and
                                                       | [it was doing a sequential scan]
  Runs on your laptop. ...                             |      specific: names the cause
  Questions come from your resume and the job. ...     |
  The notes quote what you said. ...                   | (a real marked-up answer, in HTML)

  [ screenshot of the call room, full width ]
```

### Setup (new interview)

```
  New interview
  1 Your documents     2 The round                  (a real sequence, so it is numbered)

  Your resume                          The job description
  [Upload PDF or Word file] [Paste]    [Upload PDF or Word file] [Paste]
  Using "resume.pdf": 9 skills found   Using "jd.pdf": 6 skills found

  How your resume matches the job
  |blue tape| Python  SQL  REST APIs       |yellow tape| System design  Docker
  "Expect questions on the yellow ones: the interviewer knows least about them."

  [Continue]   Or practise a coding problem
```

### Report (the hero)

```
  Interview report                                           [Download PDF report]
  Backend engineer, technical round, 8 Dec, 6 answers

  You scored 65 of 100. <summary paragraph>

  The run-through
   score  ▮   ▮▮  ▮▮▮  ▮      ▮▮   ▮▮        tape marks, one per answer, height = score
         1    2    3    4      5    6        each mark links to its answer
   eye    ───╲___/───╲__                     eye contact per answer
   posture ──────────╲__                     posture per answer

  Practise next                              Rubric averages (1 to 5)
  1. System design: estimate first ...       Specific      ████████░░ 4.0
  2. Backend: idempotency keys ...           Structured    ██████░░░░ 3.2
  [Start a practice interview]               ...

  How you came across: pace, filler words, eye contact, posture (with a one-line tip each)

  Answer 3 of 6, SQL                                                     71 of 100
  ┃ Interviewer  How did you find the problem ...      Margin notes
  ┃ You  ~Um~, I ran EXPLAIN ANALYZE and [it was        Specific 4/5: names the
  ┃ doing a sequential scan on orders] ...              cause and the fix
  A stronger answer would ...
```

### Dashboard

```
  Your progress                                            [Start a practice interview]
  <recommendation sentence>

  Practice plan                                   Overall score
  System design   review 1 of 4   due today  [Practise this]     ╱╲__╱  (line, 0-100)
  Backend         review 1 of 4   in 3 days  [Practise this]
                                                  Skills, weakest first
  Interviews                                      System design ▮▮▮░░░  42% ± 12
  8 Dec  Backend engineer  Technical  65  Report  SQL           ▮▮▮▮▮░  71% ± 9
```

## Motion

One deliberate moment: when a finished report first appears, the tape marks are laid down left
to right (each grows from the baseline, 70 ms apart). Everything else moves only in answer to
the candidate: a sheet opening, a step changing, a button confirming. The speaking ring in the
call room pulses while the interviewer talks. With `prefers-reduced-motion`, the marks appear in
place and the ring is static.

## Rules

- Copy is plain and written for the candidate. Buttons say what happens ("Start interview",
  "Download PDF report"). Errors say what went wrong and what to do. Empty states name the next
  action.
- Colour means something: blue acts or is live; highlighter is evidence; red is a struck word,
  leaving, recording or an error. Nothing else is coloured.
- Focus is always visible: a 2 px outline in spike blue (light blue on the stage), 2 px offset.
- No layout shift: captions, status lines and meters keep their space.
- Responsive down to 375 px. The report's margin notes move under each answer on narrow
  screens; the tape strip scrolls sideways if an interview has more answers than fit.
- No dark mode for the app pages. The call room is already dark, and a second theme for every
  page is not worth doing half-way.

## Review against the generic defaults

The first draft of this plan had these, each a default rather than a choice. What changed:

1. **Big overall score as the report's hero** (a 56 px number with "out of 100" beside it, as
   the old report had). Replaced by a sentence that states the score, with the tape strip as
   the visual. The number is still there, in the sentence.
2. **Screenplay sluglines in capitals** ("ANSWER 3: SQL") and capitalised speaker names. All-caps
   labels are a tell and harder to read. Now sentence case, speaker names in Courier's bold.
3. **Courier for timestamps, scores and small labels as well as the script.** Monospace for
   small data labels is a tell; Courier is now the script only, and numbers use the interface
   face with tabular figures.
4. **Each answer in a white rounded card with a soft shadow.** The answers now sit on the page;
   only the script itself has an edge (a 3 px spike-blue rule on its left, like tape on a
   script binder), and there are no shadows anywhere.
5. **A warm "script paper" background** (an off-white near `#F4F1EA`). Replaced by the cool
   rehearsal white; the warmth comes from the highlighter, which means something.
6. **Meta lines joined with middle dots** ("Backend engineer · Technical · 8 Dec"). Now
   written as a phrase with commas. (One exception stays: the small model-usage line at the
   bottom of the report keeps its existing wording, because the end-to-end tests check it.)
7. **A staggered fade-up on each answer section.** Cut. The only entrance motion is the tape
   strip.
8. **A "→" after "Start a practice interview" and "Report".** Removed; the words say where the
   link goes.

## Why

The interview itself borrows a layout people already know, so it stays out of the way. The
report is where the product earns trust: marks on your own words are more believable than a
dashboard of scores, and a strip of tape marks shows the shape of the whole interview in one
look. Everything else is quiet so those two things carry the page.
