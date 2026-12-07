"use client";
import { Suspense, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useRequireAuth } from "@/components/Nav";
import { api, StudyInfo } from "@/lib/api";
import { consentSections } from "@/lib/consent";

/** Study information and consent, shown before a participant's first interview. */
function ConsentPage() {
  const ready = useRequireAuth();
  const router = useRouter();
  const next = useSearchParams().get("next") || "/sessions/new";
  const [study, setStudy] = useState<StudyInfo | null>(null);
  const [ticked, setTicked] = useState<boolean[]>([]);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!ready) return;
    api.study().then((s) => {
      setStudy(s);
      setTicked(consentSections(s.consent_text).statements.map(() => false));
    }).catch((e) => setError(e.message));
  }, [ready]);

  if (!ready) return null;
  if (!study) return <main className="page-narrow"><p className="muted">{error || "Loading…"}</p></main>;
  const { title, sections, statements } = consentSections(study.consent_text);
  const allTicked = ticked.length > 0 && ticked.every(Boolean);

  async function agree() {
    setSaving(true);
    setError("");
    try {
      await api.giveConsent(study!.consent_version);
      router.replace(next);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save your consent.");
      setSaving(false);
    }
  }

  return (
    <main className="page-narrow consent" data-testid="consent">
      <h1>{title}</h1>
      {study.consented && <p className="ok" data-testid="consent-given">You have already agreed to this version.</p>}
      {sections.map((s) => (
        <section key={s.heading}>
          <h2>{s.heading}</h2>
          {s.paragraphs.map((p, i) => <p key={i}>{p}</p>)}
          {s.bullets.length > 0 && <ul>{s.bullets.map((b, i) => <li key={i}>{b}</li>)}</ul>}
        </section>
      ))}
      <fieldset>
        <legend>Consent</legend>
        {statements.map((st, i) => (
          <label key={i} className="check">
            <input type="checkbox" checked={ticked[i] ?? false} data-testid={`consent-${i + 1}`}
                   onChange={(e) => setTicked((t) => t.map((v, j) => (j === i ? e.target.checked : v)))} />
            <span>{st}</span>
          </label>
        ))}
      </fieldset>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="form-actions">
        <button className="btn btn-primary" disabled={!allTicked || saving} onClick={agree} data-testid="consent-agree">
          {saving ? "Saving…" : "I agree, continue"}
        </button>
        <button className="btn" onClick={() => router.push("/dashboard")}>I do not agree</button>
        <span className="help">Version {study.consent_version}</span>
      </div>
    </main>
  );
}

export default function Consent() {
  return <Suspense fallback={null}><ConsentPage /></Suspense>;
}
