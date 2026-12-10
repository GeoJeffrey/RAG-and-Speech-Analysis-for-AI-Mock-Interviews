import { describe, expect, it } from "vitest";
import { rms, VoiceActivity } from "./vad";

function feed(vad: VoiceActivity, level: number, ms: number, step = 20): number | null {
  for (let t = step; t <= ms; t += step) if (vad.step(level, step)) return t;
  return null;
}

describe("VoiceActivity", () => {
  it("learns the noise floor and sets the threshold above it", () => {
    const vad = new VoiceActivity();
    for (let i = 0; i < 100; i++) vad.calibrate(0.015);
    expect(vad.threshold).toBeCloseTo(0.045, 3);
    const quiet = new VoiceActivity();
    expect(quiet.threshold).toBe(0.02);                 // never below the minimum
  });

  it("needs about 600 ms of sustained speech to trigger", () => {
    const vad = new VoiceActivity({ graceMs: 0 });
    for (let i = 0; i < 50; i++) vad.calibrate(0.01);
    expect(feed(vad, 0.01, 2000)).toBeNull();          // background noise
    const at = feed(vad, 0.2, 2000);
    expect(at).not.toBeNull();
    expect(at!).toBeGreaterThanOrEqual(600);
    expect(at!).toBeLessThan(800);                      // the 150 ms window delays it a little
  });

  it("does not trigger on 300-400 ms of noise (a laugh, a chair, someone nearby)", () => {
    const vad = new VoiceActivity({ graceMs: 0 });
    for (let i = 0; i < 50; i++) vad.calibrate(0.01);
    for (let k = 0; k < 5; k++) {
      expect(feed(vad, 0.4, 400)).toBeNull();
      expect(feed(vad, 0.01, 300)).toBeNull();
    }
  });

  it("ignores the first 1.5 s after the interviewer starts speaking", () => {
    const vad = new VoiceActivity();
    for (let i = 0; i < 50; i++) vad.calibrate(0.01);
    expect(feed(vad, 0.3, 1400)).toBeNull();           // still in the grace period
    vad.reset();                                        // the interviewer stopped and starts again
    expect(feed(vad, 0.05, 1500)).toBeNull();          // grace: only the interviewer's echo is heard
    expect(feed(vad, 0.3, 1500)).not.toBeNull();       // then the candidate, clearly louder
  });

  it("does not take the interviewer's own voice from the speakers for the candidate", () => {
    const vad = new VoiceActivity();
    for (let i = 0; i < 50; i++) vad.calibrate(0.01);
    expect(feed(vad, 0.12, 1500)).toBeNull();          // grace: echo of the interviewer at 0.12
    expect(feed(vad, 0.15, 5000)).toBeNull();          // the same voice a little louder: still not the candidate
    expect(feed(vad, 0.4, 1500)).not.toBeNull();       // the candidate talking over it
  });

  it("ignores short clicks and coughs", () => {
    const vad = new VoiceActivity({ graceMs: 0 });
    for (let i = 0; i < 50; i++) vad.calibrate(0.01);
    for (let k = 0; k < 10; k++) {
      expect(feed(vad, 0.5, 60)).toBeNull();            // 60 ms spike
      expect(feed(vad, 0.01, 400)).toBeNull();          // then quiet
    }
  });

  it("does not trigger before it has heard the room", () => {
    const vad = new VoiceActivity({ graceMs: 0 });
    expect(vad.ready).toBe(false);
    expect(feed(vad, 0.3, 2000)).toBeNull();
    for (let i = 0; i < 20; i++) vad.calibrate(0.01, 50);
    expect(vad.ready).toBe(true);
    expect(feed(vad, 0.3, 1000)).not.toBeNull();
  });

  it("resets after triggering", () => {
    const vad = new VoiceActivity({ graceMs: 0 });
    for (let i = 0; i < 20; i++) vad.calibrate(0.01);
    expect(feed(vad, 0.3, 1000)).not.toBeNull();
    expect(feed(vad, 0.3, 100)).toBeNull();
  });
});

describe("rms", () => {
  it("measures signal level", () => {
    expect(rms([0, 0, 0])).toBe(0);
    expect(rms([0.5, -0.5, 0.5, -0.5])).toBeCloseTo(0.5);
    expect(rms([])).toBe(0);
  });
});
