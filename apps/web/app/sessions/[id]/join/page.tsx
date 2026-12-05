"use client";
import { useEffect, useRef, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { useRequireAuth } from "@/components/Nav";
import MediaDebug from "@/components/MediaDebug";
import { api, SessionState } from "@/lib/api";
import { MediaProblem } from "@/lib/media/errors";
import { useMedia } from "@/lib/media/MediaProvider";

function Problem({ problem, testId }: { problem: MediaProblem; testId: string }) {
  return (
    <div className="problem" role="alert" data-testid={testId} data-code={problem.code}>
      <strong>{problem.title}</strong>
      <p>{problem.detail}</p>
    </div>
  );
}

export default function JoinInterview() {
  const ready = useRequireAuth();
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const media = useMedia();
  const [session, setSession] = useState<SessionState | null>(null);
  const [error, setError] = useState("");
  const [joining, setJoining] = useState(false);
  const preview = useRef<HTMLVideoElement | null>(null);

  useEffect(() => {
    if (!ready) return;
    api.session(id).then((s) => {
      if (s.status !== "active") router.replace(`/sessions/${id}/report`);
      else setSession(s);
    }).catch((e) => setError(e.message));
  }, [ready, id, router]);

  // Ask for the microphone and camera as soon as the screen opens (no AudioContext yet).
  const { start } = media;
  useEffect(() => { if (ready) void start(); }, [ready, start]);

  useEffect(() => {
    if (preview.current) preview.current.srcObject = media.videoStream;
  }, [media.videoStream]);

  async function join(typeOnly = false) {
    setJoining(true);
    await media.enableAudio();   // created and resumed on this click, never on page load
    router.push(`/sessions/${id}/live${typeOnly ? "?type=1" : ""}${window.location.search.includes("debug=1") ? `${typeOnly ? "&" : "?"}debug=1` : ""}`);
  }

  if (!ready) return null;
  if (error) return <main className="page"><p className="error">{error}</p></main>;
  const micBroken = !!media.micProblem && media.micProblem.code !== "silent";

  return (
    <main className="page" data-testid="join">
      <h1>Ready to start?</h1>
      {session && (
        <p className="sub">
          {session.role_title || "Mock interview"} · {session.round_type} round · {session.max_questions} questions
        </p>
      )}

      <div className="card">
        <video ref={preview} muted playsInline autoPlay className="camera-preview" data-testid="preview" />
        <div className="row" style={{ marginTop: 12 }}>
          <button className="btn" onClick={() => media.setMicOn(!media.micOn)} aria-pressed={media.micOn}
                  data-testid="mic-toggle">{media.micOn ? "Mic on" : "Mic off"}</button>
          <button className="btn" onClick={() => void media.setCamOn(!media.prefs.camOn)} aria-pressed={media.prefs.camOn}
                  data-testid="cam-toggle">{media.prefs.camOn ? "Camera on" : "Camera off"}</button>
          {media.audioContext ? (
            <span className="meter" title="Microphone level" data-testid="mic-level">
              <span style={{ width: `${Math.round(media.level * 100)}%` }} />
            </span>
          ) : (
            <button className="btn" onClick={() => void media.enableAudio()} data-testid="test-mic">Test microphone</button>
          )}
        </div>

        <div className="row" style={{ marginTop: 12 }}>
          <label>Microphone
            <select value={media.prefs.micId} onChange={(e) => media.updatePrefs({ micId: e.target.value })} data-testid="mic-select">
              <option value="">System default</option>
              {media.devices.mics.filter((d) => d.deviceId !== "default").map((d) => (
                <option key={d.deviceId} value={d.deviceId}>{d.label || "Microphone"}</option>
              ))}
            </select>
          </label>
          <label>Camera
            <select value={media.prefs.camId} onChange={(e) => media.updatePrefs({ camId: e.target.value })} data-testid="cam-select">
              <option value="">System default</option>
              {media.devices.cams.map((d) => <option key={d.deviceId} value={d.deviceId}>{d.label || "Camera"}</option>)}
            </select>
          </label>
          {media.speakerSelectable && (
            <label>Speaker
              <select value={media.prefs.speakerId} onChange={(e) => media.updatePrefs({ speakerId: e.target.value })}>
                <option value="">System default</option>
                {media.devices.speakers.filter((d) => d.deviceId !== "default").map((d) => (
                  <option key={d.deviceId} value={d.deviceId}>{d.label || "Speaker"}</option>
                ))}
              </select>
            </label>
          )}
          <button className="btn" onClick={() => void media.playTestSound()}>Test sound</button>
        </div>
        <p className="muted small">Headphones recommended — they stop the interviewer hearing itself.</p>

        {media.micProblem && <Problem problem={media.micProblem} testId="mic-problem" />}
        {media.camProblem && <Problem problem={media.camProblem} testId="cam-problem" />}

        <div className="row" style={{ marginTop: 16 }}>
          <button className="btn btn-primary" onClick={() => void join()} disabled={joining || media.status !== "ready" || micBroken}
                  data-testid="join-button">
            {joining ? "Joining…" : "Join interview"}
          </button>
          {micBroken && (
            <button className="btn" onClick={() => void join(true)} data-testid="join-typing">Join and type my answers</button>
          )}
        </div>
      </div>
      <MediaDebug />
    </main>
  );
}
