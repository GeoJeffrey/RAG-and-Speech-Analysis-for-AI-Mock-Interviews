"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useRequireAuth } from "@/components/Nav";
import { api, Progress, SessionSummary, skillLabel } from "@/lib/api";

const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
const ROUNDS: Record<string, string> = { mixed: "Mixed", technical: "Technical", hr: "HR", stress: "Stress", panel: "Panel" };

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
  if (error) return <main className="page-wide"><p className="error">{error}</p></main>;
  if (!progress) return <main className="page-wide"><p className="muted">Loading…</p></main>;

  const trend = progress.sessions.filter((s) => s.overall != null).map((s) => ({ date: day(s.at), score: s.overall }));
  const skills = progress.skills
    .map((s) => ({ ...s, latest: s.history[s.history.length - 1] }))
    .sort((a, b) => a.latest.mastery - b.latest.mastery);
  const rec = progress.recommendation;

  return (
    <main className="page-wide">
      <div className="dash-head">
        <h1>Your progress</h1>
        <span className="spacer" />
        <Link className="btn btn-primary" href="/sessions/new">Start a practice interview</Link>
      </div>
      <p className="sub">{rec.note}</p>

      {sessions.length === 0 ? (
        <p>No interviews yet. <Link href="/sessions/new">Start your first one</Link> to get a baseline.</p>
      ) : (
        <div className="dash-grid">
          <section aria-labelledby="interviews-title">
            <h2 id="interviews-title" style={{ marginTop: 0 }}>Interviews</h2>
            <table>
              <thead><tr><th scope="col">Date</th><th scope="col">Role</th><th scope="col">Round</th>
                <th scope="col" style={{ textAlign: "right" }}>Score</th><th scope="col"><span className="visually-hidden">Open</span></th></tr></thead>
              <tbody>
                {sessions.map((s) => (
                  <tr key={s.id}>
                    <td>{day(s.started_at)}</td>
                    <td>{s.role_title || "Practice interview"}</td>
                    <td>{ROUNDS[s.round_type] ?? s.round_type}</td>
                    <td style={{ textAlign: "right", fontWeight: 700 }}>
                      {s.overall_score != null ? Math.round(s.overall_score) : s.status === "active" ? "In progress" : "Scoring"}
                    </td>
                    <td style={{ textAlign: "right" }}>
                      <Link href={s.status === "active" ? `/sessions/${s.id}/join` : `/sessions/${s.id}/report`}>
                        {s.status === "active" ? "Continue" : "Report"}
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>

          <aside>
            <h2 style={{ marginTop: 0 }}>Overall score</h2>
            {trend.length >= 2 ? (
              <div className="trend" aria-label={`Overall scores: ${trend.map((t) => `${t.date} ${t.score}`).join(", ")}`}>
                <ResponsiveContainer>
                  <LineChart data={trend} margin={{ top: 8, right: 8, left: -24, bottom: 0 }}>
                    <CartesianGrid stroke="rgba(24,33,43,0.10)" vertical={false} />
                    <XAxis dataKey="date" tick={{ fill: "#5B6673", fontSize: 12 }} axisLine={false} tickLine={false} />
                    <YAxis domain={[0, 100]} tick={{ fill: "#5B6673", fontSize: 12 }} axisLine={false} tickLine={false} />
                    <Tooltip contentStyle={{ background: "#fff", border: "1px solid rgba(24,33,43,0.12)", borderRadius: 8 }} />
                    <Line type="monotone" dataKey="score" stroke="#0F8B8D" strokeWidth={2} dot={{ r: 3 }} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            ) : (
              <p className="muted small">The trend appears after your second interview.</p>
            )}

            <h2>Skills, weakest first</h2>
            {skills.length === 0 ? <p className="muted small">Skill estimates appear after your first scored answers.</p> : (
              <ul className="skills">
                {skills.slice(0, 8).map((s) => (
                  <li key={s.id}>
                    <div className="row"><span>{s.name || skillLabel(s.id)}</span>
                      <span>{Math.round(s.latest.mastery * 100)}% ± {Math.round(s.latest.sd * 100)}</span></div>
                    <div className="bar"><span style={{ width: `${s.latest.mastery * 100}%` }} /></div>
                  </li>
                ))}
              </ul>
            )}
            {rec.focus_skills.length > 0 && (
              <p className="small" style={{ marginTop: 16 }}>Practise next: {rec.focus_skills.map((f) => f.name).join(", ")}.</p>
            )}
          </aside>
        </div>
      )}
    </main>
  );
}
