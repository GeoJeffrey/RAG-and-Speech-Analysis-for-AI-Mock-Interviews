"use client";
/**
 * The one place that opens the microphone and camera.
 *
 * getUserMedia is called once per device choice (audio and video are separate
 * tracks), and the tracks are shared with everything that needs them: the
 * recorder, the level meter and voice-activity detector, the preview and
 * MediaPipe. Nothing else in the app may call getUserMedia.
 *
 * It also watches for the failures that do not throw: a microphone that
 * Windows has muted (the track reports `muted` and carries silence), a
 * microphone that stays silent, and a camera that only shows black (privacy
 * shutter). The AudioContext is created and resumed only from a click.
 */
import {
  createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState,
} from "react";
import {
  audioConstraints, availableOr, defaultMicName, headsetSuggestion, loadPrefs, MediaPrefs, savePrefs, SILENCE_RMS,
  videoConstraints,
} from "./devices";
import {
  darkCameraProblem, describeMediaError, insecureContextProblem, MediaProblem, mutedMicProblem, silentMicProblem,
  unsupportedProblem,
} from "./errors";

type LevelListener = (rms: number, dtMs: number) => void;
export type MediaStatus = "idle" | "starting" | "ready";

export interface MediaApi {
  secure: boolean;
  status: MediaStatus;
  prefs: MediaPrefs;
  updatePrefs: (patch: Partial<MediaPrefs>) => void;
  devices: { mics: MediaDeviceInfo[]; cams: MediaDeviceInfo[]; speakers: MediaDeviceInfo[] };
  /** The real name of the microphone "System default" opens (e.g. the laptop's built-in one). */
  defaultMic: string;
  /** A headset or external microphone to offer while "System default" is not it. */
  headset: MediaDeviceInfo | null;
  speakerSelectable: boolean;
  audioTrack: MediaStreamTrack | null;
  videoTrack: MediaStreamTrack | null;
  /** The camera alone, for previews and MediaPipe (null when the camera is off). */
  videoStream: MediaStream | null;
  micProblem: MediaProblem | null;
  camProblem: MediaProblem | null;
  micOn: boolean;
  setMicOn: (on: boolean) => void;
  setCamOn: (on: boolean) => Promise<void>;
  /** Open the microphone (and camera if enabled). Safe to call more than once. */
  start: () => Promise<void>;
  /** Create and resume the AudioContext; call from a click handler. */
  enableAudio: () => Promise<AudioContext | null>;
  audioContext: AudioContext | null;
  level: number;                                    // 0..1 for meters, ~10 updates a second
  /** Every level reading (~20 a second), e.g. for voice-activity detection. Returns an unsubscribe. */
  addLevelListener: (fn: LevelListener) => () => void;
  sampleRate: number | null;
  playTestSound: () => Promise<void>;
  release: () => void;
}

const MediaContext = createContext<MediaApi | null>(null);

export function useMedia(): MediaApi {
  const ctx = useContext(MediaContext);
  if (!ctx) throw new Error("useMedia must be used inside <MediaProvider>");
  return ctx;
}

const LEVEL_MS = 50;
const SILENT_AFTER_MS = 4000;
const DARK_LUMA = 10;

