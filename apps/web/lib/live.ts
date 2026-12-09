/**
 * Live interview client: the WebSocket protocol of apps/api/app/routers/live.py
 * and a speaker that reads streamed text aloud sentence by sentence, so the
 * interviewer starts talking before the whole reply has arrived.
 */
import { API_URL, CameraSignals, Persona, Turn } from "./api";
import { setDebug } from "./media/debug";
import type { CaseResult, Language, Problem, RunResult } from "./coding";

export type { Persona };

// ── protocol ─────────────────────────────────────────────────────────────────
export type Signals = CameraSignals;

export type LiveTurn = Turn & { persona?: Persona | null };

export type LiveEvent =
  | { type: "turn"; turn: LiveTurn; progress: { asked: number; total: number } }
  | { type: "status"; stage: "transcribing" | "thinking" }
  | { type: "partial"; stable: string; tentative: string }   // live caption of the answer being spoken
  | { type: "transcript"; text: string }                     // the final transcript (the one that is scored)
  | { type: "say_delta"; text: string; persona?: Persona | null }
  | { type: "say_done" }
  | { type: "retry"; message: string }   // nothing usable heard; same question stays open
  | { type: "coding_open"; coding: CodingSnapshot }          // the problem, the editor and the server clock
  | { type: "coding_run"; result: Omit<RunResult, "cases"> & { cases: CaseResult[] } }   // the examples, run
  | { type: "coding_state"; stage: "running" | "thinking" | "submitting" | "open"; hints_used?: number }
  | { type: "coding_result"; result: CodingResult }           // all tests, after the submit
  | { type: "coding_followup"; question: string }             // the review's one question: answer it
  | { type: "coding_closed" }                                 // back to spoken questions
  | { type: "done"; report_url: string }
  | { type: "error"; message: string };

/** The coding question as the server describes it (services/coding_live.py `snapshot`). */
export interface CodingSnapshot {
  attempt_id: string; stage: string; status: string; problem: Problem | null; language: Language; languages: Language[];
  code: string; limit_s: number; remaining_s: number; deadline_ms: number | null; server_now_ms: number;
  hints_used: number; max_hints: number; sandbox: "docker" | "subprocess"; sandbox_note: string | null;
  persona: string | null;
}
export interface CodingResult {
  passed: number; total: number; run_status: RunResult["status"]; sandbox: string; elapsed_s: number; cases: CaseResult[];
}

/** Seconds left on the server's clock, correcting for the browser clock being off. */
export function codingRemaining(c: Pick<CodingSnapshot, "deadline_ms" | "server_now_ms">, receivedAtMs: number, nowMs = Date.now()): number {
  if (c.deadline_ms == null) return 0;
  const offset = receivedAtMs - c.server_now_ms;   // browser clock minus server clock
  return Math.max(0, Math.round((c.deadline_ms + offset - nowMs) / 1000));
}

export function liveUrl(sessionId: string, apiUrl: string = API_URL): string {
  return `${apiUrl.replace(/^http/, "ws").replace(/\/$/, "")}/sessions/${sessionId}/live`;
}

export class LiveConnection {
  private constructor(private ws: WebSocket) {}

