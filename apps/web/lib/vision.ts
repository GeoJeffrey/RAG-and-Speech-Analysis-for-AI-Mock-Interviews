/**
 * Eye contact, posture and fidgeting from MediaPipe landmarks, computed in the
 * browser. Only the three numbers per answer leave the device, never video.
 *
 * Pure functions on landmark arrays so they can be unit-tested with synthetic
 * landmarks (lib/vision.test.ts). Coordinates are MediaPipe's normalised image
 * coordinates (x right, y down, 0..1).
 */

export interface Point { x: number; y: number; z?: number; visibility?: number }

export interface AnswerSignals {
  eye_contact_pct: number | null;   // % of frames looking at the camera
  posture_score: number | null;     // 0-100: shoulders level, head over shoulders
  fidget_index: number | null;      // 0-100: how much nose and wrists move between frames
}

// FaceLandmarker (478 points, irises included). One eye: corners 33/133, lids 159/145,
// iris centre 468. The other: corners 362/263, lids 386/374, iris centre 473.
export const FACE = {
  eyes: [
    { iris: 468, corners: [33, 133], lids: [159, 145] },
    { iris: 473, corners: [362, 263], lids: [386, 374] },
  ],
} as const;
// PoseLandmarker (33 points).
export const POSE = { nose: 0, leftShoulder: 11, rightShoulder: 12, leftWrist: 15, rightWrist: 16 } as const;

export const MAX_HEAD_ANGLE = 15;       // degrees of yaw or pitch still counted as facing the camera
const MIN_VISIBILITY = 0.5;

const deg = (rad: number) => (rad * 180) / Math.PI;
const clamp01 = (v: number) => Math.min(1, Math.max(0, v));
const round1 = (v: number) => Math.round(v * 10) / 10;
const visible = (p: Point | undefined): p is Point => !!p && (p.visibility ?? 1) >= MIN_VISIBILITY;

/** Head yaw and pitch (degrees) from FaceLandmarker's 4x4 facial
 * transformation matrix (column-major, as MediaPipe returns it). */
export function headAngles(m: ArrayLike<number>): { yaw: number; pitch: number } {
  const r = (row: number, col: number) => m[col * 4 + row];
  const yaw = Math.asin(Math.max(-1, Math.min(1, -r(2, 0))));
  const pitch = Math.atan2(r(2, 1), r(2, 2));
  return { yaw: deg(yaw), pitch: deg(pitch) };
}

/** Where the iris sits inside the eye: 0..1 across (corner to corner) and down (lid to lid). */
export function irisPosition(face: Point[], eye: (typeof FACE.eyes)[number]): { h: number; v: number } | null {
  const iris = face[eye.iris];
  const [a, b] = eye.corners.map((i) => face[i]);
  const [top, bottom] = eye.lids.map((i) => face[i]);
  if (!iris || !a || !b || !top || !bottom) return null;
  const left = Math.min(a.x, b.x), width = Math.abs(a.x - b.x);
  const height = bottom.y - top.y;
  if (width <= 1e-6 || Math.abs(height) <= 1e-6) return null;
  return { h: (iris.x - left) / width, v: (iris.y - top.y) / height };
}

/** Both irises near the centre of their eyes (looking ahead, not to the side). */
export function irisesCentred(face: Point[]): boolean {
  return FACE.eyes.every((eye) => {
    const pos = irisPosition(face, eye);
    return !!pos && pos.h >= 0.3 && pos.h <= 0.7 && pos.v >= 0.15 && pos.v <= 0.85;
  });
}

/** One frame counts as eye contact when the head faces the camera (yaw and
 * pitch within ±15°) and both irises are centred. */
export function eyeContact(face: Point[] | null | undefined, matrix: ArrayLike<number> | null | undefined,
                           maxAngle = MAX_HEAD_ANGLE): boolean {
  if (!face || face.length < 478 || !matrix) return false;
  const { yaw, pitch } = headAngles(matrix);
  return Math.abs(yaw) <= maxAngle && Math.abs(pitch) <= maxAngle && irisesCentred(face);
}

