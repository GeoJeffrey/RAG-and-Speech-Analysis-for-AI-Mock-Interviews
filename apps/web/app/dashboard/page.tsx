"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useRequireAuth } from "@/components/Nav";
import { api, Progress, SessionSummary } from "@/lib/api";

const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });

export default function Dashboard() {
  const ready = useRequireAuth();
  const [progress, setProgress] = useState<Progress | null>(null);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!ready) return;
    Promise.all([api.progress(), api.sessions()])
      .then(([p, s]) => { setProgress(p); setSessions(s); })
      .catch((e) => setError(e.message));
  }, [ready]);

  if (!ready) return null;
  if (error) return <main className="page"><p className="error">{error}</p></main>;
  if (!progress) return <main className="page"><p className="muted">Loading…</p></main>;

  const trend = progress.sessions.filter((s) => s.overall != null).map((s) => ({ date: day(s.at), score: s.overall }));
  const skills = progress.skills
    .map((s) => ({ ...s, latest: s.history[s.history.length - 1] }))
    .sort((a, b) => a.latest.mastery - b.latest.mastery);
  const rec = progress.recommendation;

  return (
    <main className="page">
      <div className="row">
        <h1 style={{ margin: 0 }}>Your progress</h1>
        <span className="spacer" />
        <Link className="btn btn-primary" href="/sessions/new">New interview</Link>
      </div>
      <p className="sub" style={{ marginTop: 8 }}>{rec.note}</p>

      {sessions.length === 0 ? (
        <div className="card"><p style={{ margin: 0 }}>No interviews yet. <Link href="/sessions/new">Start your first one</Link> to get a baseline.</p></div>
      ) : (
        <div className="grid grid-2">
          <div className="card">
            <h3>Overall score per interview</h3>
            {trend.length >= 2 ? (
              <div style={{ height: 240 }}>
                <ResponsiveContainer>
                  <LineChart data={trend} margin={{ top: 10, right: 16, left: -16, bottom: 0 }}>
                    <CartesianGrid stroke="#2a2f3a" vertical={false} />
                    <XAxis dataKey="date" tick={{ fill: "#9aa3b2", fontSize: 12 }} />
                    <YAxis domain={[0, 100]} tick={{ fill: "#9aa3b2", fontSize: 12 }} />
                    <Tooltip contentStyle={{ background: "#171a21", border: "1px solid #2a2f3a" }} />
                    <Line type="monotone" dataKey="score" stroke="#6c8cff" strokeWidth={2} dot />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            ) : (
              <p className="muted small">The trend appears after your second completed interview.</p>
            )}
          </div>
          <div className="card">
            <h3>Skill levels (weakest first)</h3>
            {skills.length === 0 && <p className="muted small">Skill estimates appear after your first scored answers.</p>}
            {skills.slice(0, 8).map((s) => (
              <div key={s.id} style={{ marginBottom: 12 }}>
                <div className="row small"><span>{s.name}</span><span className="spacer" />
                  <span className="muted">{Math.round(s.latest.mastery * 100)}% ± {Math.round(s.latest.sd * 100)}</span></div>
                <div className="bar"><span style={{ width: `${s.latest.mastery * 100}%` }} /></div>
              </div>
            ))}
            {rec.focus_skills.length > 0 && (
              <p className="small" style={{ marginTop: 16 }}>
                Focus next: {rec.focus_skills.map((f) => f.name).join(", ")}
              </p>
            )}
          </div>
        </div>
      )}

      {sessions.length > 0 && (
        <>
          <h2>Interviews</h2>
          <div className="card" style={{ padding: 0 }}>
            <table>
              <thead><tr><th style={{ paddingLeft: 20 }}>Date</th><th>Role</th><th>Round</th><th>Score</th><th /></tr></thead>
              <tbody>
                {sessions.map((s) => (
                  <tr key={s.id}>
                    <td style={{ paddingLeft: 20 }}>{day(s.started_at)}</td>
                    <td>{s.role_title || "—"}</td>
                    <td>{s.round_type}</td>
                    <td>{s.overall_score != null ? Math.round(s.overall_score) : s.status}</td>
                    <td>
                      <Link href={s.status === "active" ? `/sessions/${s.id}/join` : `/sessions/${s.id}/report`}>
                        {s.status === "active" ? "Continue" : "Report"}
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </main>
  );
}
