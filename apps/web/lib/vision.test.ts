import { describe, expect, it } from "vitest";
import {
  AnswerVision, eyeContact, eyeContactTip, FACE, headAngles, irisesCentred, movement, Point, POSE, postureScore, postureTip,
} from "./vision";

const rad = (d: number) => (d * Math.PI) / 180;

/** Column-major 4x4 matrix for a head turned by yaw (about y) then pitch (about x). */
function headMatrix(yawDeg: number, pitchDeg: number): number[] {
  const [cy, sy, cp, sp] = [Math.cos(rad(yawDeg)), Math.sin(rad(yawDeg)), Math.cos(rad(pitchDeg)), Math.sin(rad(pitchDeg))];
  // R = Ry(yaw) * Rx(pitch)
  const R = [
    [cy, sy * sp, sy * cp],
    [0, cp, -sp],
    [-sy, cy * sp, cy * cp],
  ];
  const m = new Array(16).fill(0);
  for (let row = 0; row < 3; row++) for (let col = 0; col < 3; col++) m[col * 4 + row] = R[row][col];
  m[15] = 1;
  return m;
}

/** A 478-point face with both eyes 0.1 wide; irises at (h, v) inside each eye. */
function face(h = 0.5, v = 0.5): Point[] {
  const pts: Point[] = Array.from({ length: 478 }, () => ({ x: 0.5, y: 0.5 }));
  const eyeAt = (eye: (typeof FACE.eyes)[number], x0: number) => {
    pts[eye.corners[0]] = { x: x0, y: 0.4 };
    pts[eye.corners[1]] = { x: x0 + 0.1, y: 0.4 };
    pts[eye.lids[0]] = { x: x0 + 0.05, y: 0.38 };
    pts[eye.lids[1]] = { x: x0 + 0.05, y: 0.42 };
    pts[eye.iris] = { x: x0 + 0.1 * h, y: 0.38 + 0.04 * v };
  };
  eyeAt(FACE.eyes[0], 0.35);
  eyeAt(FACE.eyes[1], 0.55);
  return pts;
}

/** A 33-point pose: shoulders at y (left/right), nose, wrists. */
function pose({ tiltY = 0, noseX = 0.5, wristDx = 0, visibility = 1 } = {}): Point[] {
  const pts: Point[] = Array.from({ length: 33 }, () => ({ x: 0.5, y: 0.5, visibility: 0 }));
  pts[POSE.rightShoulder] = { x: 0.35, y: 0.7, visibility };
  pts[POSE.leftShoulder] = { x: 0.65, y: 0.7 + tiltY, visibility };
  pts[POSE.nose] = { x: noseX, y: 0.4, visibility };
  pts[POSE.leftWrist] = { x: 0.7 + wristDx, y: 0.95, visibility };
  pts[POSE.rightWrist] = { x: 0.3 + wristDx, y: 0.95, visibility };
  return pts;
}

describe("head pose", () => {
  it("recovers yaw and pitch from the transformation matrix", () => {
    const { yaw, pitch } = headAngles(headMatrix(20, -10));
    expect(Math.abs(yaw)).toBeCloseTo(20, 0);
    expect(Math.abs(pitch)).toBeCloseTo(10, 0);
    const straight = headAngles(headMatrix(0, 0));
    expect(Math.abs(straight.yaw)).toBeCloseTo(0, 6);
    expect(Math.abs(straight.pitch)).toBeCloseTo(0, 6);
  });
});

describe("eye contact", () => {
  it("needs the head within ±15° and both irises centred", () => {
    expect(eyeContact(face(), headMatrix(5, -5))).toBe(true);
    expect(eyeContact(face(), headMatrix(25, 0))).toBe(false);    // head turned away
    expect(eyeContact(face(), headMatrix(0, 20))).toBe(false);    // looking down at notes
    expect(eyeContact(face(0.9), headMatrix(0, 0))).toBe(false);  // eyes to the side
    expect(eyeContact(null, headMatrix(0, 0))).toBe(false);       // no face found
    expect(eyeContact(face(), null)).toBe(false);
  });

  it("checks both eyes", () => {
    const f = face();
    f[FACE.eyes[1].iris] = { x: 0.55 + 0.02, y: 0.4 };   // second iris near its outer corner
    expect(irisesCentred(face())).toBe(true);
    expect(irisesCentred(f)).toBe(false);
  });
});

describe("posture", () => {
  it("is high when shoulders are level and the head is centred", () => {
    expect(postureScore(pose())).toBe(100);
  });

  it("drops with a shoulder tilt or the head off to one side", () => {
    const tilted = postureScore(pose({ tiltY: 0.06 }))!;   // about 11 degrees
    const leaning = postureScore(pose({ noseX: 0.6 }))!;
    expect(tilted).toBeLessThan(70);
    expect(leaning).toBeLessThan(85);
    expect(postureScore(pose({ tiltY: 0.06, noseX: 0.65 }))!).toBeLessThan(Math.min(tilted, leaning));
  });

  it("is unknown when the shoulders are not visible", () => {
    expect(postureScore(pose({ visibility: 0.1 }))).toBeNull();
    expect(postureScore(null)).toBeNull();
  });
});

describe("fidgeting", () => {
  it("measures movement in shoulder widths", () => {
    expect(movement(pose(), pose())).toBe(0);
    expect(movement(pose(), pose({ wristDx: 0.03 }))!).toBeCloseTo((2 * 0.1) / 3, 5);   // 0.03 / width 0.3, 2 of 3 points
    expect(movement(null, pose())).toBeNull();
  });
});

describe("AnswerVision", () => {
  it("summarises one answer", () => {
    const v = new AnswerVision();
    for (let i = 0; i < 8; i++) v.addFrame(face(), headMatrix(0, 0), pose());
    v.addFrame(face(), headMatrix(40, 0), pose());   // glanced away twice
    v.addFrame(null, null, pose());
    const s = v.summary();
    expect(s.eye_contact_pct).toBe(80);
    expect(s.posture_score).toBe(100);
    expect(s.fidget_index).toBe(0);
  });

  it("scores a restless candidate as fidgety", () => {
    const v = new AnswerVision();
    for (let i = 0; i < 10; i++) v.addFrame(face(), headMatrix(0, 0), pose({ wristDx: i % 2 ? 0.05 : -0.05 }));
    expect(v.summary().fidget_index!).toBeGreaterThan(60);
  });

  it("reports nothing without frames, and resets between answers", () => {
    const v = new AnswerVision();
    expect(v.summary()).toEqual({ eye_contact_pct: null, posture_score: null, fidget_index: null });
    v.addFrame(face(), headMatrix(0, 0), pose());
    v.reset();
    expect(v.summary().eye_contact_pct).toBeNull();
  });
});

describe("report tips", () => {
  it("guides by score and asks for the camera when there is no data", () => {
    expect(eyeContactTip(null)).toMatch(/Turn the camera on/);
    expect(eyeContactTip(80)).toMatch(/^Good/);
    expect(eyeContactTip(10)).toMatch(/notes right next to the camera/);
    expect(postureTip(null, null)).toMatch(/Turn the camera on/);
    expect(postureTip(90, 10)).toBe("Upright and centred.");
    expect(postureTip(40, 80)).toBe("Straighten up and keep your head over your shoulders. Keep your hands still while you talk.");
  });
});
