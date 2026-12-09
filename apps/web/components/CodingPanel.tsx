"use client";
/** The coding question inside the interview: the statement, two examples, the editor, Run and the countdown.
 * The interviewer's voice and captions stay on the call screen around it. The clock is the server's. */
import { useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { CaseResult, Language } from "@/lib/coding";
import { CodingResult, CodingSnapshot, codingRemaining } from "@/lib/live";

const CodeEditor = dynamic(() => import("./CodeEditor"), { ssr: false, loading: () => <div className="code-editor" /> });

const clock = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

export interface CodingPanelProps {
  coding: CodingSnapshot;
  receivedAt: number;                       // browser time the snapshot arrived
  stage: "open" | "running" | "thinking" | "submitting" | "review";
  runCases: CaseResult[] | null; runMessage: string; result: CodingResult | null; followup: string;
  hintsUsed: number;
  onCode: (code: string, language: Language) => void;      // debounced autosave
  onRun: (code: string, language: Language) => void;
  onAsk: (text: string) => void;
  onHint: () => void;
  onDone: (code: string, language: Language) => void;
}

const show = (v: unknown) => JSON.stringify(v);

export default function CodingPanel(p: CodingPanelProps) {
  const { coding } = p;
  const [code, setCode] = useState(coding.code);
  const [language, setLanguage] = useState<Language>(coding.language);
  const [ask, setAsk] = useState("");
  const [left, setLeft] = useState(() => codingRemaining(coding, p.receivedAt));
  const latest = useRef({ code, language });
  latest.current = { code, language };
  const locked = p.stage === "submitting" || p.stage === "review";

  useEffect(() => {
    const t = setInterval(() => setLeft(codingRemaining(coding, p.receivedAt)), 500);
    return () => clearInterval(t);
  }, [coding, p.receivedAt]);

  // Autosave: shortly after typing stops, when the tab is hidden, and when leaving.
  useEffect(() => {
    if (locked) return;
    const t = setTimeout(() => p.onCode(code, language), 1200);
    return () => clearTimeout(t);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [code, language, locked]);
  useEffect(() => {
    const save = () => p.onCode(latest.current.code, latest.current.language);
    const hidden = () => { if (document.visibilityState === "hidden") save(); };
    window.addEventListener("pagehide", save);
    document.addEventListener("visibilitychange", hidden);
    return () => { window.removeEventListener("pagehide", save); document.removeEventListener("visibilitychange", hidden); save(); };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const problem = coding.problem;
  if (!problem) return null;
  const changeLanguage = (l: Language) => {
    if (l === language) return;
    if (code.trim() === (problem.starter[language] ?? "").trim() || window.confirm("Switch language? Your code in this editor will be replaced by the starter code.")) {
      setLanguage(l);
      setCode(problem.starter[l]);
    }
  };
  const urgent = left <= 120;

  return (
    <section className="coding-panel" aria-label="Coding question" data-testid="coding-panel" data-stage={p.stage}>
      <div className="coding-statement">
        <h2>{problem.title}</h2>
        <p className="coding-meta">{problem.difficulty}</p>
        <div className="coding-text" data-testid="coding-statement">{problem.statement}</div>
        <h3>Examples</h3>
        <ul className="coding-examples">
          {problem.examples.slice(0, 2).map((ex, i) => (
            <li key={i}><code>{problem.function[language]}({ex.args.map(show).join(", ")})</code> returns <code>{show(ex.expected)}</code>
              {ex.explanation && <span className="stage-muted"> — {ex.explanation}</span>}</li>
          ))}
        </ul>
        {coding.sandbox_note && <p className="coding-note" data-testid="coding-sandbox">{coding.sandbox_note}</p>}
        {!coding.sandbox_note && <p className="coding-note" data-testid="coding-sandbox">Your code runs in a throwaway Docker container (no network, 128 MB, 5 s).</p>}
      </div>

      <div className="coding-work">
        <div className="coding-bar">
          <span className={`coding-clock ${urgent ? "urgent" : ""}`} data-testid="coding-clock" role="timer"
                aria-label={`Time left ${clock(left)}`}>{clock(left)}</span>
          <label className="coding-lang">Language
            <select value={language} disabled={locked} onChange={(e) => changeLanguage(e.target.value as Language)}
                    data-testid="coding-language">
              {coding.languages.map((l) => <option key={l} value={l}>{l === "python" ? "Python" : "JavaScript"}</option>)}
            </select>
          </label>
          <span className="spacer" />
          <button type="button" className="pill pill-plain" disabled={locked || p.stage === "running"}
                  onClick={() => p.onRun(code, language)} data-testid="coding-run">{p.stage === "running" ? "Running…" : "Run examples"}</button>
          <button type="button" className="pill pill-signal" disabled={locked} data-testid="coding-done"
                  onClick={() => p.onDone(code, language)}>I&rsquo;m done</button>
        </div>
        <CodeEditor value={code} language={language} onChange={setCode} label="Your solution" />
        <div className="coding-help">
          <form onSubmit={(e) => { e.preventDefault(); if (ask.trim()) { p.onAsk(ask.trim()); setAsk(""); } }}>
            <input value={ask} onChange={(e) => setAsk(e.target.value)} disabled={locked} placeholder="Ask the interviewer about the problem"
                   aria-label="Ask the interviewer about the problem" data-testid="coding-ask" />
            <button type="submit" className="pill pill-plain" disabled={locked || !ask.trim()}>Ask</button>
          </form>
          <button type="button" className="pill pill-plain" onClick={p.onHint} disabled={locked || p.hintsUsed >= coding.max_hints}
                  data-testid="coding-hint">Hint ({p.hintsUsed} of {coding.max_hints} used)</button>
        </div>
        <div className="coding-results" aria-live="polite" data-testid="coding-results">
          {p.stage === "submitting" && <p>Running every test…</p>}
          {p.result ? (
            <p data-testid="coding-final"><b>{p.result.passed} of {p.result.total} tests pass.</b> Run in {p.result.sandbox}.</p>
          ) : p.runCases ? (
            <>
              <p><b>{p.runCases.filter((c) => c.ok).length} of {p.runCases.length} examples pass.</b> {p.runMessage}</p>
              <ul>{p.runCases.map((c) => (
                <li key={c.i} data-ok={c.ok}>{c.ok ? "Passed" : "Failed"}: {c.error ? c.error : c.ok ? "" : `got ${show(c.got)}, expected ${show(c.expected)}`}</li>
              ))}</ul>
            </>
          ) : null}
          {p.followup && <p className="coding-followup" data-testid="coding-followup">Answer out loud (or type it): {p.followup}</p>}
        </div>
      </div>
    </section>
  );
}