/** 0-100 from how level the shoulders are and how centred the head is over
 * them; null when the shoulders are not visible. */
export function postureScore(pose: Point[] | null | undefined): number | null {
  if (!pose) return null;
  const l = pose[POSE.leftShoulder], r = pose[POSE.rightShoulder], nose = pose[POSE.nose];
  if (!visible(l) || !visible(r)) return null;
  const width = Math.hypot(l.x - r.x, l.y - r.y);
  if (width < 1e-6) return null;
  const tilt = Math.abs(deg(Math.atan2(l.y - r.y, Math.abs(l.x - r.x))));   // 0 = level
  const level = clamp01(1 - tilt / 15);
  const offset = visible(nose) ? Math.abs(nose.x - (l.x + r.x) / 2) / width : 0.5;
  const aligned = clamp01(1 - offset / 0.35);
  return Math.round(100 * (0.5 * level + 0.5 * aligned));
}

/** Movement of nose and wrists between two frames, in shoulder widths. */
export function movement(prev: Point[] | null | undefined, cur: Point[] | null | undefined): number | null {
  if (!prev || !cur) return null;
  const l = cur[POSE.leftShoulder], r = cur[POSE.rightShoulder];
  if (!visible(l) || !visible(r)) return null;
  const width = Math.hypot(l.x - r.x, l.y - r.y);
  if (width < 1e-6) return null;
  const moves = [POSE.nose, POSE.leftWrist, POSE.rightWrist]
    .filter((i) => visible(prev[i]) && visible(cur[i]))
    .map((i) => Math.hypot(cur[i].x - prev[i].x, cur[i].y - prev[i].y) / width);
  return moves.length ? moves.reduce((a, b) => a + b, 0) / moves.length : null;
}

/** Movement per frame that maps to a fidget index of 100 (about one shoulder
 * width per second at 10 frames per second). */
export const FIDGET_FULL_SCALE = 0.1;

/** Collects frames during one answer and summarises them. */
export class AnswerVision {
  private frames = 0;
  private eyeFrames = 0;
  private postures: number[] = [];
  private moves: number[] = [];
  private prevPose: Point[] | null = null;

  addFrame(face: Point[] | null, matrix: ArrayLike<number> | null, pose: Point[] | null) {
    this.frames += 1;
    if (eyeContact(face, matrix)) this.eyeFrames += 1;
    const p = postureScore(pose);
    if (p !== null) this.postures.push(p);
    const m = movement(this.prevPose, pose);
    if (m !== null) this.moves.push(m);
    this.prevPose = pose;
  }

  summary(): AnswerSignals {
    const mean = (xs: number[]) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null);
    const motion = mean(this.moves);
    const posture = mean(this.postures);
    return {
      eye_contact_pct: this.frames ? round1((100 * this.eyeFrames) / this.frames) : null,
      posture_score: posture === null ? null : round1(posture),
      fidget_index: motion === null ? null : round1(100 * clamp01(motion / FIDGET_FULL_SCALE)),
    };
  }

  reset() {
    this.frames = 0;
    this.eyeFrames = 0;
    this.postures = [];
    this.moves = [];
    this.prevPose = null;
  }
}

// ── one-line feedback for the report ───────────────────────────────────────
/** One line of advice for the camera measures (null: the camera was off). */
export function eyeContactTip(pct: number | null): string {
  if (pct == null) return "Turn the camera on in the interview room to get eye-contact feedback.";
  if (pct >= 60) return "Good: you mostly looked at the camera, which reads as eye contact.";
  if (pct >= 35) return "Look into the camera, not at your own picture, when you make your main point.";
  return "You mostly looked away; put your notes right next to the camera.";
}

export function postureTip(posture: number | null, fidget: number | null): string {
  if (posture == null) return "Turn the camera on (head and shoulders in view) to get posture feedback.";
  const still = fidget != null && fidget > 50 ? " Keep your hands still while you talk." : "";
  if (posture >= 75) return "Upright and centred." + still;
  if (posture >= 50) return "Sit back and keep your shoulders level." + still;
  return "Straighten up and keep your head over your shoulders." + still;
}