  /** Open the socket, authenticate, and resolve once the first turn (or done)
   * arrives. Rejects if the server cannot be reached or refuses the token. */
  static connect(sessionId: string, token: string, onEvent: (e: LiveEvent) => void,
                 timeoutMs = 8000): Promise<LiveConnection> {
    return new Promise((resolve, reject) => {
      let settled = false;
      const ws = new WebSocket(liveUrl(sessionId));
      ws.binaryType = "arraybuffer";
      const conn = new LiveConnection(ws);
      const fail = (why: string) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        try { ws.close(); } catch { /* already closed */ }
        reject(new Error(why));
      };
      const timer = setTimeout(() => fail("timed out"), timeoutMs);
      setDebug({ socket: "connecting" });
      ws.onopen = () => { setDebug({ socket: "open" }); ws.send(JSON.stringify({ type: "auth", token })); };
      ws.onerror = () => fail("socket error");
      ws.onclose = (e) => {
        setDebug({ socket: `closed (${e.code})` });
        if (!settled) fail(`closed (${e.code})`);
        else onEvent({ type: "error", message: e.code === 1000 ? "" : "The live connection closed." });
      };
      ws.onmessage = (msg) => {
        let event: LiveEvent;
        try { event = JSON.parse(String(msg.data)); } catch { return; }
        if (!settled && (event.type === "turn" || event.type === "done" || event.type === "coding_open" || event.type === "coding_followup")) {
          settled = true;
          clearTimeout(timer);
          resolve(conn);
        }
        onEvent(event);
      };
    });
  }

  get open(): boolean { return this.ws.readyState === WebSocket.OPEN; }
  sendAudio(chunk: Blob) { if (this.open && chunk.size) this.ws.send(chunk); }
  answerEnd(signals: Signals = {}) { this.send({ type: "answer_end", ...signals }); }
  textAnswer(text: string, signals: Signals = {}) { this.send({ type: "text_answer", text, ...signals }); }
  interrupt() { this.send({ type: "interrupt" }); }
  /** Drop audio already streamed for an answer that will not be sent (too short, empty). */
  discard() { this.send({ type: "discard" }); }
  /** Live captions of the candidate on or off; when off the server skips the caption passes. */
  captions(on: boolean) { this.send({ type: "captions", on }); }
  end() { this.send({ type: "end" }); }
  codingCode(code: string, language: Language) { this.send({ type: "coding_code", code, language }); }
  codingRun(code: string, language: Language) { this.send({ type: "coding_run", code, language }); }
  codingClarify(text: string) { this.send({ type: "coding_clarify", text }); }
  codingHint() { this.send({ type: "coding_hint" }); }
  codingDone(code: string, language: Language) { this.send({ type: "coding_done", code, language }); }
  close() { this.ws.onclose = null; this.ws.close(1000); }
  private send(message: object) { if (this.open) this.ws.send(JSON.stringify(message)); }
}

// ── live captions of the answer ──────────────────────────────────────────────
/** What the server has heard so far: `stable` words (two passes agreed; they
 * never change) and `tentative` words (the latest guess, shown in grey). */
export interface LiveCaption { stable: string; tentative: string }
export const EMPTY_CAPTION: LiveCaption = { stable: "", tentative: "" };

/** Apply a partial event. Stable text only grows: an event whose stable text
 * is shorter than what is shown (it arrived late) is ignored, so words that
 * were shown as stable are never taken back. */
export function applyPartial(shown: LiveCaption, e: LiveCaption): LiveCaption {
  if (e.stable.startsWith(shown.stable)) return { stable: e.stable, tentative: e.tentative };
  if (shown.stable.startsWith(e.stable)) return shown;
  return { stable: e.stable, tentative: e.tentative };   // a different answer: start again
}

/** The end of a caption that fits in about `maxChars`, cut at a word, like the
 * last lines of a video call's captions. */
export function captionTail(c: LiveCaption, maxChars = 200): LiveCaption & { cut: boolean } {
  const all = [c.stable, c.tentative].filter(Boolean).join(" ");
  if (all.length <= maxChars) return { ...c, cut: false };
  let start = all.length - maxChars;
  if (all[start - 1] !== " ") {                      // mid-word: start at the next word
    const space = all.indexOf(" ", start);
    start = space >= 0 ? space + 1 : start;
  }
  const stableEnd = c.stable.length;               // position of the stable/tentative boundary in `all`
  return {
    stable: start < stableEnd ? c.stable.slice(start) : "",
    tentative: start <= stableEnd ? c.tentative : all.slice(start),
    cut: true,
  };
}

// ── speaking streamed text ───────────────────────────────────────────────────
/** Split complete sentences off the front of `buffer`. A sentence ends at
 * . ? or ! followed by whitespace, so "3.5" or a half-streamed sentence is
 * kept back until more text arrives (or the stream ends). */
