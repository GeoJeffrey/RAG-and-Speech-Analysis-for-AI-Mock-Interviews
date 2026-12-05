"use client";
import { useCallback, useEffect, useRef, useState } from "react";

export interface RecordOptions {
  /** Called with each 250 ms chunk while recording (live mode streams them over the socket). */
  onChunk?: (chunk: Blob) => void;
  /** Record this stream (e.g. the mic already open for the level meter); it is not stopped afterwards. */
  stream?: MediaStream;
}

/** Record the microphone with MediaRecorder; returns a webm/ogg Blob on stop.
 * The last chunk is delivered to onChunk before stop() resolves. */
export function useRecorder() {
  const [recording, setRecording] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const recorder = useRef<MediaRecorder | null>(null);
  const chunks = useRef<Blob[]>([]);
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);
  const resolver = useRef<((b: Blob) => void) | null>(null);

  const start = useCallback(async (opts: RecordOptions = {}) => {
    setError(null);
    try {
      const stream = opts.stream ?? await navigator.mediaDevices.getUserMedia({ audio: true });
      const type = MediaRecorder.isTypeSupported("audio/webm") ? "audio/webm" : "audio/ogg";
      const rec = new MediaRecorder(stream, { mimeType: type });
      chunks.current = [];
      rec.ondataavailable = (e) => {
        if (!e.data.size) return;
        chunks.current.push(e.data);
        opts.onChunk?.(e.data);
      };
      rec.onstop = () => {
        if (!opts.stream) stream.getTracks().forEach((t) => t.stop());
        resolver.current?.(new Blob(chunks.current, { type }));
      };
      rec.start(250);
      recorder.current = rec;
      setSeconds(0);
      timer.current = setInterval(() => setSeconds((s) => s + 1), 1000);
      setRecording(true);
    } catch {
      setError("Microphone access was blocked. Allow it in the browser, or type your answer.");
    }
  }, []);

  const stop = useCallback(
    () =>
      new Promise<Blob>((resolve) => {
        resolver.current = resolve;
        if (timer.current) clearInterval(timer.current);
        setRecording(false);
        recorder.current?.stop();
      }),
    [],
  );

  useEffect(() => () => { if (timer.current) clearInterval(timer.current); }, []);
  return { recording, seconds, error, start, stop };
}

/** Speak text with the browser's built-in voices (no key, works offline in Chrome/Edge). */
export function useSpeech() {
  const [speaking, setSpeaking] = useState(false);
  const [enabled, setEnabled] = useState(true);

  const speak = useCallback(
    (text: string) => {
      if (!enabled || typeof window === "undefined" || !("speechSynthesis" in window)) return;
      window.speechSynthesis.cancel();
      const u = new SpeechSynthesisUtterance(text);
      const voices = window.speechSynthesis.getVoices();
      u.voice = voices.find((v) => /en-(IN|GB|US)/.test(v.lang) && /natural|google|aria|neural/i.test(v.name))
        ?? voices.find((v) => v.lang.startsWith("en")) ?? null;
      u.rate = 0.98;
      u.onstart = () => setSpeaking(true);
      u.onend = () => setSpeaking(false);
      window.speechSynthesis.speak(u);
    },
    [enabled],
  );

  const stop = useCallback(() => {
    if (typeof window !== "undefined" && "speechSynthesis" in window) window.speechSynthesis.cancel();
    setSpeaking(false);
  }, []);

  return { speak, stop, speaking, enabled, setEnabled };
}

/**
 * Keep the microphone open while `active` (voice mode) and report its level:
 * `level` (0..1, for the meter) as state, and every reading to `onLevel`
 * (for voice-activity detection). The same stream is reused for recording.
 */
export function useMic(active: boolean) {
  const [stream, setStream] = useState<MediaStream | null>(null);
  const [level, setLevel] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const onLevel = useRef<((rms: number, dtMs: number) => void) | null>(null);

  useEffect(() => {
    if (!active || typeof navigator === "undefined" || !navigator.mediaDevices) return;
    let stopped = false;
    let ctx: AudioContext | null = null;
    let timer: ReturnType<typeof setInterval> | null = null;
    let mic: MediaStream | null = null;
    (async () => {
      try {
        mic = await navigator.mediaDevices.getUserMedia({
          audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
        });
        if (stopped) { mic.getTracks().forEach((t) => t.stop()); return; }
        ctx = new AudioContext();
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 1024;
        ctx.createMediaStreamSource(mic).connect(analyser);
        const buf = new Float32Array(analyser.fftSize);
        let last = performance.now();
        timer = setInterval(() => {
          analyser.getFloatTimeDomainData(buf);
          let sum = 0;
          for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
          const rms = Math.sqrt(sum / buf.length);
          const now = performance.now();
          onLevel.current?.(rms, now - last);
          last = now;
          setLevel(Math.min(1, rms * 6));
        }, 50);
        setStream(mic);
        setError(null);
      } catch {
        if (!stopped) setError("Microphone access was blocked. Allow it in the browser, or type your answer.");
      }
    })();
    return () => {
      stopped = true;
      if (timer) clearInterval(timer);
      ctx?.close().catch(() => undefined);
      mic?.getTracks().forEach((t) => t.stop());
      setStream(null);
      setLevel(0);
    };
  }, [active]);

  return { stream, level, error, onLevel };
}
