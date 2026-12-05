"use client";
import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { FileText, Upload } from "lucide-react";
import { useRequireAuth } from "@/components/Nav";
import { api, DocumentInfo, RoundType, skillLabel } from "@/lib/api";

const ROUNDS: { value: RoundType; label: string; hint: string }[] = [
  { value: "mixed", label: "Mixed", hint: "Technical and behavioural, like most first rounds" },
  { value: "technical", label: "Technical", hint: "Only skills from the job description" },
  { value: "hr", label: "HR", hint: "Behavioural and situational questions" },
  { value: "stress", label: "Stress", hint: "A tougher interviewer who pushes back" },
  { value: "panel", label: "Panel", hint: "Two interviewers: a technical lead and an HR manager" },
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
  const title = kind === "resume" ? "Resume" : "Job description";
  const mine = docs.filter((d) => d.kind === kind);
  const status = docs.find((d) => d.id === selected)?.status ?? "none";

  async function add(fn: () => Promise<DocumentInfo>) {
    setBusy(true);
    setError("");
    try {
      const doc = await fn();
      onAdded(doc);
      onSelect(doc.id);
      setPasting(false);
      setText("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Upload failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="card" data-testid={`doc-picker-${kind}`} data-status={status}>
      <h3><FileText size={16} style={{ verticalAlign: -2 }} /> {title}</h3>
      {mine.length > 0 && (
        <select value={selected} onChange={(e) => onSelect(e.target.value)} aria-label={`Choose ${title}`}>
          <option value="">Choose…</option>
          {mine.map((d) => (
            <option key={d.id} value={d.id} disabled={d.status === "failed"}>
              {d.filename} {d.status === "pending" ? "(processing…)" : d.status === "failed" ? "(failed)" : ""}
            </option>
          ))}
        </select>
      )}
      <div className="row" style={{ marginTop: 12 }}>
        <label className="btn" style={{ margin: 0 }}>
          <Upload size={14} /> Upload PDF/DOCX
          <input type="file" accept=".pdf,.docx,.txt,.md" hidden disabled={busy}
                 onChange={(e) => { const f = e.target.files?.[0]; if (f) add(() => api.uploadDocument(kind, f)); }} />
        </label>
        <button type="button" className="btn" onClick={() => setPasting(!pasting)}>Paste text</button>
      </div>
      {pasting && (
        <>
          <textarea style={{ marginTop: 12 }} value={text} onChange={(e) => setText(e.target.value)}
                    placeholder={kind === "jd" ? "Paste the job description…" : "Paste your resume…"} />
          <button type="button" className="btn btn-primary" style={{ marginTop: 8 }} disabled={busy || text.trim().length < 30}
                  onClick={() => add(() => api.pasteDocument(kind, text, kind === "jd" ? "Pasted job description" : "Pasted resume"))}>
            Save
          </button>
        </>
      )}
      {error && <p className="error">{error}</p>}
      {(() => {
        const doc = docs.find((d) => d.id === selected);
        if (!doc) return null;
        if (doc.status === "failed") return <p className="error">{doc.error}</p>;
        if (doc.status === "pending") return <p className="muted small">Reading the document…</p>;
        return (
          <div style={{ marginTop: 12 }}>
            {(doc.skills ?? []).slice(0, 14).map((s) => (
              <span key={s.id} className={`chip ${s.weight < 1 ? "" : "chip-accent"}`}>{skillLabel(s.id)}</span>
            ))}
          </div>
        );
      })()}
    </div>
  );
}

export default function NewSession() {
  const ready = useRequireAuth();
  const router = useRouter();
  const [docs, setDocs] = useState<DocumentInfo[]>([]);
  const [resumeId, setResumeId] = useState("");
  const [jdId, setJdId] = useState("");
  const [role, setRole] = useState("");
  const [round, setRound] = useState<RoundType>("mixed");
  const [count, setCount] = useState(6);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    const list = await api.documents();
    setDocs(list);
    return list;
  }, []);

  useEffect(() => {
    if (!ready) return;
    load().then((list) => {
      setResumeId((cur) => cur || list.find((d) => d.kind === "resume" && d.status === "ready")?.id || "");
      setJdId((cur) => cur || list.find((d) => d.kind === "jd" && d.status === "ready")?.id || "");
    }).catch((e) => setError(e.message));
  }, [ready, load]);

  // Poll while a document is still being processed.
  useEffect(() => {
    if (!docs.some((d) => d.status === "pending")) return;
    const t = setInterval(() => load().catch(() => undefined), 2000);
    return () => clearInterval(t);
  }, [docs, load]);

  const readyToStart = [resumeId, jdId].every((id) => docs.find((d) => d.id === id)?.status === "ready");

  async function start() {
    setBusy(true);
    setError("");
    try {
      const s = await api.startSession({ resume_id: resumeId, jd_id: jdId, role_title: role, round_type: round, max_questions: count });
      router.push(`/sessions/${s.session_id}/join`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not start the interview.");
      setBusy(false);
    }
  }

  if (!ready) return null;
  return (
    <main className="page">
      <h1>New interview</h1>
      <p className="sub">Pick a resume and the job you are preparing for. The interviewer uses both to choose questions.</p>
      <div className="grid grid-2">
        <DocPicker kind="resume" docs={docs} selected={resumeId} onSelect={setResumeId} onAdded={(d) => setDocs((x) => [d, ...x])} />
        <DocPicker kind="jd" docs={docs} selected={jdId} onSelect={setJdId} onAdded={(d) => setDocs((x) => [d, ...x])} />
      </div>
      <div className="card" style={{ marginTop: 16 }}>
        <div className="grid grid-2">
          <div>
            <label htmlFor="role">Role title</label>
            <input id="role" value={role} onChange={(e) => setRole(e.target.value)} placeholder="e.g. Backend Engineer (fresher)" />
          </div>
          <div>
            <label htmlFor="count">Number of questions</label>
            <select id="count" value={count} onChange={(e) => setCount(Number(e.target.value))}>
              {[4, 6, 8, 10].map((n) => <option key={n} value={n}>{n} questions (~{n * 2} min)</option>)}
            </select>
          </div>
        </div>
        <label>Round type</label>
        <div className="grid grid-4">
          {ROUNDS.map((r) => (
            <button key={r.value} type="button" className="btn" onClick={() => setRound(r.value)}
                    style={{ flexDirection: "column", alignItems: "flex-start", textAlign: "left",
                             borderColor: round === r.value ? "var(--accent)" : undefined,
                             background: round === r.value ? "var(--accent-soft)" : undefined }}>
              <span>{r.label}</span>
              <span className="muted small" style={{ fontWeight: 400 }}>{r.hint}</span>
            </button>
          ))}
        </div>
        {error && <p className="error">{error}</p>}
        <div style={{ marginTop: 20 }}>
          <button className="btn btn-primary" disabled={!readyToStart || busy} onClick={start}>
            {busy ? "Preparing your interview…" : "Start interview"}
          </button>
        </div>
      </div>
    </main>
  );
}
