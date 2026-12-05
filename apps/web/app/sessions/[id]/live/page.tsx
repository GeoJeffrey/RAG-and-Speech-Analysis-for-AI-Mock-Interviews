"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Camera, CameraOff, Keyboard, Mic, Square, Volume2, VolumeX } from "lucide-react";
import { useRequireAuth } from "@/components/Nav";
import MediaDebug from "@/components/MediaDebug";
import { accessToken, api, SessionState, skillLabel } from "@/lib/api";
import { defaultVoice, LiveConnection, LiveEvent, LiveTurn, Persona, pickVoices, SentenceSpeaker, Signals } from "@/lib/live";
import { useMedia } from "@/lib/media/MediaProvider";
import { useAnswerRecorder } from "@/lib/media/useAnswerRecorder";
import { useCameraAnalysis } from "@/lib/media/useCameraAnalysis";
import { VoiceActivity } from "@/lib/vad";

type Mode = "voice" | "text";
type Busy = "" | "sending" | "transcribing" | "thinking" | "ending";

export default function LiveInterview() {
  const ready = useRequireAuth();
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const search = useSearchParams();
  const media = useMedia();
  const [state, setState] = useState<SessionState | null>(null);
  const [turn, setTurn] = useState<LiveTurn | null>(null);
  const [history, setHistory] = useState<{ q: string; a: string }[]>([]);
  const [progress, setProgress] = useState({ asked: 1, total: 0 });
  const [mode, setMode] = useState<Mode>(search.get("type") === "1" ? "text" : "voice");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState<Busy>("");
  const [error, setError] = useState("");
  const [showGap, setShowGap] = useState(true);
  const [live, setLive] = useState<LiveConnection | null>(null);
  const [connection, setConnection] = useState<"connecting" | "live" | "standard">("connecting");
  const [saying, setSaying] = useState("");          // interviewer text as it streams in
  const [speaking, setSpeaking] = useState(false);
  const [voiceOn, setVoiceOn] = useState(true);
  const bargeIn = media.prefs.bargeIn;   // talk over the interviewer to answer (remembered)
  const recorder = useAnswerRecorder(media.audioTrack);

  // Devices are opened on the join screen; a reload of the call goes back there.
  useEffect(() => {
    if (ready && media.status === "idle") router.replace(`/sessions/${id}/join${window.location.search}`);
  }, [ready, media.status, id, router]);
  const { release } = media;
  useEffect(() => () => release(), [release]);   // leaving the call frees the microphone and camera

  const voiceOnRef = useRef(voiceOn);
  voiceOnRef.current = voiceOn;
  // Panel round: each interviewer speaks with their own voice. Personas are
  // remembered in the order they appear, so voice choices stay stable.
  const personas = useRef<Persona[]>([]);
  const voicePersona = useRef<Persona | null>(null);
  const [speakerPersona, setSpeakerPersona] = useState<Persona | null>(null);
  const speakAs = (p: Persona | null | undefined) => {
    if (p && !personas.current.some((x) => x.id === p.id)) personas.current.push(p);
    voicePersona.current = p ?? null;
    setSpeakerPersona(p ?? null);
  };
  const voiceFor = (): SpeechSynthesisVoice | null => {
    const p = voicePersona.current;
    if (!p || typeof window === "undefined" || !("speechSynthesis" in window)) return defaultVoice();
    return pickVoices(personas.current, window.speechSynthesis.getVoices())[p.id] ?? defaultVoice();
  };
  const speaker = useRef<SentenceSpeaker | null>(null);
  if (!speaker.current) {
    speaker.current = new SentenceSpeaker({ enabled: () => voiceOnRef.current, voice: voiceFor, onSpeaking: setSpeaking });
  }
  const turnRef = useRef<LiveTurn | null>(null);
  turnRef.current = turn;
  const answerRef = useRef("");                       // the answer being processed, for the history list

  // Camera feedback: eye contact, posture and fidgeting, measured in the browser per answer
  // from the shared camera stream.
  const cameraOn = media.prefs.camOn && !!media.videoStream;
  const camera = useCameraAnalysis(cameraOn ? media.videoStream : null);
  const signals = (): Signals => (cameraOn && camera.status === "on" ? camera.takeSignals() : {});
  useEffect(() => { camera.resetSignals(); }, [turn?.id, camera.resetSignals]);   // measure each answer separately

  // ── server events (live mode) ──────────────────────────────────────────────
  const onEvent = useCallback((e: LiveEvent) => {
    switch (e.type) {
      case "turn":
        if (turnRef.current && answerRef.current) {
          const q = turnRef.current.question_text;
          setHistory((h) => [...h, { q, a: answerRef.current }]);
        }
        answerRef.current = "";
        setTurn(e.turn);
        setProgress(e.progress);
        setBusy("");
        setText("");
        break;
      case "status":
        setBusy(e.stage);
        setSaying("");
        speakAs(turnRef.current?.persona);   // the acknowledgement comes from whoever asked
        break;
      case "transcript":
        answerRef.current = e.text;
        break;
      case "say_delta":
        if (e.persona && e.persona.id !== voicePersona.current?.id) {
          speaker.current?.flush();             // finish the previous speaker's sentence in their voice
          speakAs(e.persona);
        }
        setSaying((s) => s + e.text);
        speaker.current?.push(e.text);
        break;
      case "say_done":
        speaker.current?.flush();
        break;
      case "done":
        router.push(e.report_url);
        break;
      case "retry":       // nothing usable was heard: same question, try again
        answerRef.current = "";
        setError(e.message);
        setSaying("");
        setBusy("");
        break;
      case "error":
        if (e.message) setError(e.message);
        setBusy("");
        break;
    }
  }, [router]);

  // ── load the session, then try the live socket ─────────────────────────────
  useEffect(() => {
    if (!ready) return;
    let cancelled = false;
    let conn: LiveConnection | null = null;
    (async () => {
      try {
        const s = await api.session(id);
        if (s.status !== "active") { router.replace(`/sessions/${id}/report`); return; }
        if (cancelled) return;
        setState(s);
        setHistory(s.turns.filter((t) => t.answer_text).map((t) => ({ q: t.question_text, a: t.answer_text ?? "" })));
        const main = s.turns.filter((t) => !t.is_followup).length;
        setProgress({ asked: Math.max(1, main), total: s.max_questions });
        try {
          await api.me();   // refreshes an expired access token before the socket uses it
          conn = await LiveConnection.connect(id, accessToken() ?? "", onEvent);
          if (cancelled) { conn.close(); return; }
          setLive(conn);
          setConnection("live");
        } catch {
          if (cancelled) return;
          setConnection("standard");
          setTurn(s.open_turn);
        }
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : "Could not load the interview.");
      }
    })();
    return () => { cancelled = true; conn?.close(); speaker.current?.cancel(); };
  }, [ready, id, router, onEvent]);

  // Read the first question aloud (later ones arrive as streamed speech in live mode).
  const firstSpoken = useRef(false);
  useEffect(() => {
    if (!turn || firstSpoken.current) return;
    firstSpoken.current = true;
    speakAs(turn.persona);
    speaker.current?.say(turn.question_text);
  }, [turn]);

  // ── barge-in: start answering by talking over the interviewer ───────────────
  const vad = useRef(new VoiceActivity());
  const liveState = useRef({ speaking, recording: recorder.recording, bargeIn, busy, open: !!live?.open, voice: mode === "voice" });
  liveState.current = { speaking, recording: recorder.recording, bargeIn, busy, open: !!live?.open, voice: mode === "voice" };
  const startAnswering = useRef<() => void>(() => undefined);
  const { addLevelListener } = media;
  useEffect(() => addLevelListener((level, dtMs) => {
    const st = liveState.current;
    if (st.recording || !st.voice) return;   // the detector is off while recording
    if (!st.speaking) {                      // nobody talking: learn the room's noise level
      vad.current.calibrate(level, dtMs);
      vad.current.reset();
      return;
    }
    if (st.bargeIn && st.open && !st.busy && vad.current.step(level, dtMs)) {
      speaker.current?.cancel();
      live?.interrupt();
      startAnswering.current();
    }
  }), [addLevelListener, live]);

  // ── standard (HTTP) mode ───────────────────────────────────────────────────
  const handleHttpResult = useCallback((answer: string, res: Awaited<ReturnType<typeof api.answerText>>) => {
    setHistory((h) => (turn ? [...h, { q: turn.question_text, a: answer }] : h));
    setProgress(res.progress);
    setText("");
    if (res.done || !res.next_turn) router.push(`/sessions/${id}/report`);
    else {
      setTurn(res.next_turn);
      speakAs(res.next_turn.persona);
      speaker.current?.say(res.next_turn.question_text);
    }
  }, [turn, id, router]);

  async function sendText() {
    if (!text.trim() || busy) return;
    setError("");
    speaker.current?.cancel();
    if (live?.open) {
      answerRef.current = text;
      setBusy("sending");
      setSaying("");
      live.textAnswer(text, signals());
      return;
    }
    setBusy("sending");
    try { handleHttpResult(text, await api.answerText(id, text, signals())); }
    catch (e) { setError(e instanceof Error ? e.message : "Could not send the answer."); }
    finally { setBusy(""); }
  }

  async function startRecording() {
    speaker.current?.cancel();
    setError("");
    await media.enableAudio();
    recorder.start(live?.open ? (c: Blob) => live.sendAudio(c) : undefined);
  }
  startAnswering.current = () => { void startRecording(); };

  async function toggleRecording() {
    if (!recorder.recording) {
      await startRecording();
      return;
    }
    const { blob, problem } = await recorder.stop();
    if (problem) {                       // too short or nothing recorded: do not send it
      live?.discard();
      setError(problem);
      return;
    }
    if (live?.open) {
      setBusy("transcribing");
      setSaying("");
      live.answerEnd(signals());
      return;
    }
    setBusy("transcribing");
    try {
      const res = await api.answerAudio(id, blob, signals());
      handleHttpResult(res.transcript ?? "(spoken answer)", res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not process the recording.");
    } finally { setBusy(""); }
  }

  async function endNow() {
    if (!confirm("End the interview now? Unanswered questions are skipped.")) return;
    setBusy("ending");
    speaker.current?.cancel();
    if (recorder.recording) { await recorder.stop(); live?.discard(); }
    if (live?.open) { live.end(); return; }
    await api.endSession(id).catch(() => undefined);
    router.push(`/sessions/${id}/report`);
  }

  if (!ready) return null;
  if (error && !state) return <main className="page"><p className="error">{error}</p></main>;
  if (!state || !turn) return <main className="page"><p className="muted">Loading interview…</p></main>;
  const gap = state.skill_gap;
  const status = busy === "transcribing" ? "Transcribing your answer…"
    : busy === "thinking" || busy === "sending" ? "Thinking…" : "";

  return (
    <main className="page">
      <div className="row">
        <h1 style={{ margin: 0 }}>{state.role_title || "Mock interview"}</h1>
        <span className="chip">{state.round_type}</span>
        <span className={`chip ${connection === "live" ? "chip-good" : ""}`} data-testid="connection"
              title={connection === "live" ? "Streaming over a live connection" : "Standard request/response mode"}>
          {connection === "live" ? "Live" : connection === "standard" ? "Standard mode" : "Connecting…"}
        </span>
        <span className="spacer" />
        <span className="muted small">Question {Math.min(progress.asked, progress.total)} of {progress.total}</span>
        <button className={`btn ${cameraOn ? "btn-primary" : ""}`} onClick={() => void media.setCamOn(!media.prefs.camOn)}
                data-testid="camera-toggle" aria-pressed={cameraOn}
                title={cameraOn ? "Turn the camera off" : "Turn the camera on for eye-contact and posture feedback"}>
          {cameraOn ? <Camera size={16} /> : <CameraOff size={16} />}
        </button>
        <button className="btn" onClick={() => { if (voiceOn) speaker.current?.cancel(); setVoiceOn(!voiceOn); }}
                title="Read questions aloud">
          {voiceOn ? <Volume2 size={16} /> : <VolumeX size={16} />}
        </button>
        <button className="btn btn-danger" onClick={endNow} disabled={busy === "ending"}>End</button>
      </div>
      {connection === "standard" && (
        <p className="muted small" style={{ marginTop: 8 }}>
          Live mode is not available right now, so replies come all at once instead of streaming.
        </p>
      )}
      {cameraOn && (
        <div className="card camera" style={{ marginTop: 12 }}>
          <video ref={(v) => { if (v && v.srcObject !== media.videoStream) v.srcObject = media.videoStream; }}
                 muted playsInline autoPlay className="camera-preview" />
          <div>
            <strong className="small">Camera on</strong>
            <p className="muted small" style={{ margin: "4px 0" }}>
              Video never leaves your browser. Only eye contact, posture and fidgeting scores are sent with each answer.
            </p>
            <span className="small" data-testid="camera-status">
              {media.camProblem ? media.camProblem.title : camera.status === "on" ? "Analysing"
                : camera.status === "starting" ? "Starting…" : camera.status === "unavailable" ? "Camera feedback unavailable" : ""}
            </span>
          </div>
        </div>
      )}
      <div className="bar" style={{ margin: "14px 0 24px" }}>
        <span style={{ width: `${(100 * Math.min(progress.asked, progress.total)) / Math.max(progress.total, 1)}%` }} />
      </div>

      {gap && showGap && history.length === 0 && (
        <div className="card" style={{ marginBottom: 16 }}>
          <div className="row">
            <h3 style={{ margin: 0 }}>Your resume covers {Math.round(gap.coverage * 100)}% of the required skills</h3>
            <span className="spacer" />
            <button className="btn small" onClick={() => setShowGap(false)}>Hide</button>
          </div>
          <p className="muted small">Expect questions on the gaps; they are where the interviewer is least sure about you.</p>
          {gap.required.map((s) => (
            <span key={s.id} className={`chip ${gap.matched.includes(s.id) ? "chip-good" : gap.missing.some((m) => m.id === s.id) ? "chip-bad" : ""}`}>
              {s.name}
            </span>
          ))}
        </div>
      )}

      <div className="card">
        {(busy && saying ? speakerPersona : turn.persona) && (() => {
          const p = (busy && saying ? speakerPersona : turn.persona)!;
          return (
            <div className="row" style={{ marginBottom: 10 }} data-testid="speaker">
              <span className="avatar" aria-hidden>{p.name.slice(0, 1)}</span>
              <span><strong>{p.name}</strong> <span className="muted small">{p.title}</span></span>
            </div>
          );
        })()}
        <div className="row small muted" style={{ marginBottom: 10 }}>
          <span>{turn.is_followup ? "Follow-up" : skillLabel(turn.skill)}</span>
          <span>·</span>
          <span>{turn.question_type}</span>
          {speaking && <span className="ok">speaking…</span>}
        </div>
        {busy && saying ? (
          <p className="question" data-testid="saying">{saying}</p>
        ) : (
          <p className="question" data-testid="question" data-turn={turn.id}>{turn.question_text}</p>
        )}
        {status && <p className="muted small" data-testid="status">{status}</p>}

        <div className="row" style={{ marginTop: 20 }}>
          <button className={`btn ${mode === "voice" ? "btn-primary" : ""}`} onClick={() => setMode("voice")}><Mic size={14} /> Speak</button>
          <button className={`btn ${mode === "text" ? "btn-primary" : ""}`} onClick={() => setMode("text")}><Keyboard size={14} /> Type</button>
        </div>

        {mode === "voice" ? (
          <>
          <div className="row" style={{ marginTop: 20 }}>
            <button className={`btn ${recorder.recording ? "btn-record" : "btn-primary"}`} onClick={toggleRecording}
                    disabled={busy !== "" && !recorder.recording}>
              {recorder.recording ? <><Square size={14} /> Stop and send</> : <><Mic size={14} /> Start answering</>}
            </button>
            {recorder.recording && <span><span className="dot" /> {recorder.seconds}s</span>}
            <span className="meter" title="Microphone level" data-testid="mic-level">
              <span style={{ width: `${Math.round(media.level * 100)}%` }} />
            </span>
            {(recorder.error || media.micProblem) && (
              <span className="error">{recorder.error || `${media.micProblem?.title}. ${media.micProblem?.detail}`}</span>
            )}
          </div>
          {connection === "live" && (
            <label className="check small" style={{ marginTop: 12 }}>
              <input type="checkbox" checked={bargeIn} onChange={(e) => media.updatePrefs({ bargeIn: e.target.checked })} />
              <span>
                Start answering by speaking, even while the interviewer is talking.{" "}
                <span className="muted">Use headphones, or laptop speakers may trigger it.</span>
              </span>
            </label>
          )}
          </>
        ) : (
          <div style={{ marginTop: 16 }}>
            <textarea value={text} onChange={(e) => setText(e.target.value)} placeholder="Type your answer…"
                      onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) sendText(); }} />
            <div className="row" style={{ marginTop: 8 }}>
              <button className="btn btn-primary" onClick={sendText} disabled={busy !== "" || !text.trim()}>
                {busy === "sending" || busy === "thinking" ? "Sending…" : "Send answer"}
              </button>
              <span className="muted small">Ctrl + Enter to send</span>
            </div>
          </div>
        )}
        {error && <p className="error">{error}</p>}
      </div>

      {history.length > 0 && (
        <>
          <h2>So far</h2>
          {[...history].reverse().map((h, i) => (
            <div className="card" key={i}>
              <p className="muted small" style={{ marginTop: 0 }}>{h.q}</p>
              <p className="transcript" style={{ marginBottom: 0 }}>{h.a}</p>
            </div>
          ))}
          <p className="muted small">Scores appear in the report once the interview ends.</p>
        </>
      )}
      <MediaDebug />
    </main>
  );
}
