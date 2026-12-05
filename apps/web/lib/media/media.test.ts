import { describe, expect, it } from "vitest";
import {
  audioConstraints, availableOr, DEFAULT_PREFS, loadPrefs, MIN_RECORDING_MS, pickAudioMimeType, PREFS_KEY,
  recordingProblem, savePrefs,
} from "./devices";
import { darkCameraProblem, describeMediaError, insecureContextProblem, mutedMicProblem } from "./errors";

const dom = (name: string, message = "") => Object.assign(new Error(message), { name });

describe("describeMediaError", () => {
  it("explains a blocked microphone, in Chrome and in Windows", () => {
    const p = describeMediaError(dom("NotAllowedError"), "microphone");
    expect(p.code).toBe("blocked");
    expect(p.title).toBe("Microphone access is blocked");
    expect(p.detail).toMatch(/Site settings/);
    expect(p.detail).toMatch(/Windows Settings › Privacy & security › Microphone/);
    expect(describeMediaError(dom("NotAllowedError"), "camera").detail).toMatch(/Privacy & security › Camera/);
  });

  it.each([
    ["NotFoundError", "not-found", /No microphone found/],
    ["NotReadableError", "in-use", /being used by another app/],
    ["OverconstrainedError", "unplugged", /not available/],
  ] as const)("maps %s", (name, code, title) => {
    const p = describeMediaError(dom(name), "microphone");
    expect(p.code).toBe(code);
    expect(p.title).toMatch(title);
  });

  it("names the other apps to close when the device is busy", () => {
    expect(describeMediaError(dom("NotReadableError"), "camera").detail).toMatch(/Teams, Zoom, the Camera app/);
  });

  it("falls back to the browser's own message", () => {
    const p = describeMediaError(dom("WeirdError", "driver crashed"), "camera");
    expect(p.code).toBe("unknown");
    expect(p.detail).toBe("driver crashed");
    expect(describeMediaError("not even an error", "microphone").code).toBe("unknown");
  });

  it("explains the problems that do not throw", () => {
    expect(insecureContextProblem().title).toBe("Open the app at http://localhost:3000");
    const muted = mutedMicProblem("Default - Microphone Array (Realtek(R) Audio)");
    expect(muted.title).toBe("Microphone Array (Realtek(R) Audio) is muted");
    expect(muted.detail).toMatch(/microphone-mute key/);
    expect(darkCameraProblem().detail).toMatch(/privacy shutter/);
  });
});

describe("recording guards", () => {
  it("refuses an empty recording", () => {
    expect(recordingProblem({ chunks: 0, bytes: 0, durationMs: 3000 })).toMatch(/Nothing was recorded/);
    expect(recordingProblem({ chunks: 2, bytes: 0, durationMs: 3000 })).toMatch(/Nothing was recorded/);
  });

  it("refuses anything under half a second", () => {
    expect(MIN_RECORDING_MS).toBe(500);
    expect(recordingProblem({ chunks: 1, bytes: 900, durationMs: 420 })).toMatch(/too short/);
    expect(recordingProblem({ chunks: 1, bytes: 900, durationMs: 500 })).toBeNull();
  });

  it("prefers Opus in WebM, then Ogg, then the browser default", () => {
    expect(pickAudioMimeType(() => true)).toBe("audio/webm;codecs=opus");
    expect(pickAudioMimeType((t) => t.startsWith("audio/ogg"))).toBe("audio/ogg;codecs=opus");
    expect(pickAudioMimeType(() => false)).toBeUndefined();
    expect(pickAudioMimeType(() => { throw new Error("no MediaRecorder"); })).toBeUndefined();
  });
});

describe("device choices", () => {
  it("are remembered, and a missing or broken entry falls back to defaults", () => {
    const store: Record<string, string> = {};
    const storage = { getItem: (k: string) => store[k] ?? null, setItem: (k: string, v: string) => { store[k] = v; } };
    expect(loadPrefs(storage)).toEqual(DEFAULT_PREFS);
    savePrefs(storage, { ...DEFAULT_PREFS, micId: "mic-2", bargeIn: false });
    expect(JSON.parse(store[PREFS_KEY]).micId).toBe("mic-2");
    expect(loadPrefs(storage)).toMatchObject({ micId: "mic-2", bargeIn: false, camOn: true });
    store[PREFS_KEY] = "{not json";
    expect(loadPrefs(storage)).toEqual(DEFAULT_PREFS);
    expect(loadPrefs(null)).toEqual(DEFAULT_PREFS);
  });

  it("drops a remembered device that is no longer plugged in", () => {
    expect(availableOr("usb-mic", [{ deviceId: "array" }])).toBe("");
    expect(availableOr("usb-mic", [{ deviceId: "usb-mic" }])).toBe("usb-mic");
  });

  it("asks for an exact device only when one was chosen", () => {
    expect(audioConstraints("")).not.toHaveProperty("deviceId");
    expect(audioConstraints("abc")).toMatchObject({ deviceId: { exact: "abc" }, echoCancellation: true });
  });
});
