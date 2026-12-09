"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import dynamic from "next/dynamic";
import { useParams } from "next/navigation";
import { Play, Send, Timer } from "lucide-react";
import { useRequireAuth } from "@/components/Nav";
import { Attempt, CaseResult, clock, coding, CodingConfig, Language, RunResult, runSummary, show } from "@/lib/coding";

const CodeEditor = dynamic(() => import("@/components/CodeEditor"), { ssr: false });

function Cases({ cases, language }: { cases: CaseResult[]; language: Language }) {
  return (
    <ol className="cases" aria-label="Test results">
      {cases.map((c) => (
        <li key={c.i} className={c.ok ? "case ok" : "case fail"}>
          <strong>{c.hidden ? `Hidden test ${c.i + 1}` : `Example ${c.i + 1}`}: {c.ok ? "passed" : "failed"}</strong>
          {c.ms != null && <span className="muted small">, {c.ms.toFixed(1)} ms</span>}
          {!c.hidden && c.args && (
            <pre className="small">
              {`Input:    ${c.args.map((a) => show(a, language)).join(", ")}\nExpected: ${show(c.expected, language)}`}
              {c.error ? `\nError:    ${c.error}` : `\nGot:      ${show(c.got ?? null, language)}`}
              {c.stdout ? `\nPrinted:  ${c.stdout}` : ""}
            </pre>
          )}
          {c.hidden && !c.ok && c.error && <p className="small muted">{c.error}</p>}
        </li>
      ))}
    </ol>
  );
}

