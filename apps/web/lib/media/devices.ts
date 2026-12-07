/**
 * Pure helpers for the media layer: remembered device choices, constraints,
 * the recording format, and the checks that stop an empty recording from
 * being sent as an answer.
 */

export interface MediaPrefs {
  micId: string;        // "" = the system default
  camId: string;
  speakerId: string;
  camOn: boolean;
  bargeIn: boolean;     // start answering by talking over the interviewer
  captions: boolean;
}

export const PREFS_KEY = "ie_media_prefs";
export const DEFAULT_PREFS: MediaPrefs = { micId: "", camId: "", speakerId: "", camOn: true, bargeIn: true, captions: true };

export function loadPrefs(storage: Pick<Storage, "getItem"> | null): MediaPrefs {
  try {
    const raw = storage?.getItem(PREFS_KEY);
    return raw ? { ...DEFAULT_PREFS, ...JSON.parse(raw) } : { ...DEFAULT_PREFS };
  } catch {
    return { ...DEFAULT_PREFS };
  }
}

export function savePrefs(storage: Pick<Storage, "setItem"> | null, prefs: MediaPrefs) {
  try { storage?.setItem(PREFS_KEY, JSON.stringify(prefs)); } catch { /* private mode: not remembered */ }
}

/** A remembered device that is no longer plugged in falls back to the default. */
export function availableOr(id: string, devices: { deviceId: string }[]): string {
  return id && devices.some((d) => d.deviceId === id) ? id : "";
}

export function audioConstraints(micId: string): MediaTrackConstraints {
  return {
    ...(micId ? { deviceId: { exact: micId } } : {}),
    echoCancellation: true, noiseSuppression: true, autoGainControl: true,
  };
}

export function videoConstraints(camId: string): MediaTrackConstraints {
  return { ...(camId ? { deviceId: { exact: camId } } : {}), width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 30 } };
}

/** The first recording format the browser supports (Opus where possible);
 * undefined lets the browser choose its default. */
export const AUDIO_TYPES = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus"] as const;

export function pickAudioMimeType(isSupported: (type: string) => boolean): string | undefined {
  return AUDIO_TYPES.find((t) => { try { return isSupported(t); } catch { return false; } });
}

export const MIN_RECORDING_MS = 500;

export interface RecordingStats { chunks: number; bytes: number; durationMs: number }

/** Why a recording should not be sent, or null when it is fine. */
export function recordingProblem(stats: RecordingStats): string | null {
  if (stats.chunks === 0 || stats.bytes === 0) {
    return "Nothing was recorded. Check that your microphone is on and not muted, then try again.";
  }
  if (stats.durationMs < MIN_RECORDING_MS) {
    return "That was too short to be an answer. Press the answer button, speak, then press it again to send.";
  }
  return null;
}

/** RMS level below which the microphone is treated as silent (about -80 dBFS). */
export const SILENCE_RMS = 1e-4;
