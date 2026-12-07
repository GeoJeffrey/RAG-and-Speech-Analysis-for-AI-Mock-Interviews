"use client";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { useRequireAuth } from "@/components/Nav";
import { api, Me, ModelsInUse, signOut, Usage } from "@/lib/api";
import { formatCost } from "@/lib/format";
import { DEFAULT_PREFS, loadPrefs, MediaPrefs, savePrefs } from "@/lib/media/devices";

const ROLE_HELP: Record<string, string> = {
  chat: "Holds the conversation: acknowledgements and follow-up questions",
  qgen: "Writes each question from your resume and the job description",
  judge: "Scores your answers on the rubric and writes the report",
  embed: "Turns resumes and job descriptions into vectors for search",
};

export default function Settings() {
  const ready = useRequireAuth();
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [models, setModels] = useState<ModelsInUse | null>(null);
  const [usage, setUsage] = useState<(Usage & { sessions: number }) | null>(null);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");
  const [prefs, setPrefs] = useState<MediaPrefs>(DEFAULT_PREFS);
  useEffect(() => setPrefs(loadPrefs(window.localStorage)), []);
  const updatePrefs = (patch: Partial<MediaPrefs>) => {
    const next = { ...loadPrefs(window.localStorage), ...patch };
    savePrefs(window.localStorage, next);
    setPrefs(next);
  };

  useEffect(() => {
    if (!ready) return;
    api.me().then(setMe).catch((e) => setError(e.message));
    api.models().then(setModels).catch(() => undefined);
    api.usage().then(setUsage).catch(() => undefined);
  }, [ready]);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!me) return;
    try {
      setMe(await api.updateMe({ name: me.name, target_role: me.target_role, level: me.level }));
      setSaved(true);
      setTimeout(() => setSaved(false), 2500);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save.");
    }
  }

  async function exportData() {
    const data = await api.exportData();
    const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
    const a = Object.assign(document.createElement("a"), { href: url, download: "my-interview-data.json" });
    a.click();
    URL.revokeObjectURL(url);
  }

  async function deleteAll() {
    if (!confirm("Delete your account, documents, recordings and every interview? This cannot be undone.")) return;
    await api.deleteAccount();
    signOut();
    router.push("/");
  }

  if (!ready) return null;
  return (
    <main className="page settings">
      <h1>Settings</h1>
      {error && <p className="error">{error}</p>}

      {me && (
        <form onSubmit={save}>
          <fieldset>
            <legend>Profile</legend>
            <p className="help" style={{ marginTop: 0 }}>Used to set the level of your questions.</p>
            <div className="fields">
              <div><label htmlFor="n">Name</label>
                <input id="n" value={me.name} onChange={(e) => setMe({ ...me, name: e.target.value })} autoComplete="name" /></div>
              <div><label htmlFor="l">Level</label>
                <select id="l" value={me.level} onChange={(e) => setMe({ ...me, level: e.target.value })}>
                  {[["intern", "Intern"], ["fresher", "Fresher"], ["junior", "Junior (1–2 years)"], ["mid", "Mid-level"]].map(([v, l]) => (
                    <option key={v} value={v}>{l}</option>
                  ))}
                </select></div>
            </div>
            <label htmlFor="r">Role you are preparing for</label>
            <input id="r" value={me.target_role} onChange={(e) => setMe({ ...me, target_role: e.target.value })}
                   placeholder="For example: Backend engineer" />
            <div className="actions">
              <button className="btn btn-primary">Save profile</button>
              <span className="ok small" aria-live="polite">{saved ? "Saved" : ""}</span>
            </div>
          </fieldset>
        </form>
      )}

      <fieldset>
        <legend>Interview room</legend>
        <p className="help" style={{ marginTop: 0 }}>Saved on this device. You can also switch these during a call.</p>
        <label className="check">
          <input type="checkbox" checked={prefs.captions} data-testid="captions-setting"
                 onChange={(e) => updatePrefs({ captions: e.target.checked })} />
          <span>
            <strong>Live captions</strong>
            <span className="help">Show the interviewer&rsquo;s words, and yours as you speak. Transcribed on this
              computer; captions are a quick guess and are never scored.</span>
          </span>
        </label>
        <label className="check">
          <input type="checkbox" checked={prefs.bargeIn} onChange={(e) => updatePrefs({ bargeIn: e.target.checked })} />
          <span>
            <strong>Answer by talking over the interviewer</strong>
            <span className="help">Starts recording when you speak while a question is being read out.</span>
          </span>
        </label>
      </fieldset>

      <fieldset>
        <legend>Models</legend>
        <p className="help" style={{ marginTop: 0 }}>
          Set in <code>config/models.yaml</code> or with <code>LLM_*_MODEL</code> variables. Local models keep everything on
          this computer.
        </p>
        {usage && (
          <p data-testid="usage-total">
            Total so far: {formatCost(usage)} for {(usage.prompt_tokens + usage.completion_tokens).toLocaleString()} tokens
            in {usage.calls} model calls across {usage.sessions} interview{usage.sessions === 1 ? "" : "s"}.
          </p>
        )}
        {models ? (
          <table>
            <thead><tr><th scope="col">Job</th><th scope="col">Model</th><th scope="col">Runs</th></tr></thead>
            <tbody>
              {Object.entries(models).map(([role, m]) => (
                <tr key={role}>
                  <td><strong>{role}</strong><div className="help">{ROLE_HELP[role]}</div></td>
                  <td><code>{m.active ?? "none available"}</code></td>
                  <td>{m.mode === "local" ? "This computer" : m.mode === "api" ? "An API" : "Unavailable"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <p className="muted small">Loading…</p>}
      </fieldset>

      <fieldset>
        <legend>Your data</legend>
        <p className="help" style={{ marginTop: 0 }}>Download everything stored about you, or delete it all permanently.</p>
        <div className="actions">
          <button className="btn" onClick={exportData}>Export my data</button>
          <button className="btn btn-danger" onClick={deleteAll}>Delete account and data</button>
        </div>
      </fieldset>
    </main>
  );
}
