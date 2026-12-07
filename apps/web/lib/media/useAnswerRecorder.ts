"use client";
/**
 * Records one answer from the shared microphone track (never opens its own).
 * Chunks of 250 ms go to `onChunk` while recording (live mode streams them to
 * the server). stop() reports what was recorded and whether it is usable:
 * a recording with no chunks or under half a second is not sent.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { setDebug } from "./debug";
import { pickAudioMimeType, recordingProblem, RecordingStats } from "./devices";

export interface FinishedRecording {
  blob: Blob;
  stats: RecordingStats;
  problem: string | null;   // non-null: do not send this as an answer
}

export function useAnswerRecorder(audioTrack: MediaStreamTrack | null) {
  const [recording, setRecording] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const rec = useRef<MediaRecorder | null>(null);
  const chunks = useRef<Blob[]>([]);
  const bytes = useRef(0);
  const startedAt = useRef(0);
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);
  const done = useRef<((r: FinishedRecording) => void) | null>(null);

  const start = useCallback((onChunk?: (chunk: Blob) => void) => {
    setError(null);
    if (!audioTrack || audioTrack.readyState !== "live") {
      setError("The microphone is not ready. Check it on the join screen, or type your answer.");
      return false;
    }
    const mimeType = typeof MediaRecorder !== "undefined" ? pickAudioMimeType((t) => MediaRecorder.isTypeSupported(t)) : undefined;
    let r: MediaRecorder;
    try {
      r = new MediaRecorder(new MediaStream([audioTrack]), mimeType ? { mimeType } : undefined);
    } catch {
      setError("This browser cannot record audio. Type your answer instead.");
      return false;
    }
    chunks.current = [];
    bytes.current = 0;
    r.ondataavailable = (e) => {
      if (!e.data.size) return;
      chunks.current.push(e.data);
      bytes.current += e.data.size;
      setDebug({ chunks: chunks.current.length, recordedBytes: bytes.current });
      onChunk?.(e.data);
    };
    r.onstop = () => {
      const durationMs = performance.now() - startedAt.current;
      const stats = { chunks: chunks.current.length, bytes: bytes.current, durationMs };
      setDebug({ lastRecordingMs: Math.round(durationMs) });
      done.current?.({ blob: new Blob(chunks.current, { type: r.mimeType || mimeType || "audio/webm" }), stats,
                       problem: recordingProblem(stats) });
      done.current = null;
    };
    startedAt.current = performance.now();
    r.start(250);
    rec.current = r;
    setDebug({ chunks: 0, recordedBytes: 0, mimeType: r.mimeType || mimeType || "default" });
    setSeconds(0);
    timer.current = setInterval(() => setSeconds((s) => s + 1), 1000);
    setRecording(true);
    return true;
  }, [audioTrack]);

  /** Stop; resolves after the last chunk has been delivered. */
  const stop = useCallback(() => new Promise<FinishedRecording>((resolve) => {
    if (timer.current) clearInterval(timer.current);
    setRecording(false);
    const r = rec.current;
    rec.current = null;
    if (!r || r.state === "inactive") {
      resolve({ blob: new Blob(), stats: { chunks: 0, bytes: 0, durationMs: 0 }, problem: recordingProblem({ chunks: 0, bytes: 0, durationMs: 0 }) });
      return;
    }
    done.current = resolve;
    r.stop();
  }), []);

  useEffect(() => () => {
    if (timer.current) clearInterval(timer.current);
    if (rec.current && rec.current.state !== "inactive") rec.current.stop();
  }, []);

  return { recording, seconds, error, start, stop };
}
