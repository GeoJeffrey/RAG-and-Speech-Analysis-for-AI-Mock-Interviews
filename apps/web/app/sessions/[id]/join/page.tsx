"use client";
import { useEffect, useRef, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { Mic, MicOff, Video, VideoOff, Volume2 } from "lucide-react";
import { useRequireAuth } from "@/components/Nav";
import MediaDebug from "@/components/MediaDebug";
import { api, SessionState } from "@/lib/api";
import { MediaProblem } from "@/lib/media/errors";
import { useMedia } from "@/lib/media/MediaProvider";
import { SentenceSpeaker } from "@/lib/live";

const ROUND_NAMES: Record<string, string> = {
  mixed: "Mixed round", technical: "Technical round", hr: "HR round", stress: "Stress round", panel: "Panel round",
};

function Problem({ problem, testId }: { problem: MediaProblem; testId: string }) {
  return (
    <div className="problem" role="alert" data-testid={testId} data-code={problem.code}>
      <strong>{problem.title}</strong>
      <p>{problem.detail}</p>
    </div>
  );
}

/** Five bars that rise with the microphone level. */
function Levels({ level }: { level: number }) {
  const lit = Math.round(Math.min(1, level * 1.6) * 5);
  return (
    <span className="levels" data-testid="mic-level" data-level={Math.round(level * 100)} aria-hidden>
      {[6, 10, 14, 18, 22].map((h, i) => <i key={h} className={i < lit ? "on" : ""} style={{ height: h }} />)}
    </span>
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

  const [testing, setTesting] = useState(false);
  const [soundProblem, setSoundProblem] = useState<string | null>(null);
  const [soundHeard, setSoundHeard] = useState(false);
  async function testSound() {
    setTesting(true);
    setSoundProblem(null);
    const problem = await new SentenceSpeaker({ enabled: () => true }).test();
    setSoundProblem(problem);
    setSoundHeard(!problem);
    setTesting(false);
  }

  async function join(typeOnly = false) {
    setJoining(true);
    await media.enableAudio();   // created and resumed on this click, never on page load
    if ("speechSynthesis" in window) { const u = new SpeechSynthesisUtterance(" "); u.volume = 0; window.speechSynthesis.speak(u); }   // unlock speech from this click
    const params = new URLSearchParams(window.location.search);
    if (typeOnly) params.set("type", "1");
    const q = params.toString();
    router.push(`/sessions/${id}/live${q ? `?${q}` : ""}`);
  }

  if (!ready) return null;
  const micBroken = !!media.micProblem && media.micProblem.code !== "silent";
  const camOn = media.prefs.camOn;
  const minutes = session ? session.max_questions * 2 : 0;
  const people = session?.interviewers ?? [];

  return (
    <main className="stage join" data-testid="join">
      <div className="join-grid">
        <section className="join-preview" aria-label="Your camera and microphone">
          <div className="tile">
            {camOn && media.videoStream ? (
              <video ref={preview} muted playsInline autoPlay data-testid="preview" aria-label="Your camera preview" />
            ) : (
              <>
                <span className="tile-initial" aria-hidden>You</span>
                <span className="stage-muted small" data-testid="preview">{camOn ? "Starting your camera…" : "Camera is off"}</span>
              </>
            )}
            <div className="tile-controls">
              <button className={`round ${media.micOn ? "" : "off"}`} onClick={() => media.setMicOn(!media.micOn)}
                      aria-pressed={media.micOn} aria-label={media.micOn ? "Turn microphone off" : "Turn microphone on"}
                      data-tip={media.micOn ? "Turn microphone off" : "Turn microphone on"} data-testid="mic-toggle">
                {media.micOn ? <Mic /> : <MicOff />}
              </button>
              <button className={`round ${camOn ? "" : "off"}`} onClick={() => void media.setCamOn(!camOn)}
                      aria-pressed={camOn} aria-label={camOn ? "Turn camera off" : "Turn camera on"}
                      data-tip={camOn ? "Turn camera off" : "Turn camera on"} data-testid="cam-toggle">
                {camOn ? <Video /> : <VideoOff />}
              </button>
              {media.audioContext ? (
                <Levels level={media.micOn ? media.level : 0} />
              ) : (
                <button className="pill pill-plain" style={{ marginLeft: "auto", height: 36 }}
                        onClick={() => void media.enableAudio()} data-testid="test-mic">Check my microphone</button>
              )}
            </div>
          </div>

          <div className="devices">
            <div className="device">
              <label htmlFor="mic">Microphone</label>
              <select id="mic" value={media.prefs.micId} onChange={(e) => media.updatePrefs({ micId: e.target.value })}
                      data-testid="mic-select">
                <option value="">{media.defaultMic ? `System default (${media.defaultMic})` : "System default"}</option>
                {media.devices.mics.filter((d) => d.deviceId !== "default").map((d) => (
                  <option key={d.deviceId} value={d.deviceId}>{d.label || "Microphone"}</option>
                ))}
              </select>
              {media.headset && (
                <p className="device-hint" data-testid="headset-hint" role="status">
                  {media.headset.label} is connected, but the system default is {media.defaultMic || "another microphone"}.{" "}
                  <button type="button" className="link-button" data-testid="use-headset"
                          onClick={() => media.updatePrefs({ micId: media.headset!.deviceId })}>
                    Use {media.headset.label.replace(/\s*\(.*\)\s*$/, "")}
                  </button>
                </p>
              )}
            </div>
            <div className="device">
              <label htmlFor="cam">Camera</label>
              <select id="cam" value={media.prefs.camId} onChange={(e) => media.updatePrefs({ camId: e.target.value })}
                      data-testid="cam-select">
                <option value="">System default</option>
                {media.devices.cams.map((d) => <option key={d.deviceId} value={d.deviceId}>{d.label || "Camera"}</option>)}
              </select>
            </div>
            <div className="device">
              <label htmlFor="test-sound">Interviewer voice</label>
              <div className="device-line">
                <button id="test-sound" className="pill pill-plain" style={{ height: 36 }} disabled={testing}
                        onClick={() => void testSound()} data-testid="test-sound">
                  <Volume2 aria-hidden style={{ width: 16, height: 16, marginRight: 6 }} />{testing ? "Playing…" : "Test sound"}
                </button>
              </div>
              <p className="device-hint" data-testid="sound-result" role="status">
                {soundProblem ? soundProblem : soundHeard ? "If you heard the interviewer, you are set. If not, check the volume." : "The interviewer speaks through your computer's default sound output (set in the system sound settings)."}
              </p>
            </div>
          </div>
          <p className="stage-note">Use headphones if you can: they stop the interviewer hearing itself.</p>
        </section>

        <section className="join-info" aria-labelledby="join-title">
          <h1 id="join-title">Ready when you are</h1>
          {error && <p className="error">{error}</p>}
          {session && (
            <>
              <p className="join-role">{session.role_title || "Practice interview"}</p>
              <p className="join-meta">
                {ROUND_NAMES[session.round_type] ?? session.round_type}, {session.max_questions} questions, about {minutes} minutes
              </p>
              <p className="join-how">The interviewer reads each question aloud. Answer out loud with the Answer button
                or the space bar, or press T to type an answer instead.</p>
              {people.length > 0 ? (
                <ul className="people" aria-label="Interviewers">
                  {people.map((p) => (
                    <li key={p.id}><span className="avatar" aria-hidden>{p.name.slice(0, 1)}</span>
                      <span>{p.name}<span className="stage-muted">, {p.title}</span></span></li>
                  ))}
                </ul>
              ) : <p className="stage-muted">One interviewer</p>}
            </>
          )}

          {media.micProblem && <Problem problem={media.micProblem} testId="mic-problem" />}
          {media.camProblem && <Problem problem={media.camProblem} testId="cam-problem" />}

          <div className="join-actions">
            <button className="pill pill-signal" onClick={() => void join()} data-testid="join-button"
                    disabled={joining || media.status !== "ready" || micBroken}>
              {joining ? "Joining…" : "Join interview"}
            </button>
            {micBroken && (
              <button className="pill pill-plain" onClick={() => void join(true)} data-testid="join-typing">
                Join and type my answers
              </button>
            )}
          </div>
          <p className="privacy">Video never leaves your browser. Only your answers, and a few camera numbers if the
            camera is on, are sent.</p>
        </section>
      </div>
      <MediaDebug />
    </main>
  );
}