export function MediaProvider({ children }: { children: ReactNode }) {
  const [prefs, setPrefs] = useState<MediaPrefs>(() => loadPrefs(typeof window !== "undefined" ? localStorage : null));
  const [status, setStatus] = useState<MediaStatus>("idle");
  const [devices, setDevices] = useState<MediaApi["devices"]>({ mics: [], cams: [], speakers: [] });
  const [rawDevices, setRawDevices] = useState<MediaDeviceInfo[]>([]);
  const [audioTrack, setAudioTrack] = useState<MediaStreamTrack | null>(null);
  const [videoTrack, setVideoTrack] = useState<MediaStreamTrack | null>(null);
  const [micError, setMicError] = useState<MediaProblem | null>(null);
  const [camError, setCamError] = useState<MediaProblem | null>(null);
  const [muted, setMuted] = useState(false);
  const [silent, setSilent] = useState(false);
  const [dark, setDark] = useState(false);
  const [micOn, setMicOnState] = useState(true);
  const [audioContext, setAudioContext] = useState<AudioContext | null>(null);
  const [level, setLevel] = useState(0);
  const listeners = useRef(new Set<LevelListener>());
  const addLevelListener = useCallback((fn: LevelListener) => {
    listeners.current.add(fn);
    return () => { listeners.current.delete(fn); };
  }, []);
  const audioRef = useRef<MediaStreamTrack | null>(null);
  const videoRef = useRef<MediaStreamTrack | null>(null);
  const prefsRef = useRef(prefs);
  prefsRef.current = prefs;

  const secure = typeof window === "undefined" ? true : window.isSecureContext;
  const supported = typeof navigator !== "undefined" && !!navigator.mediaDevices?.getUserMedia;
  const speakerSelectable = typeof HTMLMediaElement !== "undefined" && "setSinkId" in HTMLMediaElement.prototype;

  const updatePrefs = useCallback((patch: Partial<MediaPrefs>) => {
    setPrefs((p) => {
      const next = { ...p, ...patch };
      savePrefs(typeof window !== "undefined" ? localStorage : null, next);
      return next;
    });
  }, []);

  const refreshDevices = useCallback(async () => {
    if (!navigator.mediaDevices?.enumerateDevices) return [] as MediaDeviceInfo[];
    const all = await navigator.mediaDevices.enumerateDevices();
    setRawDevices(all);
    setDevices({
      mics: all.filter((d) => d.kind === "audioinput" && d.deviceId !== "communications"),
      cams: all.filter((d) => d.kind === "videoinput"),
      speakers: all.filter((d) => d.kind === "audiooutput" && d.deviceId !== "communications"),
    });
    return all;
  }, []);

  // ── opening devices (the only getUserMedia calls in the app) ────────────────
  const watchAudio = useCallback((track: MediaStreamTrack) => {
    setMuted(track.muted);
    track.onmute = () => setMuted(true);
    track.onunmute = () => setMuted(false);
    track.onended = () => { if (audioRef.current === track) void openAudio(""); };   // unplugged: fall back to default
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const openAudio = useCallback(async (micId: string) => {
    audioRef.current?.stop();
    audioRef.current = null;
    setAudioTrack(null);
    setSilent(false);
    try {
      let stream: MediaStream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({ audio: audioConstraints(micId) });
      } catch (err) {
        if (!micId || (err as Error).name !== "OverconstrainedError") throw err;
        stream = await navigator.mediaDevices.getUserMedia({ audio: audioConstraints("") });   // chosen mic gone
        updatePrefs({ micId: "" });
      }
      const track = stream.getAudioTracks()[0];
      track.enabled = true;
      setMicOnState(true);
      audioRef.current = track;
      watchAudio(track);
      setAudioTrack(track);
      setMicError(null);
    } catch (err) {
      setMicError(describeMediaError(err, "microphone"));
    }
  }, [updatePrefs, watchAudio]);

  const openVideo = useCallback(async (camId: string) => {
    videoRef.current?.stop();
    videoRef.current = null;
    setVideoTrack(null);
    setDark(false);
    try {
      let stream: MediaStream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({ video: videoConstraints(camId) });
      } catch (err) {
        if (!camId || (err as Error).name !== "OverconstrainedError") throw err;
        stream = await navigator.mediaDevices.getUserMedia({ video: videoConstraints("") });
        updatePrefs({ camId: "" });
      }
      const track = stream.getVideoTracks()[0];
      track.onended = () => { if (videoRef.current === track) { setVideoTrack(null); videoRef.current = null; } };
      videoRef.current = track;
      setVideoTrack(track);
      setCamError(null);
    } catch (err) {
      setCamError(describeMediaError(err, "camera"));
    }
  }, [updatePrefs]);

  const start = useCallback(async () => {
    if (!secure) { setMicError(insecureContextProblem()); setStatus("ready"); return; }
    if (!supported) { setMicError(unsupportedProblem()); setStatus("ready"); return; }
    if (audioRef.current) return;
    setStatus("starting");
    const known = await refreshDevices();
    const p = prefsRef.current;
    await openAudio(availableOr(p.micId, known.filter((d) => d.kind === "audioinput")));
    if (p.camOn) await openVideo(availableOr(p.camId, known.filter((d) => d.kind === "videoinput")));
    await refreshDevices();   // labels are only visible after permission is granted
    setStatus("ready");
  }, [secure, supported, refreshDevices, openAudio, openVideo]);

  // Re-open when a device choice changes (after the first start).
  const lastMic = useRef(prefs.micId);
  const lastCam = useRef(prefs.camId);
  useEffect(() => {
    if (status !== "ready") return;
    if (lastMic.current !== prefs.micId) { lastMic.current = prefs.micId; void openAudio(prefs.micId); }
    if (lastCam.current !== prefs.camId) { lastCam.current = prefs.camId; if (prefs.camOn) void openVideo(prefs.camId); }
  }, [prefs.micId, prefs.camId, prefs.camOn, status, openAudio, openVideo]);

  const setCamOn = useCallback(async (on: boolean) => {
    updatePrefs({ camOn: on });
    if (on && !videoRef.current && status !== "idle") await openVideo(prefsRef.current.camId);
    if (!on) {
      videoRef.current?.stop();
      videoRef.current = null;
      setVideoTrack(null);
      setCamError(null);
      setDark(false);
    }
  }, [openVideo, status, updatePrefs]);

  const setMicOn = useCallback((on: boolean) => {
    if (audioRef.current) audioRef.current.enabled = on;   // muting keeps the device open, like a call
    setMicOnState(on);
  }, []);

  // Devices plugged in or out.
  useEffect(() => {
    if (!navigator.mediaDevices?.addEventListener) return;
    const onChange = async () => {
      const all = await refreshDevices();
      const micId = audioRef.current?.getSettings().deviceId;
      if (audioRef.current && micId && !all.some((d) => d.kind === "audioinput" && d.deviceId === micId)) {
        void openAudio("");
      }
    };
    navigator.mediaDevices.addEventListener("devicechange", onChange);
    return () => navigator.mediaDevices.removeEventListener("devicechange", onChange);
  }, [refreshDevices, openAudio]);

  // ── level meter, silence detection (needs a running AudioContext) ──────────
  const enableAudio = useCallback(async () => {
    if (typeof window === "undefined" || !("AudioContext" in window)) return null;
    let ctx = audioContext;
    if (!ctx || ctx.state === "closed") {
      ctx = new AudioContext();
      setAudioContext(ctx);
    }
    if (ctx.state !== "running") await ctx.resume().catch(() => undefined);
    return ctx;
  }, [audioContext]);

  useEffect(() => {
    if (!audioContext || !audioTrack) return;
    const source = audioContext.createMediaStreamSource(new MediaStream([audioTrack]));
    const analyser = audioContext.createAnalyser();
    analyser.fftSize = 1024;
    source.connect(analyser);
    const buf = new Float32Array(analyser.fftSize);
    let last = performance.now();
    let quietFor = 0;
    let shown = 0;
    const timer = setInterval(() => {
      analyser.getFloatTimeDomainData(buf);
      let sum = 0;
      for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
      const rms = Math.sqrt(sum / buf.length);
      const now = performance.now();
      const dt = now - last;
      last = now;
      listeners.current.forEach((fn) => fn(rms, dt));
      if (audioTrack.enabled && !audioTrack.muted) {
        quietFor = rms < SILENCE_RMS ? quietFor + dt : 0;
        setSilent(quietFor >= SILENT_AFTER_MS);
      }
      if (now - shown > 100) { shown = now; setLevel(Math.min(1, rms * 6)); }
    }, LEVEL_MS);
    return () => { clearInterval(timer); source.disconnect(); setLevel(0); };
  }, [audioContext, audioTrack]);

  // ── black-camera detection (privacy shutter) ───────────────────────────────
  const videoStream = useMemo(() => (videoTrack ? new MediaStream([videoTrack]) : null), [videoTrack]);
  useEffect(() => {
    if (!videoStream) return;
    const v = document.createElement("video");
    v.muted = true;
    v.playsInline = true;
    v.srcObject = videoStream;
    void v.play().catch(() => undefined);
    const canvas = document.createElement("canvas");
    canvas.width = 32;
    canvas.height = 24;
    const g = canvas.getContext("2d", { willReadFrequently: true });
    let darkCount = 0;
    const timer = setInterval(() => {
      if (!g || v.readyState < 2 || document.hidden) return;
      g.drawImage(v, 0, 0, canvas.width, canvas.height);
      const px = g.getImageData(0, 0, canvas.width, canvas.height).data;
      let luma = 0;
      for (let i = 0; i < px.length; i += 4) luma += 0.2126 * px[i] + 0.7152 * px[i + 1] + 0.0722 * px[i + 2];
      luma /= px.length / 4;
      darkCount = luma < DARK_LUMA ? darkCount + 1 : 0;
      setDark(darkCount >= 3);
    }, 1000);
    return () => { clearInterval(timer); v.srcObject = null; };
  }, [videoStream]);

  // ── speaker test ───────────────────────────────────────────────────────────
  const playTestSound = useCallback(async () => {
    const audio = new Audio(chimeDataUrl());
    const sink = prefsRef.current.speakerId;
    if (sink && "setSinkId" in audio) {
      await (audio as HTMLAudioElement & { setSinkId: (id: string) => Promise<void> }).setSinkId(sink).catch(() => undefined);
    }
    await audio.play().catch(() => undefined);
  }, []);

  const release = useCallback(() => {
    audioRef.current?.stop();
    videoRef.current?.stop();
    audioRef.current = null;
    videoRef.current = null;
    setAudioTrack(null);
    setVideoTrack(null);
    setAudioContext((ctx) => { void ctx?.close().catch(() => undefined); return null; });
    setStatus("idle");
  }, []);

  useEffect(() => () => {   // leaving the interview pages: free the devices
    audioRef.current?.stop();
    videoRef.current?.stop();
  }, []);

  const micProblem = micError ?? (muted ? mutedMicProblem(audioTrack?.label || undefined) : silent ? silentMicProblem() : null);
  const camProblem = camError ?? (dark ? darkCameraProblem() : null);
  const sampleRate = audioContext?.sampleRate ?? audioTrack?.getSettings().sampleRate ?? null;

  const headset = useMemo(() => headsetSuggestion(rawDevices, prefs.micId) as MediaDeviceInfo | null,
                          [rawDevices, prefs.micId]);
  const defaultMic = useMemo(() => defaultMicName(rawDevices), [rawDevices]);

  const api: MediaApi = {
    secure, status, prefs, updatePrefs, devices, defaultMic, headset, speakerSelectable, audioTrack, videoTrack, videoStream,
    micProblem, camProblem, micOn, setMicOn, setCamOn, start, enableAudio, audioContext, level, addLevelListener,
    sampleRate, playTestSound, release,
  };
  return <MediaContext.Provider value={api}>{children}</MediaContext.Provider>;
}

