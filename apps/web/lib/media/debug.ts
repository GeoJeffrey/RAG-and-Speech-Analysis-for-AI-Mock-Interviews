/**
 * Numbers for the ?debug=1 overlay, written by the media layer, recorder,
 * live socket and MediaPipe loop. A tiny store so writers need no React.
 */
import { useSyncExternalStore } from "react";

export interface DebugInfo {
  recordedBytes: number;
  chunks: number;
  mimeType: string;
  socket: string;          // WebSocket readyState as text
  mediapipeFps: number;
  lastRecordingMs: number;
  speechLog: string[];     // the interviewer's utterances: queued / started / ended / cancelled (reason)
}

let info: DebugInfo = { recordedBytes: 0, chunks: 0, mimeType: "", socket: "-", mediapipeFps: 0, lastRecordingMs: 0, speechLog: [] };
const listeners = new Set<() => void>();

export function setDebug(patch: Partial<DebugInfo>) {
  info = { ...info, ...patch };
  listeners.forEach((l) => l());
}

export function useDebugInfo(): DebugInfo {
  return useSyncExternalStore(
    (l) => { listeners.add(l); return () => listeners.delete(l); },
    () => info,
    () => info,
  );
}

export function debugEnabled(): boolean {
  return typeof window !== "undefined" && new URLSearchParams(window.location.search).get("debug") === "1";
}

/** One line of the ?debug=1 speech log (kept to the last 40; also in the console). Does nothing without ?debug=1. */
export function logSpeech(event: string, text: string, detail?: string) {
  if (!debugEnabled()) return;
  const line = `${new Date().toISOString().slice(11, 23)} ${event}${detail ? ` (${detail})` : ""}: ${text}`;
  console.info("[speech]", line);
  setDebug({ speechLog: [...info.speechLog.slice(-39), line] });
}
