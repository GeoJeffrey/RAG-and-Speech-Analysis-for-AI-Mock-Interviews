/**
 * Live interview client: the WebSocket protocol of apps/api/app/routers/live.py
 * and a speaker that reads streamed text aloud sentence by sentence, so the
 * interviewer starts talking before the whole reply has arrived.
 */
import { API_URL, CameraSignals, Persona, Turn } from "./api";
import { setDebug } from "./media/debug";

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
  | { type: "done"; report_url: string }
  | { type: "error"; message: string };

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
        if (!settled && (event.type === "turn" || event.type === "done")) {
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
    if (!this.opts.enabled() || typeof window === "undefined" || !("speechSynthesis" in window)) return;
    const u = new SpeechSynthesisUtterance(text);
    u.voice = this.opts.voice?.() ?? defaultVoice();
    u.rate = 0.98;
    this.pending += 1;
    this.opts.onSpeaking?.(true);
    const finished = () => {
      this.pending = Math.max(0, this.pending - 1);
      if (this.pending === 0) this.opts.onSpeaking?.(false);
    };
    u.onend = finished;
    u.onerror = finished;
    window.speechSynthesis.speak(u);   // utterances queue up in order
  }
}

/** Choose a browser voice for each persona: the best match for its hint
 * (names first, then language), and a different voice for each persona
 * while the browser has unused English voices. */
export function pickVoices<V extends { name: string; lang: string }>(personas: Persona[], voices: V[]): Record<string, V | null> {
  const english = voices.filter((v) => v.lang.toLowerCase().startsWith("en"));
  const used = new Set<V>();
  const out: Record<string, V | null> = {};
  for (const p of personas) {
    const names = (p.voice_hint?.names ?? []).map((n) => n.toLowerCase());
    const lang = (p.voice_hint?.lang ?? "").toLowerCase();
    const score = (v: V) => {
      const i = names.findIndex((n) => v.name.toLowerCase().includes(n));
      return (i >= 0 ? 100 - i : 0) + (lang && v.lang.toLowerCase().replace("_", "-") === lang ? 10 : 0);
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
  const voices = window.speechSynthesis.getVoices();
  return voices.find((v) => /en-(IN|GB|US)/.test(v.lang) && /natural|google|aria|neural/i.test(v.name))
    ?? voices.find((v) => v.lang.startsWith("en")) ?? null;
}
