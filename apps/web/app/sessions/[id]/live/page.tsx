"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import {
  Captions, CaptionsOff, Keyboard, Mic, MicOff, PanelRight, PhoneOff, Square, Video, VideoOff, X,
} from "lucide-react";
import { useRequireAuth } from "@/components/Nav";
import MediaDebug from "@/components/MediaDebug";
import CodingPanel from "@/components/CodingPanel";
import type { CaseResult } from "@/lib/coding";
import { accessToken, api, SessionState } from "@/lib/api";
import {
  applyPartial, captionTail, CodingResult, CodingSnapshot, defaultVoice, EMPTY_CAPTION, LiveCaption, LiveConnection, LiveEvent, LiveTurn, Persona,
  pickVoices, SentenceSpeaker, Signals, stripMarkdown,
} from "@/lib/live";
import { logSpeech } from "@/lib/media/debug";
import { useMedia } from "@/lib/media/MediaProvider";
import { useAnswerRecorder } from "@/lib/media/useAnswerRecorder";
import { useCameraAnalysis } from "@/lib/media/useCameraAnalysis";
import { VoiceActivity } from "@/lib/vad";

type Busy = "" | "sending" | "transcribing" | "thinking" | "ending";
interface Exchange { q: string; a: string; asker: string }
/** One thing the interviewer said (time-up line, review, acknowledgement, question): captioned on its own. */
interface Said { id: number; text: string; question?: boolean }

const SINGLE: Record<string, string> = {
  mixed: "Interviewer", technical: "Technical interviewer", hr: "HR interviewer", stress: "Senior interviewer",
};

const clock = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const isTyping = (el: EventTarget | null) =>
  el instanceof HTMLElement && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || el.isContentEditable);

function InterviewerTile({ name, title, speaking, state, testId }: {
  name: string; title: string; speaking: boolean; state: string; testId: string;
}) {
  return (
    <div className="tile" data-speaking={speaking} data-testid={testId} aria-label={`${name}, ${title}${speaking ? ", speaking" : ""}`}>
      <span className="tile-initial" aria-hidden>{name.slice(0, 1)}</span>
      <span className="tile-name">{name}</span>
      <span className="tile-title">{title}</span>
      <span className="tile-state" aria-live="polite">{state}</span>
    </div>
  );
}

