"use client";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { useRequireAuth } from "@/components/Nav";
import { api, Me, ModelsInUse, signOut, Usage } from "@/lib/api";
import { formatCost } from "@/lib/format";

const ROLE_HELP: Record<string, string> = {
  chat: "Runs the live conversation: follow-ups and phrasing questions",
  qgen: "Writes each question for the role, job description and your resume",
  judge: "Scores answers on the rubric and writes the report",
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
      setTimeout(() => setSaved(false), 2000);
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
    <main className="page">
      <h1>Settings</h1>
      {error && <p className="error">{error}</p>}
      {me && (
        <form className="card" onSubmit={save}>
          <h3>Profile</h3>
          <div className="grid grid-2">
            <div><label htmlFor="n">Name</label>
              <input id="n" value={me.name} onChange={(e) => setMe({ ...me, name: e.target.value })} /></div>
            <div><label htmlFor="r">Target role</label>
              <input id="r" value={me.target_role} onChange={(e) => setMe({ ...me, target_role: e.target.value })} /></div>
            <div><label htmlFor="l">Level</label>
              <select id="l" value={me.level} onChange={(e) => setMe({ ...me, level: e.target.value })}>
                {["intern", "fresher", "junior", "mid"].map((l) => <option key={l} value={l}>{l}</option>)}
              </select></div>
          </div>
          <div className="row" style={{ marginTop: 16 }}>
            <button className="btn btn-primary">Save</button>
            {saved && <span className="ok small">Saved</span>}
          </div>
        </form>
      )}

      <div className="card">
        <h3>Models in use</h3>
        <p className="muted small">Set in <code>config/models.yaml</code> or with <code>LLM_*_MODEL</code> variables. Local models keep everything on this machine.</p>
        {usage && (
          <p className="small" data-testid="usage-total">
            Total so far: {formatCost(usage)} for {(usage.prompt_tokens + usage.completion_tokens).toLocaleString()} tokens
            in {usage.calls} model calls across {usage.sessions} interview{usage.sessions === 1 ? "" : "s"}.
          </p>
        )}
        {models ? (
          <table>
            <thead><tr><th>Role</th><th>Model</th><th>Where</th></tr></thead>
            <tbody>
              {Object.entries(models).map(([role, m]) => (
                <tr key={role}>
                  <td><strong>{role}</strong><div className="muted small">{ROLE_HELP[role]}</div></td>
                  <td><code>{m.active ?? "none available"}</code></td>
                  <td><span className={`chip ${m.mode === "local" ? "chip-good" : m.mode === "api" ? "chip-accent" : "chip-bad"}`}>{m.mode}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <p className="muted small">Loading…</p>}
      </div>

      <div className="card">
        <h3>Your data</h3>
        <p className="muted small">Download everything stored about you, or delete it all permanently.</p>
        <div className="row">
          <button className="btn" onClick={exportData}>Export my data</button>
          <button className="btn btn-danger" onClick={deleteAll}>Delete account and data</button>
        </div>
      </div>
    </main>
  );
}