export default function CodingPage() {
  const ready = useRequireAuth();
  const { id } = useParams<{ id: string }>();
  const [attempt, setAttempt] = useState<Attempt | null>(null);
  const [config, setConfig] = useState<CodingConfig | null>(null);
  const [language, setLanguage] = useState<Language>("python");
  const [code, setCode] = useState("");
  const [run, setRun] = useState<RunResult | null>(null);
  const [busy, setBusy] = useState<"" | "run" | "submit">("");
  const [error, setError] = useState("");
  const [now, setNow] = useState(Date.now());
  const started = useRef(Date.now());

  const load = useCallback(async () => {
    const a = await coding.get(id);
    setAttempt(a);
    return a;
  }, [id]);

  useEffect(() => {
    if (!ready) return;
    coding.config().then(setConfig);
    load().then((a) => {
      setLanguage(a.language);
      setCode(a.code ?? a.problem.starter[a.language]);
    }).catch((e) => setError(e.message));
  }, [ready, load]);

  useEffect(() => {   // the timer
    if (attempt?.status !== "open") return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [attempt?.status]);

  useEffect(() => {   // wait for the AI review
    if (attempt?.status !== "reviewing") return;
    const t = setInterval(() => load().catch(() => undefined), 2000);
    return () => clearInterval(t);
  }, [attempt?.status, load]);

  if (!ready) return null;
  if (!attempt) {
    return (
      <main className="page">
        {error ? (
          <div className="failure" role="alert">
            <h1>This coding problem could not be opened</h1>
            <p>{error}</p>
            <p>The coding round needs <code>CODING_ROUND=1</code> in the app&rsquo;s <code>.env</code>. <Link href="/sessions/new">Back to setup</Link></p>
          </div>
        ) : <p className="loading">Loading the problem…</p>}
      </main>
    );
  }
  const p = attempt.problem;
  const open = attempt.status === "open";
  const left = p.minutes * 60 - (now - started.current) / 1000;

  function switchLanguage(next: Language) {
    if (next === language) return;
    const untouched = code.trim() === p.starter[language].trim();
    if (!untouched && !window.confirm("Switch language? Your code will be replaced by the starter code.")) return;
    setLanguage(next);
    setCode(p.starter[next]);
    setRun(null);
  }

  async function doRun() {
    setBusy("run"); setError("");
    try { setRun(await coding.run(id, language, code)); }
    catch (e) { setError(e instanceof Error ? e.message : "Could not run the code."); }
    finally { setBusy(""); }
  }

  async function doSubmit() {
    if (!window.confirm("Submit your solution? It is run on every hidden test and you cannot change it afterwards.")) return;
    setBusy("submit"); setError("");
    try { setAttempt(await coding.submit(id, language, code, Math.round((Date.now() - started.current) / 1000))); }
    catch (e) { setError(e instanceof Error ? e.message : "Could not submit."); }
    finally { setBusy(""); }
  }

  return (
    <main className="page-wide coding">
      <div className="row coding-head">
        <h1 style={{ margin: 0 }}>{p.title}</h1>
        <span className="tag">{p.difficulty[0].toUpperCase() + p.difficulty.slice(1)}</span>
        <span className="tag">{p.topic}</span>
        <span className="spacer" />
        {open && (
          <span className={left < 0 ? "timer over" : "timer"} role="timer" aria-label="Time left">
            <Timer aria-hidden /> {clock(left)}
          </span>
        )}
      </div>
      {config?.sandbox_note && <div className="notice" role="note"><strong>Local sandbox</strong><p>{config.sandbox_note}</p></div>}

      <div className="coding-grid">
        <section aria-labelledby="statement-title">
          <h2 id="statement-title" className="visually-hidden">Problem</h2>
          {/* The YAML wraps lines at about 100 characters; join them, keep blank lines as paragraph breaks. */}
          <p className="statement">{p.statement.trim().replace(/(?<!\n)\n(?!\n)/g, " ").split(/(`[^`]+`)/).map((part, i) =>
            part.startsWith("`") && part.endsWith("`") ? <code key={i}>{part.slice(1, -1)}</code> : part)}</p>
          {p.examples.map((ex, i) => (
            <div key={i} className="example">
              <strong>Example {i + 1}</strong>
              <pre>{`${p.function[language]}(${ex.args.map((a) => show(a, language)).join(", ")})\n→ ${show(ex.expected, language)}`}</pre>
              {ex.explanation && <p className="muted">{ex.explanation}</p>}
            </div>
          ))}
          <p className="help">Your code is also checked on {p.hidden_tests} hidden tests when you submit. Each run gets 5 seconds and 128 MB.</p>
        </section>

        <section aria-label="Your solution">
          <div className="row">
            <label htmlFor="lang" style={{ margin: 0 }}>Language</label>
            <select id="lang" value={language} disabled={!open} onChange={(e) => switchLanguage(e.target.value as Language)} style={{ width: "auto" }}>
              <option value="python">Python</option>
              <option value="javascript">JavaScript</option>
            </select>
            <span className="spacer" />
            {open && <button className="btn btn-quiet small" onClick={() => setCode(p.starter[language])}>Reset</button>}
          </div>
          {open ? (
            <CodeEditor value={code} language={language} onChange={setCode} label={`Your ${language} solution`} />
          ) : (
            <pre className="code-final">{attempt.code}</pre>
          )}
          {open && (
            <div className="form-actions">
              <button className="btn" onClick={doRun} disabled={!!busy}><Play aria-hidden /> {busy === "run" ? "Running…" : "Run examples"}</button>
              <button className="btn btn-primary" onClick={doSubmit} disabled={!!busy}><Send aria-hidden /> {busy === "submit" ? "Running every test…" : "Submit"}</button>
            </div>
          )}
          {error && <p className="error">{error}</p>}
        </section>
      </div>

      {open && run && (
        <section className="result" aria-live="polite" aria-label="Run result">
          <h2>{runSummary(run)}</h2>
          <Cases cases={run.cases} language={language} />
        </section>
      )}

      {!open && (
        <section className="result" aria-live="polite" aria-label="Result">
          <h2>{runSummary({ status: attempt.run_status ?? "error", passed: attempt.tests_passed ?? 0,
            total: attempt.tests_total ?? 0, message: attempt.message ?? "" })}</h2>
          {attempt.elapsed_s != null && <p className="muted small">Time taken {clock(attempt.elapsed_s)}, run in {attempt.sandbox === "docker" ? "a Docker sandbox" : "a local sandbox"}.</p>}
          {attempt.cases && <Cases cases={attempt.cases} language={attempt.language} />}

          <h2>Interviewer feedback</h2>
          {attempt.status === "reviewing" && <p className="muted">The interviewer is reading your code…</p>}
          {attempt.status === "review_failed" && <p className="muted">The feedback could not be written this time. Your test result above still counts.</p>}
          {attempt.review && (
            <dl className="review">
              <dt>Approach</dt><dd>{attempt.review.approach}</dd>
              <dt>Time</dt><dd>{attempt.review.time_complexity}</dd>
              <dt>Space</dt><dd>{attempt.review.space_complexity}</dd>
              <dt>Edge cases</dt><dd><ul>{attempt.review.edge_cases.map((e, i) => <li key={i}>{e}</li>)}</ul></dd>
              <dt>Follow-up</dt><dd className="voice">{attempt.review.follow_up}</dd>
            </dl>
          )}
          {attempt.scores && (
            <>
              <h2>Coding score</h2>
              <ul className="rubric-bars">
                {(["correctness", "approach", "complexity", "clarity"] as const).map((k) => {
                  const v = attempt.scores?.[k];
                  return (
                    <li key={k}>
                      <span className="rubric-name">{k[0].toUpperCase() + k.slice(1)}</span>
                      <span className="rubric-track" aria-hidden><span style={{ width: `${((v ?? 0) / 5) * 100}%` }} /></span>
                      <span className="rubric-value num">{v != null ? `${v} / 5` : "—"}</span>
                    </li>
                  );
                })}
              </ul>
              <p className="help">Overall {attempt.scores.overall ?? "—"} / 5. Correctness comes from the tests; the rest from the interviewer model. Kept apart from your interview scores.</p>
            </>
          )}
          <div className="form-actions"><Link className="btn" href="/sessions/new">Back to setup</Link></div>
        </section>
      )}
    </main>
  );
}
