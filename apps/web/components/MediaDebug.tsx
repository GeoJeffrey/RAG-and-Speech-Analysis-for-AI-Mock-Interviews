"use client";
/** Diagnostics overlay, shown on the join screen and in the call with ?debug=1. */
import { useEffect, useState } from "react";
import { debugEnabled, useDebugInfo } from "@/lib/media/debug";
import { useMedia } from "@/lib/media/MediaProvider";

function trackState(t: MediaStreamTrack | null): string {
  if (!t) return "none";
  return `${t.readyState}${t.muted ? ", MUTED by system" : ""}${t.enabled ? "" : ", off"} · ${t.label || "?"}`;
}

export default function MediaDebug() {
  const [on, setOn] = useState(false);
  useEffect(() => setOn(debugEnabled()), []);
  const media = useMedia();
  const info = useDebugInfo();
  const [rms, setRms] = useState(0);
  const { addLevelListener } = media;
  useEffect(() => {
    if (!on) return;
    let lastShown = 0;
    return addLevelListener((value) => {
      const now = performance.now();
      if (now - lastShown > 200) { lastShown = now; setRms(value); }
    });
  }, [on, addLevelListener]);
  if (!on) return null;

  const rows: [string, string][] = [
    ["secure context", String(media.secure)],
    ["media status", media.status],
    ["audio track", trackState(media.audioTrack)],
    ["video track", trackState(media.videoTrack)],
    ["audio context", media.audioContext ? `${media.audioContext.state}, ${media.audioContext.sampleRate} Hz` : "not created (needs a click)"],
    ["sample rate", media.sampleRate ? `${media.sampleRate} Hz` : "-"],
    ["live RMS", `${rms.toFixed(5)} (${rms > 0 ? (20 * Math.log10(rms)).toFixed(1) : "-inf"} dBFS)`],
    ["mic problem", media.micProblem?.code ?? "none"],
    ["camera problem", media.camProblem?.code ?? "none"],
    ["recorder", `${info.mimeType || "-"} · ${info.chunks} chunks · ${info.recordedBytes} bytes · last ${info.lastRecordingMs} ms`],
    ["websocket", info.socket],
    ["mediapipe", `${info.mediapipeFps} fps`],
  ];
  return (
    <aside className="media-debug" aria-label="Media diagnostics" data-testid="media-debug">
      <strong>Media diagnostics</strong>
      <dl>
        {rows.map(([k, v]) => (<div key={k}><dt>{k}</dt><dd>{v}</dd></div>))}
      </dl>
      {info.speechLog.length > 0 && (
        <ol className="speech-log" data-testid="speech-log" aria-label="Interviewer speech log">
          {info.speechLog.map((line, i) => <li key={i}>{line}</li>)}
        </ol>
      )}
    </aside>
  );
}
