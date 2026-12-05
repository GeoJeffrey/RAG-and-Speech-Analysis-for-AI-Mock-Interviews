# Design note

**Who it is for.** Final-year students and freshers in India rehearsing for placement
interviews. **What it must do.** Make a practice interview feel like the real video call, then
give feedback they can trust. The tone is calm, focused and credible: a quiet room, not a game
show. Nothing flashy, nothing that competes with the question being asked.

We borrow the *layout and interaction patterns* of a video call (Meet): a pre-join check, tiles,
captions, a bottom control bar, a side panel. We do not copy any product's branding, logo, icons
or colours.

## Tokens

All tokens are CSS variables in `app/globals.css`.

| Token | Value | Use |
|---|---|---|
| `--stage` | `#1E2A38` | Call room background (join screen and call) |
| `--stage-raised` | `#263445` | Tiles, sheets and the side panel on the stage |
| `--paper` | `#EEF1F4` | App background outside the call |
| `--ink` | `#18212B` | Text on paper |
| `--signal` | `#0F8B8D` | Primary actions, active-speaker ring, focus ring, meters, chart lines |
| `--coral` | `#E0533D` | Leave and recording only |
| `--amber` | `#E3A008` | Warnings only |

Derived, for contrast only (not new colours in the palette's sense):

| Token | Value | Why |
|---|---|---|
| `--signal-strong` | `#0B7173` | White text on `--signal` is 4.12:1 and `--signal` text on paper 3.63:1, both below AA (4.5:1) for 15 px text. Buttons with a label and text links use this shade (white on it: 5.79:1; on paper: 5.11:1). Rings, focus outlines, icons, meters and chart lines keep `--signal` (non-text UI needs 3:1; it has 3.6:1 on paper and 3.5:1 on stage). |
| `--coral-strong` | `#C4402B` | White on `--coral` is 3.84:1. The Leave button's label sits on this shade (5.10:1); the recording dot and ring use `--coral`. |
| `--ink-muted` | `#5B6673` | Secondary text on paper (5.16:1). |
| `--stage-muted` | `#A9B6C4` | Secondary text on the stage (7.05:1, on raised tiles 6.13:1). |
| `--line` / `--stage-line` | ink at 12 %, white at 10 % | Hairlines. |

No gradients, no glows, no shadows except a 1 px hairline where surfaces meet.

## Type

- **Manrope** (`@fontsource-variable/manrope`) for all UI.
- **Source Serif 4** (`@fontsource/source-serif-4`) *only* for what the interviewer says: the
  question text and the captions. Setting the spoken words in a serif makes them read as
  dialogue, distinct from the interface around them. The report repeats this: the interviewer's
  question is serif; the candidate's own answer is not.
- Both are self-hosted through fontsource: no requests to font CDNs.
- Scale: 13 / 15 / 18 / 24 / 32 px. Body 15 px, line-height 1.5; serif line-height 1.55.
  Headings use weight, not size jumps: 32 for a page title, 24 for a section, 18 for a group.
- Sentence case everywhere. No all-caps, no eyebrow labels, no letter-spaced kickers.

## Shape and icons

- Call room: tiles have a 16 px radius; controls are 48 px circles and pills.
- App pages: an 8 px radius, used sparingly (inputs, buttons, the occasional bordered block). Most
  content sits directly on paper, separated by space and hairlines, not by cards.
- Icons: `lucide-react`, 20 px, stroke 1.75. Icons accompany labels or carry a tooltip and an
  `aria-label`; never an icon alone without a name.

## Layouts

### Join screen (`/sessions/[id]/join`), on stage

Left: the camera preview tile (16:9, mirrored) with round mic and camera toggles and a level meter
inside its bottom edge. Right: "Ready to start?", the role, the round, the number of questions and
the time, who the interviewers are, and the Join button. Under the preview: microphone, camera and
speaker menus, a test sound, and the headphones advice. Any device problem is shown here, in plain
words, in place of letting someone into a broken room.

### Call room (`/sessions/[id]/live`), full screen on stage

- A top line: role on the left; elapsed time and "Question n of m" in the middle; the side-panel
  toggle on the right.
- Panel round: two interviewer tiles side by side. Single-interviewer rounds: one large tile.
  Each interviewer tile shows an initial in a circle, the name and the title. While that persona
  speaks, a ring in `--signal` animates around the initial: **the only continuous animation in
  the app**. While the next question is prepared the tile says "thinking…".
- The candidate's camera is a small self-view tile at the bottom right (picture-in-picture).
- Captions sit bottom-centre in the serif: the interviewer's words stream in as they are spoken;
  after each answer, the candidate's transcript appears in the sans, marked "You". Captions live
  in a fixed-height box, so streaming text never shifts the layout.
- Bottom bar: round buttons for mic, camera, captions and type-answer on the left; the answer
  pill in the centre ("Answer" → "● 0:42 · Stop and send", with a coral dot); Leave on the right in
  coral, with a confirmation. Every button has a tooltip naming its keyboard shortcut:
  M mic, V camera, C captions, T type, Space start or stop an answer.
- Typing an answer opens a sheet above the bar, not a new page.
- The side panel (toggle) lists the questions so far with the candidate's transcript, local-only
  notes, and the optional live cues (pace, eye contact), off by default so the call stays quiet.
- Mobile: the stage stacks: interviewer tile, captions, then the bar; the self-view shrinks to a
  corner; the side panel becomes a full-height sheet.

### App pages, on paper

A left-aligned single column: 720 px for reading pages (landing, new interview, report, settings),
1040 px for the dashboard. No grids of identical cards, no feature-card mosaics.

- **Landing**: one sentence that says what it does, a real screenshot of the call room, the start
  button, and three short plain facts. Nothing else.
- **New interview**: two steps. Documents first (resume, then job description), with the skill
  match shown as a plain list of what matches and what is missing; then the round.
- **Report**: reads like a document. Overall score and a one-paragraph summary; "Practise next";
  then one section per question: the interviewer's question (serif), the candidate's answer, the
  rubric table with quotes, the model answer, then speech and camera numbers. The radar chart is
  small and secondary.
- **Dashboard**: a table of interviews, a small line chart of overall scores, and skill bars.
- **Settings**: a plain grouped form.

## Rules

- Copy is plain, from the candidate's side: "Start a practice interview", not "Unlock your
  potential". No marketing hype, no emoji, no "→" in buttons.
- Colour means something: signal = act or "this is live"; coral = leaving or recording; amber =
  something needs attention. Nothing else is coloured.
- Focus is always visible: a 2 px `--signal` outline with a 2 px offset.
- `prefers-reduced-motion`: the speaking ring becomes a static ring; meters update without easing.
- Contrast meets WCAG AA (see the derived tokens above).
- No layout shift: captions, status lines and meters have reserved space.
- Responsive down to 360 px wide.

## Why

The call room carries the whole point of the product, so it borrows a layout people already know
from real interviews, and the rest of the app stays out of its way: paper pages that read like
documents, because a report is something you read, not a dashboard you scan. One accent colour,
one serif voice for the interviewer, and one moving element (the speaking ring) keep attention on
the conversation.
