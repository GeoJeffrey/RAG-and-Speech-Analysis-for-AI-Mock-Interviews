"use client";
/**
 * MediaPipe face and pose landmarks on the shared camera stream (it never
 * opens the camera itself), at up to ~10 frames per second, GPU delegate with
 * CPU fallback, paused while the tab is hidden. The runtime and models are
 * self-hosted under /mediapipe (npm run fetch-models, also run on install);
 * when they are missing the status is "unavailable" instead of failing silently.
 * Video never leaves the browser: takeSignals() returns only numbers.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { AnswerSignals, AnswerVision, Point } from "../vision";
import { setDebug } from "./debug";

export type AnalysisStatus = "off" | "starting" | "on" | "unavailable";
const BASE = "/mediapipe";
const FRAME_MS = 100;
const MODELS = [`${BASE}/face_landmarker.task`, `${BASE}/pose_landmarker_lite.task`, `${BASE}/wasm/vision_wasm_internal.wasm`];

type Landmarker = {
  detectForVideo: (video: HTMLVideoElement, timestampMs: number) => any;   // eslint-disable-line @typescript-eslint/no-explicit-any
  close: () => void;
};

async function modelsPresent(): Promise<boolean> {
  const checks = await Promise.all(MODELS.map((m) => fetch(m, { method: "HEAD" }).then((r) => r.ok, () => false)));
  return checks.every(Boolean);
}

async function createLandmarkers(): Promise<{ face: Landmarker; pose: Landmarker }> {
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
    return { face, pose };
  } catch {
    const [face, pose] = await make("CPU");   // no WebGL2: slower but works
    return { face, pose };
  }
}

export function useCameraAnalysis(videoStream: MediaStream | null) {
  const [status, setStatus] = useState<AnalysisStatus>("off");
  const stats = useRef(new AnswerVision());

  useEffect(() => {
    if (!videoStream) { setStatus("off"); return; }
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let marks: { face: Landmarker; pose: Landmarker } | null = null;
    const video = document.createElement("video");
    video.muted = true;
    video.playsInline = true;
    video.srcObject = videoStream;
    setStatus("starting");
    (async () => {
      await video.play().catch(() => undefined);
      if (!(await modelsPresent())) { if (!stopped) setStatus("unavailable"); return; }
      try {
        marks = await createLandmarkers();
      } catch {
        if (!stopped) setStatus("unavailable");
        return;
      }
      if (stopped) { marks.face.close(); marks.pose.close(); return; }
      setStatus("on");
      let last = 0, frames = 0, windowStart = performance.now();
      const frame = () => {
        if (stopped) return;
        const started = performance.now();
        if (!document.hidden && marks && video.readyState >= 2) {   // paused while the tab is hidden
          const t = Math.max(performance.now(), last + 1);           // timestamps must increase
          last = t;
          try {
            const f = marks.face.detectForVideo(video, t);
            const p = marks.pose.detectForVideo(video, t);
            stats.current.addFrame(
              (f.faceLandmarks?.[0] as Point[] | undefined) ?? null,
              f.facialTransformationMatrixes?.[0]?.data ?? null,
              (p.landmarks?.[0] as Point[] | undefined) ?? null,
            );
            frames += 1;
          } catch { /* a dropped frame is fine */ }
        }
        const now = performance.now();
        if (now - windowStart >= 1000) {
          setDebug({ mediapipeFps: Math.round((frames * 1000) / (now - windowStart)) });
          frames = 0;
          windowStart = now;
        }
        // At least FRAME_MS apart, and at least twice the time this frame took (slow CPUs).
        timer = setTimeout(frame, Math.max(FRAME_MS, 2 * (performance.now() - started)));
      };
      frame();
    })();
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
      marks?.face.close();
      marks?.pose.close();
      video.srcObject = null;
      setDebug({ mediapipeFps: 0 });
    };
  }, [videoStream]);

  const resetSignals = useCallback(() => stats.current.reset(), []);
  const takeSignals = useCallback((): AnswerSignals => {
    const s = stats.current.summary();
    stats.current.reset();
    return s;
  }, []);

  /** The numbers so far for the current answer, without resetting (live cues). */
  const peekSignals = useCallback((): AnswerSignals => stats.current.summary(), []);

  return { status, resetSignals, takeSignals, peekSignals };
}