export default function CallRoom() {
  const ready = useRequireAuth();
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const search = useSearchParams();
  const media = useMedia();
  const [state, setState] = useState<SessionState | null>(null);
  const [turn, setTurn] = useState<LiveTurn | null>(null);
  const [history, setHistory] = useState<Exchange[]>([]);
  const [progress, setProgress] = useState({ asked: 1, total: 0 });
  const [text, setText] = useState("");
  const [busy, setBusy] = useState<Busy>("");
  const [error, setError] = useState("");
  const [live, setLive] = useState<LiveConnection | null>(null);
  const [connection, setConnection] = useState<"connecting" | "live" | "standard">("connecting");
  const [said, setSaid] = useState<Said[]>([]);      // every interviewer message, in order (side panel)
  const [captionMsg, setCaptionMsg] = useState<number | null>(null);   // the message the caption shows
  const openMsg = useRef<number | null>(null);       // the message still streaming (until say_done)
  const nextMsg = useRef(1);
  const [heard, setHeard] = useState<LiveCaption>(EMPTY_CAPTION);   // live captions of the answer being spoken
  const [speaking, setSpeaking] = useState(false);
  const [voiceProblem, setVoiceProblem] = useState<string | null>(null);
  const [voiceOn, setVoiceOn] = useState(true);
  const [typeOpen, setTypeOpen] = useState(search.get("type") === "1");
  const [panelOpen, setPanelOpen] = useState(false);
  const [confirmLeave, setConfirmLeave] = useState(false);
  const [cuesOn, setCuesOn] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [notes, setNotes] = useState("");
  // The coding question (technical / mixed / panel): the problem and editor take the screen, the voice stays.
  const [coding, setCoding] = useState<CodingSnapshot | null>(null);
  const [codingAt, setCodingAt] = useState(0);
  const [codingStage, setCodingStage] = useState<"open" | "running" | "thinking" | "submitting" | "review">("open");
  const [runCases, setRunCases] = useState<CaseResult[] | null>(null);
  const [runMessage, setRunMessage] = useState("");
  const [codingResult, setCodingResult] = useState<CodingResult | null>(null);
  const [followup, setFollowup] = useState("");
  const [hintsUsed, setHintsUsed] = useState(0);
  const codingRef = useRef<CodingSnapshot | null>(null);
  codingRef.current = coding;
  const openCoding = (c: CodingSnapshot) => {
    setCoding(c); setCodingAt(Date.now()); setHintsUsed(c.hints_used); setCodingStage("open");
    setRunCases(null); setCodingResult(null); setFollowup(""); setBusy("");
  };
  const bargeIn = media.prefs.bargeIn;
  const captionsOn = media.prefs.captions;
  const recorder = useAnswerRecorder(media.audioTrack);

  // Devices are opened on the join screen; a reload of the call goes back there.
  useEffect(() => {
    if (ready && media.status === "idle") router.replace(`/sessions/${id}/join${window.location.search}`);
  }, [ready, media.status, id, router]);
  const { release } = media;
  useEffect(() => () => release(), [release]);   // leaving the call frees the microphone and camera

  useEffect(() => {
    const t = setInterval(() => setElapsed((s) => s + 1), 1000);
    return () => clearInterval(t);
  }, []);

  // Notes stay on this device only.
  const notesKey = `ie_notes_${id}`;
  useEffect(() => { setNotes(localStorage.getItem(notesKey) ?? ""); }, [notesKey]);
  useEffect(() => { localStorage.setItem(notesKey, notes); }, [notesKey, notes]);

  // ── voices: in a panel, each interviewer speaks with their own voice ───────
  const voiceOnRef = useRef(voiceOn);
  voiceOnRef.current = voiceOn;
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
    speaker.current = new SentenceSpeaker({ enabled: () => voiceOnRef.current, voice: voiceFor, onSpeaking: setSpeaking,
                                            onProblem: setVoiceProblem, onStart: (m) => setCaptionMsg(m), log: logSpeech });
  }
  /** A new interviewer message: captioned at once unless the voice is still busy with an earlier one. */
  const newMessage = (text: string, question = false): number => {
    const id = nextMsg.current++;
    setSaid((s) => [...s, { id, text, question }]);
    if (!speaker.current?.speaking) setCaptionMsg(id);
    return id;
  };
  const sayQuestion = (q: string) => { speaker.current?.say(q, newMessage(q, true)); };
  const turnRef = useRef<LiveTurn | null>(null);
  turnRef.current = turn;
  const answerRef = useRef("");

  // ── camera feedback from the shared stream ─────────────────────────────────
  const cameraOn = media.prefs.camOn && !!media.videoStream;
  const camera = useCameraAnalysis(cameraOn ? media.videoStream : null);
  const signals = (): Signals => (cameraOn && camera.status === "on" ? camera.takeSignals() : {});
  useEffect(() => { camera.resetSignals(); }, [turn?.id, camera.resetSignals]);
  const [cue, setCue] = useState<{ eye: number | null; pace: number | null }>({ eye: null, pace: null });
  const lastPace = useRef<number | null>(null);
  // Depend on the stable peekSignals, not the `camera` object: that is new on every render, and
  // the clock re-renders every second, so the 2 s timer would be reset before it ever fired.
  const { peekSignals } = camera;
  useEffect(() => {
    if (!cuesOn) return;
    const t = setInterval(() => setCue({ eye: cameraOn ? peekSignals().eye_contact_pct : null, pace: lastPace.current }), 2000);
    return () => clearInterval(t);
  }, [cuesOn, cameraOn, peekSignals]);
  const recordedSeconds = useRef(0);

  const addExchange = (q: string, a: string) =>
    setHistory((h) => [...h, { q, a, asker: turnRef.current?.persona?.name ?? "Interviewer" }]);

  /** The next question arrives inside the acknowledgement's message: make it a message of its own, so the
   * caption shows only the question once the voice reaches it. */
  const splitQuestion = (question: string) => {
    const q = question.trim();
    setSaid((s) => {
      const last = s[s.length - 1];
      if (!last || last.question || !last.text.trimEnd().endsWith(q)) return s;
      const id = nextMsg.current++;
      speaker.current?.retag(last.id, id, q);
      if (!speaker.current?.speaking) setCaptionMsg(id);
      const prefix = last.text.trimEnd().slice(0, -q.length).trim();
      return [...s.slice(0, -1), ...(prefix ? [{ ...last, text: prefix }] : []), { id, text: q, question: true }];
    });
  };

  // ── server events ──────────────────────────────────────────────────────────
  const onEvent = useCallback((e: LiveEvent) => {
    switch (e.type) {
      case "turn":
        if (turnRef.current && answerRef.current) addExchange(turnRef.current.question_text, answerRef.current);
        answerRef.current = "";
        setHeard(EMPTY_CAPTION);
        splitQuestion(e.turn.question_text);
        setTurn(e.turn);
        setProgress(e.progress);
        setBusy("");
        setText("");
        break;
      case "coding_open":
        openCoding(e.coding);
        break;
      case "coding_run":
        setRunCases(e.result.cases);
        setRunMessage(e.result.message ?? "");
        setCodingStage("open");
        break;
      case "coding_state":
        setCodingStage(e.stage === "thinking" ? "open" : e.stage);
        if (e.hints_used != null) setHintsUsed(e.hints_used);
        break;
      case "coding_result":
        setCodingResult(e.result);
        setCodingStage("review");
        break;
      case "coding_followup":
        setFollowup(e.question);
        setCodingStage("review");
        setBusy("");
        break;
      case "coding_closed":
        setCoding(null); setFollowup(""); setCodingResult(null); setRunCases(null); setBusy("");
        setRunMessage(""); setError("");   // the coding stage is over: no coding status stays on screen
        break;
      case "status":
        setBusy(e.stage);
        setCaptionMsg(null);
        speakAs(turnRef.current?.persona);   // the acknowledgement comes from whoever asked
        break;
      case "partial":
        setHeard((h) => applyPartial(h, e));
        break;
      case "transcript":
        if (codingRef.current) { setBusy(""); setHeard(EMPTY_CAPTION); break; }   // thinking aloud or a question: not an answer
        answerRef.current = e.text;
        setHeard(EMPTY_CAPTION);
        if (recordedSeconds.current > 0) {
          lastPace.current = Math.round((e.text.split(/\s+/).filter(Boolean).length / recordedSeconds.current) * 60);
        }
        break;
      case "say_delta": {
        if (e.persona && e.persona.id !== voicePersona.current?.id) {
          speaker.current?.flush();
          speakAs(e.persona);
        }
        let msg = openMsg.current;
        if (msg === null) msg = openMsg.current = newMessage(e.text.trimStart());   // a new line never joins the last one
        else { const id = msg; setSaid((s) => s.map((m) => (m.id === id ? { ...m, text: m.text + e.text } : m))); }
        speaker.current?.push(e.text, msg);
        break;
      }
      case "say_done":
        speaker.current?.flush();
        openMsg.current = null;
        break;
      case "done":
        router.push(e.report_url);
        break;
      case "retry":
        answerRef.current = "";
        setHeard(EMPTY_CAPTION);
        setError(e.message);
        setCaptionMsg(null);
        setBusy("");
        break;
      case "error":
        // A late editor save after the coding question closed: nothing for the candidate to do.
        if (e.message && e.message !== "There is no open coding question.") setError(e.message);
        setBusy("");
        break;
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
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
        setHistory(s.turns.filter((t) => t.answer_text)
          .map((t) => ({ q: t.question_text, a: t.answer_text ?? "", asker: t.persona?.name ?? "Interviewer" })));
        if (s.coding && s.coding.problem && (s.coding.stage === "active" || s.coding.stage === "review")) openCoding(s.coding as CodingSnapshot);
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
    return () => { cancelled = true; conn?.close(); speaker.current?.cancel("leave"); };
  }, [ready, id, router, onEvent]);

  // The server skips its caption passes while captions are off.
  useEffect(() => { live?.captions(captionsOn); }, [live, captionsOn]);

  const firstSpoken = useRef(false);
  useEffect(() => {
    if (!turn || firstSpoken.current) return;
    firstSpoken.current = true;
    speakAs(turn.persona);
    sayQuestion(turn.question_text);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [turn]);

  // ── barge-in: start answering by talking over the interviewer ──────────────
  const vad = useRef(new VoiceActivity());
  const liveState = useRef({ speaking, recording: recorder.recording, bargeIn, busy, open: !!live?.open, voice: !typeOpen });
  liveState.current = { speaking, recording: recorder.recording, bargeIn, busy, open: !!live?.open, voice: !typeOpen };
  const startAnswering = useRef<() => void>(() => undefined);
  const { addLevelListener } = media;
  useEffect(() => addLevelListener((level, dtMs) => {
    const st = liveState.current;
    if (st.recording || !st.voice) return;   // the detector is off while recording
    if (!st.speaking) {
      vad.current.calibrate(level, dtMs);
      vad.current.reset();
      return;
    }
    if (st.bargeIn && st.open && !st.busy && vad.current.step(level, dtMs)) {
      speaker.current?.cancel("barge-in");
      live?.interrupt();
      startAnswering.current();
    }
  }), [addLevelListener, live]);

  // ── standard (HTTP) mode ───────────────────────────────────────────────────
  const handleHttpResult = useCallback((answer: string, res: Awaited<ReturnType<typeof api.answerText>>) => {
    if (turn) addExchange(turn.question_text, answer);
    setProgress(res.progress);
    setText("");
    if (res.done || !res.next_turn) router.push(`/sessions/${id}/report`);
    else {
      setTurn(res.next_turn);
      speakAs(res.next_turn.persona);
      sayQuestion(res.next_turn.question_text);
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [turn, id, router]);

  async function sendText() {
    if (!text.trim() || busy) return;
    setError("");
    speaker.current?.cancel("typed answer sent");
    setTypeOpen(false);
    if (live?.open) {
      answerRef.current = text;
      setBusy("sending");
      setCaptionMsg(null);
      live.textAnswer(text, signals());
      return;
    }
    setBusy("sending");
    try { handleHttpResult(text, await api.answerText(id, text, signals())); }
    catch (e) { setError(e instanceof Error ? e.message : "Could not send the answer."); }
    finally { setBusy(""); }
  }

  async function startRecording() {
    speaker.current?.cancel("candidate started answering");
    setCaptionMsg(null);
    setError("");
    setTypeOpen(false);
    setHeard(EMPTY_CAPTION);
    await media.enableAudio();
    recorder.start(live?.open ? (c: Blob) => live.sendAudio(c) : undefined);
  }
  startAnswering.current = () => { void startRecording(); };

  async function toggleRecording() {
    if (!recorder.recording) { await startRecording(); return; }
    recordedSeconds.current = recorder.seconds;
    const { blob, problem } = await recorder.stop();
    if (problem) {                       // too short or nothing recorded: do not send it
      live?.discard();
      setError(problem);
      return;
    }
    setBusy("transcribing");
    setCaptionMsg(null);
    if (live?.open) { live.answerEnd(signals()); return; }
    try {
      const res = await api.answerAudio(id, blob, signals());
      handleHttpResult(res.transcript ?? "(spoken answer)", res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not process the recording.");
    } finally { setBusy(""); }
  }

  async function leave() {
    setConfirmLeave(false);
    setBusy("ending");
    speaker.current?.cancel("leave");
    if (recorder.recording) { await recorder.stop(); live?.discard(); }
    if (live?.open) { live.end(); return; }
    await api.endSession(id).catch(() => undefined);
    router.push(`/sessions/${id}/report`);
  }

  // ── keyboard: M mic, V camera, C captions, T type, Space answer ────────────
  const keys = useRef<(e: KeyboardEvent) => void>(() => undefined);
  keys.current = (e: KeyboardEvent) => {
    if (e.key === "Escape") { setTypeOpen(false); setConfirmLeave(false); return; }
    if (isTyping(e.target) || e.ctrlKey || e.metaKey || e.altKey || confirmLeave) return;
    const k = e.key.toLowerCase();
    if (k === "m") media.setMicOn(!media.micOn);
    else if (k === "v") void media.setCamOn(!media.prefs.camOn);
    else if (k === "c") media.updatePrefs({ captions: !captionsOn });
    else if (k === "t") setTypeOpen((o) => !o);
    else if (e.key === " " && !(e.target instanceof HTMLButtonElement)) {
      e.preventDefault();
      if (!busy || recorder.recording) void toggleRecording();
    }
  };
  useEffect(() => {
    const h = (e: KeyboardEvent) => keys.current(e);
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, []);

  // A long caption scrolls inside its own box and stays on the latest line.
  const captionsBox = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const box = captionsBox.current;
    if (box) box.scrollTop = box.scrollHeight;
  }, [said, captionMsg, heard, turn]);

  const tiles = useMemo(() => {
    const people = state?.interviewers ?? [];
    if (people.length) return people.map((p) => ({ id: p.id, name: p.name, title: p.title }));
    return [{ id: "interviewer", name: SINGLE[state?.round_type ?? "mixed"] ?? "Interviewer", title: "Practice interview" }];
  }, [state]);

  if (!ready) return null;
  if (error && !state) return <main className="stage join"><p className="error">{error}</p></main>;
  if (!state || (!turn && !coding)) return <main className="stage join"><p className="stage-muted">Joining the interview…</p></main>;
  const shownTurn: LiveTurn = turn ?? ({ id: 0, question_text: coding?.problem?.title ?? "", persona: null } as unknown as LiveTurn);

  const shownMsg = captionMsg === null ? undefined : said.find((m) => m.id === captionMsg);
  const saying = shownMsg && !shownMsg.question ? stripMarkdown(shownMsg.text) : "";
  const asking = busy && saying ? speakerPersona : shownTurn.persona ?? null;
  const askerName = asking?.name ?? tiles[0].name;
  const activeId = asking?.id ?? "interviewer";
  const thinking = busy === "thinking" || busy === "sending" || busy === "transcribing";
  const status = busy === "transcribing" ? "Transcribing your answer…"
    : thinking ? "Preparing the next question…" : recorder.recording ? "Recording your answer" : "";
  const lastAnswer = history[history.length - 1]?.a;
  // While you answer, the captions show what the server hears (stable words solid, the rest grey).
  const hearing = (recorder.recording || busy === "transcribing") && !!(heard.stable || heard.tentative);
  const heardTail = captionTail(heard);
  const micProblem = media.micProblem;
  const camStatus = media.camProblem ? media.camProblem.title
    : camera.status === "on" ? "Camera feedback on" : camera.status === "starting" ? "Starting camera feedback…"
    : camera.status === "unavailable" ? "Camera feedback unavailable" : "";

  return (
    <main className="stage call" data-testid="call">
      <header className="call-top">
        <span className="call-title">{state.role_title || "Practice interview"}</span>
        <span className="call-meta">
          <span className="conn" data-state={connection} data-testid="connection"
                title={connection === "live" ? "Replies stream as they are spoken" : "Replies arrive all at once"}>
            {connection === "live" ? "Live" : connection === "standard" ? "Standard mode" : "Connecting…"}
          </span>
          {" "}· {clock(elapsed)} · Question {Math.min(progress.asked, progress.total)} of {progress.total}
        </span>
        <button className="round" onClick={() => setPanelOpen(!panelOpen)} aria-expanded={panelOpen}
                aria-controls="side-panel" aria-label="Questions, notes and options" data-tip="Questions and notes">
          <PanelRight />
        </button>
      </header>

      <div className={`call-body ${panelOpen ? "with-panel" : ""}`}>
        <section className={`call-main ${coding ? "coding" : ""}`} aria-label="Interview">
          <div className={`tiles tiles-${tiles.length} ${coding ? "strip" : ""}`}>
            {tiles.map((t) => (
              <InterviewerTile key={t.id} name={t.name} title={t.title} testId={`tile-${t.id}`}
                               speaking={speaking && (tiles.length === 1 || activeId === t.id)}
                               state={thinking && (tiles.length === 1 || activeId === t.id) ? "thinking…" : ""} />
            ))}
          </div>

          {coding && (
            <CodingPanel coding={coding} receivedAt={codingAt} stage={codingStage} runCases={runCases} runMessage={runMessage}
                         result={codingResult} followup={followup} hintsUsed={hintsUsed}
                         onCode={(c, l) => live?.codingCode(c, l)}
                         onRun={(c, l) => { setRunCases(null); setCodingStage("running"); live?.codingRun(c, l); }}
                         onAsk={(q) => { live?.codingClarify(q); }}
                         onHint={() => { live?.codingHint(); }}
                         onDone={(c, l) => { setCodingStage("submitting"); live?.codingDone(c, l); }} />
          )}
          <div className="captions" aria-live="polite" aria-atomic="false" ref={captionsBox} data-testid="captions">
            {captionsOn && (
              <>
                <p className="caption-speaker" data-testid="speaker">{hearing ? "You" : askerName}</p>
                {hearing ? (
                  <p className="caption-line caption-live" data-testid="live-caption">
                    {heardTail.cut && "… "}
                    <span className="stable" data-testid="caption-stable">{heardTail.stable}</span>
                    {heardTail.stable && heardTail.tentative && " "}
                    <span className="tentative" data-testid="caption-tentative">{heardTail.tentative}</span>
                  </p>
                ) : saying ? (
                  <p className="caption-line" data-testid="saying">{saying}</p>
                ) : (
                  <p className="caption-line" data-testid="question" data-turn={shownTurn.id}>{stripMarkdown(shownTurn.question_text)}</p>
                )}
                {lastAnswer && !busy && <p className="caption-you"><b>You</b>{lastAnswer}</p>}
              </>
            )}
            {(!captionsOn || hearing || saying) && (
              <span data-testid="question" data-turn={shownTurn.id} hidden>{shownTurn.question_text}</span>
            )}
            {voiceProblem && <p className="voice-problem" role="alert" data-testid="voice-problem">{voiceProblem}</p>}
            <p className={`call-status ${error || micProblem ? "warn" : ""}`} data-testid="status" role={error ? "alert" : undefined}>
              {error || (micProblem && !typeOpen ? `${micProblem.title}. ${micProblem.detail}` : status)}
            </p>
          </div>

          <div className="self" data-testid="self-view">
            {cuesOn && (
              <div className="cues" aria-label="Live cues">
                <span>Eye contact {cue.eye == null ? "—" : `${Math.round(cue.eye)}%`}</span>
                <span>Pace {cue.pace == null ? "—" : `${cue.pace} wpm`}</span>
              </div>
            )}
            <div className="tile">
              {cameraOn ? (
                <video ref={(v) => { if (v && v.srcObject !== media.videoStream) v.srcObject = media.videoStream; }}
                       muted playsInline autoPlay aria-label="Your camera" />
              ) : <span className="tile-initial" aria-hidden>You</span>}
              <span className={`self-status ${media.camProblem ? "warn" : ""}`} data-testid="camera-status">{cameraOn ? camStatus : ""}</span>
              <span className="self-label">{media.micOn ? null : <MicOff aria-label="Microphone off" />}You</span>
            </div>
            {media.audioTrack?.label && (
              <p className="mic-name" data-testid="mic-name" title={media.audioTrack.label}>Mic: {media.audioTrack.label}</p>
            )}
          </div>
        </section>

        {panelOpen && (
          <aside className="side-panel" id="side-panel" aria-label="Questions, notes and options">
            <h2>Current question</h2>
            <div className="current-question" data-testid="current-question"><div className="q">{shownTurn.question_text}</div></div>
            <h2>Interviewer said</h2>
            {said.length === 0 ? <p className="stage-muted small">What the interviewer says appears here.</p> : (
              <ol data-testid="said-log">
                {said.map((m) => <li key={m.id}>{stripMarkdown(m.text)}</li>)}
              </ol>
            )}
            <h2>Questions so far</h2>
            {history.length === 0 ? <p className="stage-muted small">Your answers appear here as you go.</p> : (
              <ol>
                {history.map((h, i) => (
                  <li key={i}><details><summary>{h.q}</summary><div className="a">{h.a}</div></details></li>
                ))}
              </ol>
            )}
            <h2><label htmlFor="notes" style={{ margin: 0, fontSize: "inherit", color: "inherit" }}>Notes</label></h2>
            <textarea id="notes" value={notes} onChange={(e) => setNotes(e.target.value)}
                      placeholder="Points to remember. Saved on this device only." />
            <h2>Options</h2>
            <label className="check">
              <input type="checkbox" checked={cuesOn} onChange={(e) => setCuesOn(e.target.checked)} />
              <span>Show live cues (pace, eye contact)</span>
            </label>
            <label className="check">
              <input type="checkbox" checked={bargeIn} onChange={(e) => media.updatePrefs({ bargeIn: e.target.checked })} />
              <span>Start answering by speaking, even while the interviewer is talking</span>
            </label>
            <p className="help">Use headphones, or the interviewer&rsquo;s voice from laptop speakers may trigger it.</p>
            <label className="check">
              <input type="checkbox" checked={voiceOn} onChange={(e) => { if (!e.target.checked) speaker.current?.cancel("voice switched off"); setVoiceOn(e.target.checked); }} />
              <span>Read questions aloud</span>
            </label>
            <button type="button" className="pill pill-plain test-sound" data-testid="test-sound-room"
                    onClick={() => { void speaker.current?.test().then((p) => setVoiceProblem(p)); }}>Test sound</button>
          </aside>
        )}
      </div>

      {typeOpen && (
        <div className="type-sheet" role="dialog" aria-label="Type your answer">
          <textarea value={text} onChange={(e) => setText(e.target.value)} placeholder="Type your answer…" autoFocus
                    onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) void sendText(); }} />
          <div className="row">
            <button className="pill pill-signal" onClick={() => void sendText()} disabled={busy !== "" || !text.trim()}>
              {busy === "sending" || busy === "thinking" ? "Sending…" : "Send answer"}
            </button>
            <span className="stage-muted small kbd-hint">Ctrl + Enter to send</span>
            <span className="spacer" />
            <button className="round" onClick={() => setTypeOpen(false)} aria-label="Close" data-tip="Close (Esc)"><X /></button>
          </div>
        </div>
      )}

      <footer className="call-bar">
        <div className="bar-left">
          <button className={`round ${media.micOn ? "" : "off"}`} onClick={() => media.setMicOn(!media.micOn)}
                  aria-pressed={media.micOn} aria-keyshortcuts="M"
                  aria-label={media.micOn ? "Turn microphone off" : "Turn microphone on"}
                  data-tip={`${media.micOn ? "Mute" : "Unmute"} (M)${media.audioTrack?.label ? ` · ${media.audioTrack.label}` : ""}`}>
            {media.micOn ? <Mic /> : <MicOff />}
          </button>
          <button className={`round ${media.prefs.camOn ? "" : "off"}`} onClick={() => void media.setCamOn(!media.prefs.camOn)}
                  aria-pressed={media.prefs.camOn} aria-keyshortcuts="V" data-testid="camera-toggle"
                  aria-label={media.prefs.camOn ? "Turn camera off" : "Turn camera on"}
                  data-tip={`Camera ${media.prefs.camOn ? "off" : "on"} (V)`}>
            {media.prefs.camOn ? <Video /> : <VideoOff />}
          </button>
          <button className="round" onClick={() => media.updatePrefs({ captions: !captionsOn })} aria-pressed={captionsOn}
                  aria-keyshortcuts="C" aria-label={captionsOn ? "Hide captions" : "Show captions"}
                  data-tip="Captions (C)">
            {captionsOn ? <Captions /> : <CaptionsOff />}
          </button>
          <button className="round" onClick={() => setTypeOpen(!typeOpen)} aria-pressed={typeOpen} aria-keyshortcuts="T"
                  aria-label="Type an answer" data-tip="Type an answer (T)" data-testid="type-toggle">
            <Keyboard />
          </button>
        </div>

        <div className="bar-center">
          {recorder.recording ? (
            <button className="pill pill-recording" onClick={() => void toggleRecording()} aria-keyshortcuts="Space"
                    aria-label={`Stop and send, recording ${clock(recorder.seconds)}`}>
              <span className="rec-dot" aria-hidden /> Answer · {clock(recorder.seconds)} · <Square aria-hidden /> Stop and send
            </button>
          ) : (
            <button className="pill pill-signal" onClick={() => void toggleRecording()} aria-keyshortcuts="Space"
                    disabled={busy !== "" || !media.micOn || !!micProblem} aria-label="Start answering"
                    data-tip="Start answering (Space)">
              <Mic aria-hidden /> {busy === "transcribing" ? "Transcribing…" : thinking ? "Waiting…" : "Answer"}
            </button>
          )}
        </div>

        <div className="bar-right">
          <button className="pill pill-leave" onClick={() => setConfirmLeave(true)} disabled={busy === "ending"}
                  aria-label="Leave the interview">
            <PhoneOff aria-hidden /> Leave
          </button>
        </div>
      </footer>

      {confirmLeave && (
        <div className="dialog-backdrop" onClick={() => setConfirmLeave(false)}>
          <div className="dialog" role="alertdialog" aria-modal="true" aria-labelledby="leave-title"
               onClick={(e) => e.stopPropagation()}>
            <h2 id="leave-title">Leave the interview?</h2>
            <p>Questions you have not answered are skipped. Your answers so far are scored.</p>
            <div className="row">
              <button className="pill pill-plain" onClick={() => setConfirmLeave(false)} autoFocus>Stay</button>
              <button className="pill pill-leave" onClick={() => void leave()}>Leave and see my report</button>
            </div>
          </div>
        </div>
      )}
      <MediaDebug />
    </main>
  );
}