export function takeSentences(buffer: string): { sentences: string[]; rest: string } {
  const sentences: string[] = [];
  const re = /^([\s\S]*?[.!?…]+["”’)]*)\s+/;   // shortest text up to an end mark (… too) followed by whitespace
  let rest = buffer;
  let m: RegExpExecArray | null;
  while ((m = re.exec(rest)) !== null) {
    const s = m[1].trim();
    if (s) sentences.push(s);
    rest = rest.slice(m[0].length);
  }
  return { sentences, rest };
}

export interface SpeakerOptions {
  enabled: () => boolean;
  voice?: () => SpeechSynthesisVoice | null;
  onSpeaking?: (speaking: boolean) => void;
  /** Called with a plain-language problem when the browser cannot speak, and with null when it can. */
  onProblem?: (message: string | null) => void;
}

/** How long a spoken sentence may take to start before the voice is treated as broken. */
export const START_TIMEOUT_MS = 3000;

export function speechProblemText(code: string): string {
  switch (code) {
    case "not-allowed": return "The browser blocked the interviewer's voice. Click anywhere on the page, then use Test sound.";
    case "synthesis-unavailable": case "synthesis-failed": return "The browser's speech engine failed. Try another voice in your system settings, or read the captions.";
    case "voice-unavailable": return "The chosen voice is not available, so the default voice is used.";
    case "network": return "A network voice could not load, so a built-in voice is used.";
    case "no-start": return "The interviewer's voice did not start. Check the volume and the speaker, then use Test sound.";
    case "unsupported": return "This browser cannot speak the interviewer's voice. Read the captions instead.";
    default: return `The interviewer's voice failed (${code}). Read the captions, or use Test sound.`;
  }
}

export class SentenceSpeaker {
  private buffer = "";
  private pending = 0;

  constructor(private opts: SpeakerOptions) {}

  /** Add streamed text; complete sentences are spoken at once. */
  push(delta: string) {
    this.buffer += delta;
    const { sentences, rest } = takeSentences(this.buffer);
    this.buffer = rest;
    sentences.forEach((s) => this.speak(s));
  }

  /** The stream ended: speak whatever is left. */
  flush() {
    const rest = this.buffer.trim();
    this.buffer = "";
    if (rest) this.speak(rest);
  }

  /** Speak a whole text (e.g. the first question, which is not streamed). */
  say(text: string) { this.push(text + " "); this.flush(); }

  cancel() {
    this.buffer = "";
    this.pending = 0;
    if (typeof window !== "undefined" && "speechSynthesis" in window) window.speechSynthesis.cancel();
    this.opts.onSpeaking?.(false);
  }

  get speaking(): boolean { return this.pending > 0; }

  private speak(text: string) {
    if (!this.opts.enabled() || typeof window === "undefined") return;
    if (!("speechSynthesis" in window)) { this.opts.onProblem?.(speechProblemText("unsupported")); return; }
    this.utter(text, this.opts.voice?.() ?? defaultVoice(), false);
  }

  /** One sentence. A voice that errors or never starts (a network "Google" voice offline, a blocked
   * engine) is retried once with the browser's default voice, and the problem is shown, not hidden. */
  private utter(text: string, voice: SpeechSynthesisVoice | null, retried: boolean) {
    const synth = window.speechSynthesis;
    const u = new SpeechSynthesisUtterance(text);
    if (voice) u.voice = voice;
    u.rate = 0.98;
    this.pending += 1;
    this.opts.onSpeaking?.(true);
    let settled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const finished = () => {
      if (settled) return;
      settled = true;
      if (timer) clearTimeout(timer);
      this.pending = Math.max(0, this.pending - 1);
      if (this.pending === 0) this.opts.onSpeaking?.(false);
    };
    const fail = (code: string) => {
      const wasSettled = settled;
      finished();
      if (wasSettled) return;
      this.opts.onProblem?.(speechProblemText(code));
      if (!retried && voice) { synth.cancel(); this.utter(text, null, true); }
    };
    u.onstart = () => { if (timer) clearTimeout(timer); this.opts.onProblem?.(null); };
    u.onend = finished;
    u.onerror = (e) => {
      if (e.error === "canceled" || e.error === "interrupted") { finished(); return; }   // our own cancel(), e.g. barge-in
      fail(e.error || "unknown");
    };
    timer = setTimeout(() => fail("no-start"), START_TIMEOUT_MS);
    if (synth.paused) synth.resume();   // Chrome can be left paused
    synth.speak(u);   // utterances queue up in order
  }

  /** The join screen's "Test sound": the same voice the interviewer will use. Resolves with a problem text, or null. */
  test(text = "Hello, I'm your interviewer. If you can hear me, the sound works."): Promise<string | null> {
    return new Promise((resolve) => {
      if (typeof window === "undefined" || !("speechSynthesis" in window)) { resolve(speechProblemText("unsupported")); return; }
      const synth = window.speechSynthesis;
      synth.cancel();
      const attempt = (voice: SpeechSynthesisVoice | null, retried: boolean) => {
        const u = new SpeechSynthesisUtterance(text);
        if (voice) u.voice = voice;
        let timer: ReturnType<typeof setTimeout> | undefined;
        const fail = (code: string) => {
          if (timer) clearTimeout(timer);
          if (!retried && voice) { synth.cancel(); attempt(null, true); } else resolve(speechProblemText(code));
        };
        u.onstart = () => { if (timer) clearTimeout(timer); };
        u.onend = () => resolve(null);
        u.onerror = (e) => (e.error === "canceled" || e.error === "interrupted" ? resolve(null) : fail(e.error || "unknown"));
        timer = setTimeout(() => fail("no-start"), START_TIMEOUT_MS);
        if (synth.paused) synth.resume();
        synth.speak(u);
      };
      attempt(this.opts.voice?.() ?? defaultVoice(), false);
    });
  }
}

/** Choose a browser voice for each persona: the best match for its hint
 * (names first, then language), and a different voice for each persona
 * while the browser has unused English voices. */
export function pickVoices<V extends { name: string; lang: string; localService?: boolean }>(personas: Persona[], voices: V[]): Record<string, V | null> {
  const english = voices.filter((v) => v.lang.toLowerCase().startsWith("en"));
  const used = new Set<V>();
  const out: Record<string, V | null> = {};
  for (const p of personas) {
    const names = (p.voice_hint?.names ?? []).map((n) => n.toLowerCase());
    const lang = (p.voice_hint?.lang ?? "").toLowerCase();
    const score = (v: V) => {
      const i = names.findIndex((n) => v.name.toLowerCase().includes(n));
      return (v.localService === false ? 0 : 150) + (i >= 0 ? 100 - i : 0) + (lang && v.lang.toLowerCase().replace("_", "-") === lang ? 10 : 0);
    };
    const pool = english.filter((v) => !used.has(v));
    const ranked = [...(pool.length ? pool : english)].sort((a, b) => score(b) - score(a));
    out[p.id] = ranked[0] ?? null;
    if (ranked[0]) used.add(ranked[0]);
  }
  return out;
}

export function defaultVoice(): SpeechSynthesisVoice | null {
  if (typeof window === "undefined" || !("speechSynthesis" in window)) return null;
  return bestVoice(window.speechSynthesis.getVoices());
}

/** A voice that works without the network first: "Google ..." voices stream from a server and fail
 * silently when it is unreachable. Within each group, Indian/British/US English and natural voices first. */
export function bestVoice<V extends { name: string; lang: string; localService?: boolean }>(voices: V[]): V | null {
  const english = voices.filter((v) => v.lang.toLowerCase().replace("_", "-").startsWith("en"));
  const rank = (v: V) =>
    (v.localService === false ? 0 : 100) +
    (/en-(in|gb|us)/i.test(v.lang.replace("_", "-")) ? 10 : 0) +
    (/natural|aria|neural|zira|david|mark/i.test(v.name) ? 5 : 0);
  return [...english].sort((a, b) => rank(b) - rank(a))[0] ?? null;
}
