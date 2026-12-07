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

  it("needs about 300 ms of sustained speech to trigger", () => {
    const vad = new VoiceActivity();
    for (let i = 0; i < 50; i++) vad.calibrate(0.01);
    expect(feed(vad, 0.01, 2000)).toBeNull();          // background noise
    const at = feed(vad, 0.2, 1000);
    expect(at).not.toBeNull();
    expect(at!).toBeGreaterThanOrEqual(300);
    expect(at!).toBeLessThan(500);                      // the 150 ms window delays it a little
  });

  it("ignores short clicks and coughs", () => {
    const vad = new VoiceActivity();
    for (let i = 0; i < 50; i++) vad.calibrate(0.01);
    for (let k = 0; k < 10; k++) {
      expect(feed(vad, 0.5, 60)).toBeNull();            // 60 ms spike
      expect(feed(vad, 0.01, 400)).toBeNull();          // then quiet
    }
  });

  it("does not trigger before it has heard the room", () => {
    const vad = new VoiceActivity();
    expect(vad.ready).toBe(false);
    expect(feed(vad, 0.3, 2000)).toBeNull();
    for (let i = 0; i < 20; i++) vad.calibrate(0.01, 50);
    expect(vad.ready).toBe(true);
    expect(feed(vad, 0.3, 1000)).not.toBeNull();
  });

  it("resets after triggering", () => {
    const vad = new VoiceActivity();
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
