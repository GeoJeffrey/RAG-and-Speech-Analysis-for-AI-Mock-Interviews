"use client";
import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Upload } from "lucide-react";
import { useRequireAuth } from "@/components/Nav";
import { api, ApiError, DocumentInfo, RoundType, skillLabel } from "@/lib/api";
import { coding, CodingConfig, Problem } from "@/lib/coding";

const ROUNDS: { value: RoundType; label: string; hint: string }[] = [
  { value: "mixed", label: "Mixed", hint: "Technical and behavioural questions, like most first rounds." },
  { value: "technical", label: "Technical", hint: "Only the skills the job asks for." },
  { value: "hr", label: "HR", hint: "Behavioural and situational questions." },
  { value: "stress", label: "Stress", hint: "A tougher interviewer who pushes back on your answers." },
  { value: "panel", label: "Panel", hint: "Two interviewers: Priya Shah, a technical lead, and Arjun Mehta from HR." },
];

function DocPicker({ kind, docs, selected, onSelect, onAdded }: {
  kind: "resume" | "jd";
  docs: DocumentInfo[];
  selected: string;
  onSelect: (id: string) => void;
  onAdded: (d: DocumentInfo) => void;
}) {
  const [pasting, setPasting] = useState(false);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const title = kind === "resume" ? "Your resume" : "The job description";
  const mine = docs.filter((d) => d.kind === kind);
  const doc = docs.find((d) => d.id === selected);

  async function add(fn: () => Promise<DocumentInfo>) {
    setBusy(true);
    setError("");
    try {
      const d = await fn();
      onAdded(d);
      onSelect(d.id);
      setPasting(false);
      setText("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "The file could not be added. Try a PDF or Word file, or paste the text.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="doc" data-testid={`doc-picker-${kind}`} data-status={doc?.status ?? "none"} aria-labelledby={`${kind}-title`}>
      <h2 id={`${kind}-title`}>{title}</h2>
      <p className="muted small" style={{ margin: 0 }}>
        {kind === "resume" ? "Questions refer to your projects and experience." : "Questions focus on the skills this job asks for."}
      </p>
      {mine.length > 0 && (
        <>
          <label htmlFor={`${kind}-select`}>Use one you added before</label>
          <select id={`${kind}-select`} value={selected} onChange={(e) => onSelect(e.target.value)}>
            <option value="">Choose…</option>
            {mine.map((d) => (
              <option key={d.id} value={d.id} disabled={d.status === "failed"}>
                {d.filename} {d.status === "pending" ? "(reading…)" : d.status === "failed" ? "(could not be read)" : ""}
              </option>
            ))}
          </select>
        </>
      )}
      <div className="actions">
        <label className="btn" style={{ margin: 0 }}>
          <Upload aria-hidden /> Upload PDF or Word file
          <input type="file" accept=".pdf,.docx,.txt,.md" hidden disabled={busy}
                 onChange={(e) => { const f = e.target.files?.[0]; if (f) add(() => api.uploadDocument(kind, f)); }} />
        </label>
        <button type="button" className="btn" onClick={() => setPasting(!pasting)} aria-expanded={pasting}>Paste text</button>
      </div>
      {pasting && (
        <>
          <textarea value={text} onChange={(e) => setText(e.target.value)} aria-label={`${title}, pasted`}
                    placeholder={kind === "jd" ? "Paste the job description…" : "Paste your resume…"} />
          <div className="actions">
            <button type="button" className="btn btn-primary" disabled={busy || text.trim().length < 30}
                    onClick={() => add(() => api.pasteDocument(kind, text, kind === "jd" ? "Pasted job description" : "Pasted resume"))}>
              Save
            </button>
            <span className="help">At least a few lines.</span>
          </div>
        </>
      )}
      {error && <p className="error">{error}</p>}
      {doc && (
        <p className="status" aria-live="polite">
          {doc.status === "pending" && "Reading the document…"}
          {doc.status === "failed" && <span className="error">{doc.error}</span>}
          {doc.status === "ready" && `Using “${doc.filename}”: ${(doc.skills ?? []).length} skills found.`}
        </p>
      )}
    </section>
  );
}

export default function NewSession() {
  const ready = useRequireAuth();
  const router = useRouter();
  const [step, setStep] = useState<1 | 2>(1);
  const [docs, setDocs] = useState<DocumentInfo[]>([]);
  const [resumeId, setResumeId] = useState("");
  const [jdId, setJdId] = useState("");
  const [role, setRole] = useState("");
  const [round, setRound] = useState<RoundType | "coding">("mixed");
  const [codingCfg, setCodingCfg] = useState<CodingConfig | null>(null);   // null: the coding round is switched off
  const [difficulty, setDifficulty] = useState<Problem["difficulty"]>("easy");
  const [count, setCount] = useState(6);
  const [studyOn, setStudyOn] = useState(false);              // study mode: the coding question never appears
  const [includeCoding, setIncludeCoding] = useState(true);
  const [codingLang, setCodingLang] = useState<"python" | "javascript">("python");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    const list = await api.documents();
    setDocs(list);
    return list;
  }, []);

  // Research study: participants agree to the consent text before their first interview.
  const toConsent = useCallback(() => router.replace("/consent?next=/sessions/new"), [router]);
  useEffect(() => {
    if (!ready) return;
    api.study().then((s) => { setStudyOn(!!s.enabled); if (s.enabled && !s.consented) toConsent(); }).catch(() => undefined);
  }, [ready, toConsent]);

  useEffect(() => {
    if (!ready) return;
    coding.config().then(setCodingCfg);
  }, [ready]);

  useEffect(() => {
    if (!ready) return;
    load().then((list) => {
      setResumeId((cur) => cur || list.find((d) => d.kind === "resume" && d.status === "ready")?.id || "");
      setJdId((cur) => cur || list.find((d) => d.kind === "jd" && d.status === "ready")?.id || "");
    }).catch((e) => setError(e.message));
  }, [ready, load]);

  useEffect(() => {   // poll while a document is still being read
    if (!docs.some((d) => d.status === "pending")) return;
    const t = setInterval(() => load().catch(() => undefined), 2000);
    return () => clearInterval(t);
  }, [docs, load]);

  const resume = docs.find((d) => d.id === resumeId);
  const jd = docs.find((d) => d.id === jdId);
  const bothReady = resume?.status === "ready" && jd?.status === "ready";
  const required = (jd?.skills ?? []).filter((s) => s.weight >= 0.5);
  const shown = new Set((resume?.skills ?? []).map((s) => s.id));
  const matched = required.filter((s) => shown.has(s.id));
  const missing = required.filter((s) => !shown.has(s.id));

  async function start() {
    setBusy(true);
    setError("");
    if (round === "coding") {
      try {
        const a = await coding.start(difficulty);
        router.push(`/coding/${a.id}`);
      } catch (e) {
        setError(e instanceof Error ? e.message : "Could not start the coding round.");
        setBusy(false);
      }
      return;
    }
    try {
      const s = await api.startSession({ resume_id: resumeId, jd_id: jdId, role_title: role, round_type: round, max_questions: count,
        include_coding: withCoding, coding_language: codingLang });
      router.push(`/sessions/${s.session_id}/join`);
    } catch (e) {
      if (e instanceof ApiError && e.status === 403 && e.message === "consent_required") { toConsent(); return; }
      setError(e instanceof Error ? e.message : "Could not start the interview.");
      setBusy(false);
    }
  }

  if (!ready) return null;
  // A coding question can join technical, mixed and panel rounds (not in a research study, not when switched off).
  const canCode = !!codingCfg && !studyOn && (round === "technical" || round === "mixed" || round === "panel");
  const withCoding = canCode && includeCoding;
  return (
    <main className="page page-setup">
      <h1>New interview</h1>
      <ol className="steps" aria-label="Steps">
        <li aria-current={step === 1 ? "step" : undefined}><span className="step-n" aria-hidden>1</span>Your documents</li>
        <li aria-current={step === 2 ? "step" : undefined}><span className="step-n" aria-hidden>2</span>The round</li>
      </ol>

      {step === 1 ? (
        <>
          <p className="sub">The interviewer writes each question from these two. A PDF or Word file works, or paste the text.</p>
          <div className="docs">
            <DocPicker kind="resume" docs={docs} selected={resumeId} onSelect={setResumeId} onAdded={(d) => setDocs((x) => [d, ...x])} />
            <DocPicker kind="jd" docs={docs} selected={jdId} onSelect={setJdId} onAdded={(d) => setDocs((x) => [d, ...x])} />
          </div>
          {bothReady && required.length > 0 && (
            <section className="match" aria-labelledby="match-title">
              <h2 id="match-title">How your resume matches the job</h2>
              <div className="match-cols">
                <div>
                  <h3>On your resume ({matched.length})</h3>
                  {matched.length ? <ul className="skill-tape matched">{matched.map((s) => <li key={s.id}>{skillLabel(s.id)}</li>)}</ul>
                    : <p className="muted small">None of the required skills yet.</p>}
                </div>
                <div>
                  <h3>Missing from your resume ({missing.length})</h3>
                  {missing.length ? <ul className="skill-tape missing">{missing.map((s) => <li key={s.id}>{skillLabel(s.id)}</li>)}</ul>
                    : <p className="muted small">Nothing: your resume covers every required skill.</p>}
                </div>
              </div>
              {missing.length > 0 && <p className="help">Expect questions on the missing ones: they are what the interviewer knows least about.</p>}
            </section>
          )}
          {error && <p className="error">{error}</p>}
          <div className="form-actions">
            <button className="btn btn-primary" onClick={() => setStep(2)} disabled={!bothReady}>Continue</button>
            {!bothReady && <span className="help">Add your resume and the job description to continue.</span>}
            {codingCfg && (
              <button className="btn btn-quiet" onClick={() => { setRound("coding"); setStep(2); }}>
                Or practise a coding problem (no documents needed)
              </button>
            )}
          </div>
        </>
      ) : (
        <>
          <p className="sub">Pick how the interview runs. Every round is spoken; you can type an answer at any point.</p>
          <label htmlFor="role">Role title</label>
          <input id="role" value={role} onChange={(e) => setRole(e.target.value)} placeholder="For example: Backend engineer (fresher)" />
          <label htmlFor="count">Number of questions</label>
          <select id="count" value={count} onChange={(e) => setCount(Number(e.target.value))}>
            {[4, 6, 8, 10].map((n) => <option key={n} value={n}>{n} questions, about {n * 2} minutes</option>)}
          </select>
          <fieldset style={{ marginTop: 24 }}>
            <legend>Round</legend>
            <div className="rounds">
              {ROUNDS.map((r) => (
                <label key={r.value} className="round-option">
                  <input type="radio" name="round" value={r.value} checked={round === r.value} onChange={() => setRound(r.value)} />
                  <span><strong>{r.label}</strong><span>{r.hint}</span></span>
                </label>
              ))}
              {codingCfg && (
                <label className="round-option">
                  <input type="radio" name="round" value="coding" checked={round === "coding"} onChange={() => setRound("coding")} />
                  <span><strong>Coding</strong><span>One problem in Python or JavaScript: run it on tests, then get feedback.</span></span>
                </label>
              )}
            </div>
          </fieldset>
          {canCode && (
            <div className="coding-option" data-testid="coding-option">
              <label className="check">
                <input type="checkbox" checked={includeCoding} onChange={(e) => setIncludeCoding(e.target.checked)}
                       data-testid="include-coding" />
                <span>Include a coding question</span>
              </label>
              <p className="help">The interviewer puts one short problem on the screen part-way through (15 to 25 minutes, depending on its difficulty), then reviews your code and carries on with the questions.</p>
              {includeCoding && (
                <>
                  <label htmlFor="coding-lang">Coding language</label>
                  <select id="coding-lang" value={codingLang} onChange={(e) => setCodingLang(e.target.value as "python" | "javascript")}>
                    <option value="python">Python</option>
                    <option value="javascript">JavaScript</option>
                  </select>
                </>
              )}
            </div>
          )}
          {round === "coding" && (
            <>
              <label htmlFor="difficulty">Difficulty</label>
              <select id="difficulty" value={difficulty} onChange={(e) => setDifficulty(e.target.value as Problem["difficulty"])}>
                <option value="easy">Easy, about 15 minutes</option>
                <option value="medium">Medium, about 25 minutes</option>
                <option value="hard">Hard, about 40 minutes</option>
              </select>
            </>
          )}
          {error && <p className="error">{error}</p>}
          <div className="form-actions">
            <button className="btn btn-primary" disabled={(round !== "coding" && !bothReady) || busy} onClick={start}>
              {busy ? "Preparing your interview…" : round === "coding" ? "Start coding round" : "Start interview"}
            </button>
            <button className="btn btn-quiet" onClick={() => setStep(1)}>Back to documents</button>
          </div>
        </>
      )}
    </main>
  );
}
