"use client";
/**
 * Opt-in camera with MediaPipe face and pose landmarks, run in the browser at
 * up to ~10 frames per second (GPU delegate, CPU fallback). On slow machines
 * the frame rate drops so analysis never takes more than about half of the
 * page's main thread. The runtime and models
 * are self-hosted under /mediapipe (npm run fetch-models). Video never leaves
 * the browser: takeSignals() returns only the per-answer numbers.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { AnswerSignals, AnswerVision, Point } from "./vision";

export type CameraStatus = "off" | "starting" | "on" | "error";
const BASE = "/mediapipe";
const FRAME_MS = 100;

type Landmarker = {
  detectForVideo: (video: HTMLVideoElement, timestampMs: number) => any;   // eslint-disable-line @typescript-eslint/no-explicit-any
  close: () => void;
};

async function createLandmarkers(): Promise<{ face: Landmarker; pose: Landmarker; delegate: string }> {
  const vision = await import("@mediapipe/tasks-vision");
  const fileset = await vision.FilesetResolver.forVisionTasks(`${BASE}/wasm`);
  const make = (delegate: "GPU" | "CPU") => Promise.all([
    vision.FaceLandmarker.createFromOptions(fileset, {
      baseOptions: { modelAssetPath: `${BASE}/face_landmarker.task`, delegate },
      runningMode: "VIDEO", numFaces: 1, outputFacialTransformationMatrixes: true,
    }),
    vision.PoseLandmarker.createFromOptions(fileset, {
      baseOptions: { modelAssetPath: `${BASE}/pose_landmarker_lite.task`, delegate },
      runningMode: "VIDEO", numPoses: 1,
    }),
  ]);
  try {
    const [face, pose] = await make("GPU");
    return { face, pose, delegate: "GPU" };
  } catch {
    const [face, pose] = await make("CPU");   // no WebGL2 / GPU: slower but works
    return { face, pose, delegate: "CPU" };
  }
}

export function useCamera(enabled: boolean) {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [status, setStatus] = useState<CameraStatus>("off");
  const [error, setError] = useState<string | null>(null);
  const stats = useRef(new AnswerVision());

  useEffect(() => {
    if (!enabled) { setStatus("off"); return; }
    let stopped = false;
    let stream: MediaStream | null = null;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let marks: { face: Landmarker; pose: Landmarker } | null = null;
    setStatus("starting");
    setError(null);
    (async () => {
      try {
        stream = await navigator.mediaDevices.getUserMedia({ video: { width: 640, height: 480 }, audio: false });
      } catch {
        if (!stopped) { setStatus("error"); setError("Camera access was blocked. You can continue without it."); }
        return;
      }
      if (stopped) { stream.getTracks().forEach((t) => t.stop()); return; }
      const video = videoRef.current;
      if (video) {
        video.srcObject = stream;
        await video.play().catch(() => undefined);
      }
      try {
        marks = await createLandmarkers();
      } catch {
        if (!stopped) {
          setStatus("error");
          setError("Camera analysis is unavailable (models not found; run npm run fetch-models). The preview still works.");
        }
        return;
      }
      if (stopped) { marks.face.close(); marks.pose.close(); return; }
      setStatus("on");
      let last = 0;
      const frame = () => {
        if (stopped) return;
        const started = performance.now();
        analyse();
        // Next frame after at least FRAME_MS, and at least twice the time this one took.
        timer = setTimeout(frame, Math.max(FRAME_MS, 2 * (performance.now() - started)));
      };
      const analyse = () => {
        const v = videoRef.current;
        if (!v || !marks || v.readyState < 2) return;
        const t = Math.max(performance.now(), last + 1);   // timestamps must increase
        last = t;
        try {
          const f = marks.face.detectForVideo(v, t);
          const p = marks.pose.detectForVideo(v, t);
          stats.current.addFrame(
            (f.faceLandmarks?.[0] as Point[] | undefined) ?? null,
            f.facialTransformationMatrixes?.[0]?.data ?? null,
            (p.landmarks?.[0] as Point[] | undefined) ?? null,
          );
        } catch { /* a dropped frame is fine */ }
      };
      frame();
    })();
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
      marks?.face.close();
      marks?.pose.close();
      stream?.getTracks().forEach((t) => t.stop());
      if (videoRef.current) videoRef.current.srcObject = null;
    };
  }, [enabled]);

  /** Start measuring a new answer. */
  const resetSignals = useCallback(() => stats.current.reset(), []);

  /** The numbers for the answer just given (null when the camera is off). */
  const takeSignals = useCallback((): AnswerSignals => {
    const s = stats.current.summary();
    stats.current.reset();
    return s;
  }, []);

  return { videoRef, status, error, resetSignals, takeSignals };
}
