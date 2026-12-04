"use client";
import { useCallback, useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { Keyboard, Mic, Square, Volume2, VolumeX } from "lucide-react";
import { useRequireAuth } from "@/components/Nav";
import { api, SessionState, skillLabel, Turn } from "@/lib/api";
import { useRecorder, useSpeech } from "@/lib/media";

type Mode = "voice" | "text";

export default function LiveInterview() {
  const ready = useRequireAuth();
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const [state, setState] = useState<SessionState | null>(null);
  const [turn, setTurn] = useState<Turn | null>(null);
  const [history, setHistory] = useState<{ q: string; a: string }[]>([]);
  const [progress, setProgress] = useState({ asked: 1, total: 0 });
  const [mode, setMode] = useState<Mode>("voice");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState<"" | "sending" | "transcribing" | "ending">("");
  const [error, setError] = useState("");
  const [showGap, setShowGap] = useState(true);
  const recorder = useRecorder();
  const speech = useSpeech();

  useEffect(() => {
    if (!ready) return;
    api.session(id).then((s) => {
      if (s.status !== "active") { router.replace(`/sessions/${id}/report`); return; }
      setState(s);
      setTurn(s.open_turn);
      setHistory(s.turns.filter((t) => t.answer_text).map((t) => ({ q: t.question_text, a: t.answer_text ?? "" })));
      const main = s.turns.filter((t) => !t.is_followup).length;
      setProgress({ asked: Math.max(1, main), total: s.max_questions });
    }).catch((e) => setError(e.message));
  }, [ready, id, router]);

  // Read each new question aloud.
  useEffect(() => { if (turn) speech.speak(turn.question_text); }, [turn?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const handleResult = useCallback((answer: string, res: Awaited<ReturnType<typeof api.answerText>>) => {
    setHistory((h) => (turn ? [...h, { q: turn.question_text, a: answer }] : h));
    setProgress(res.progress);
    setText("");
    if (res.done || !res.next_turn) router.push(`/sessions/${id}/report`);
    else setTurn(res.next_turn);
  }, [turn, id, router]);

  async function sendText() {
    if (!text.trim()) return;
    setBusy("sending"); setError("");
    try { handleResult(text, await api.answerText(id, text)); }
    catch (e) { setError(e instanceof Error ? e.message : "Could not send the answer."); }
    finally { setBusy(""); }
  }

  async function toggleRecording() {
    if (!recorder.recording) { speech.stop(); await recorder.start(); return; }
    const blob = await recorder.stop();
    setBusy("transcribing"); setError("");
    try {
      const res = await api.answerAudio(id, blob);
      handleResult(res.transcript ?? "(spoken answer)", res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not process the recording.");
    } finally { setBusy(""); }
  }

  async function endNow() {
    if (!confirm("End the interview now? Unanswered questions are skipped.")) return;
    setBusy("ending");
    await api.endSession(id).catch(() => undefined);
    router.push(`/sessions/${id}/report`);
  }

  if (!ready) return null;
  if (error && !state) return <main className="page"><p className="error">{error}</p></main>;
  if (!state || !turn) return <main className="page"><p className="muted">Loading interview…</p></main>;
  const gap = state.skill_gap;

  return (
    <main className="page">
      <div className="row">
        <h1 style={{ margin: 0 }}>{state.role_title || "Mock interview"}</h1>
        <span className="chip">{state.round_type}</span>
        <span className="spacer" />
        <span className="muted small">Question {Math.min(progress.asked, progress.total)} of {progress.total}</span>
        <button className="btn" onClick={() => speech.setEnabled(!speech.enabled)} title="Read questions aloud">
          {speech.enabled ? <Volume2 size={16} /> : <VolumeX size={16} />}
        </button>
        <button className="btn btn-danger" onClick={endNow} disabled={busy !== ""}>End</button>
      </div>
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
        <div className="row small muted" style={{ marginBottom: 10 }}>
          <span>{turn.is_followup ? "Follow-up" : skillLabel(turn.skill)}</span>
          <span>·</span>
          <span>{turn.question_type}</span>
          {speech.speaking && <span className="ok">speaking…</span>}
        </div>
        <p className="question">{turn.question_text}</p>

        <div className="row" style={{ marginTop: 20 }}>
          <button className={`btn ${mode === "voice" ? "btn-primary" : ""}`} onClick={() => setMode("voice")}><Mic size={14} /> Speak</button>
          <button className={`btn ${mode === "text" ? "btn-primary" : ""}`} onClick={() => setMode("text")}><Keyboard size={14} /> Type</button>
        </div>

        {mode === "voice" ? (
          <div className="row" style={{ marginTop: 20 }}>
            <button className={`btn ${recorder.recording ? "btn-record" : "btn-primary"}`} onClick={toggleRecording} disabled={busy !== ""}>
              {recorder.recording ? <><Square size={14} /> Stop and send</> : <><Mic size={14} /> Start answering</>}
            </button>
            {recorder.recording && <span><span className="dot" /> {recorder.seconds}s</span>}
            {busy === "transcribing" && <span className="muted">Transcribing and choosing the next question…</span>}
            {recorder.error && <span className="error">{recorder.error}</span>}
          </div>
        ) : (
          <div style={{ marginTop: 16 }}>
            <textarea value={text} onChange={(e) => setText(e.target.value)} placeholder="Type your answer…"
                      onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) sendText(); }} />
            <div className="row" style={{ marginTop: 8 }}>
              <button className="btn btn-primary" onClick={sendText} disabled={busy !== "" || !text.trim()}>
                {busy === "sending" ? "Sending…" : "Send answer"}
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
    </main>
  );
}