/** A short two-note chime as a WAV data URL (no audio file to ship). */
function chimeDataUrl(): string {
  const rate = 22050, seconds = 0.6, n = Math.floor(rate * seconds);
  const data = new Int16Array(n);
  for (let i = 0; i < n; i++) {
    const t = i / rate;
    const f = t < 0.3 ? 660 : 880;
    const env = Math.min(1, t * 40) * Math.max(0, 1 - ((t % 0.3) / 0.3)) * 0.4;
    data[i] = Math.round(Math.sin(2 * Math.PI * f * t) * env * 32767);
  }
  const header = new DataView(new ArrayBuffer(44));
  const str = (o: number, s: string) => [...s].forEach((c, i) => header.setUint8(o + i, c.charCodeAt(0)));
  str(0, "RIFF"); header.setUint32(4, 36 + n * 2, true); str(8, "WAVE"); str(12, "fmt ");
  header.setUint32(16, 16, true); header.setUint16(20, 1, true); header.setUint16(22, 1, true);
  header.setUint32(24, rate, true); header.setUint32(28, rate * 2, true); header.setUint16(32, 2, true);
  header.setUint16(34, 16, true); str(36, "data"); header.setUint32(40, n * 2, true);
  const bytes = new Uint8Array(44 + n * 2);
  bytes.set(new Uint8Array(header.buffer), 0);
  bytes.set(new Uint8Array(data.buffer), 44);
  let bin = "";
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
  return `data:audio/wav;base64,${btoa(bin)}`;
}
