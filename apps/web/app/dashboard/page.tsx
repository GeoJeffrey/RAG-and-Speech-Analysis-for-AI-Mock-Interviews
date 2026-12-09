"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useRequireAuth } from "@/components/Nav";
import { api, PracticePlan, Progress, SessionSummary, skillLabel } from "@/lib/api";
import { dueLabel, reviewLabel } from "@/lib/practice";

const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
const ROUNDS: Record<string, string> = { mixed: "Mixed", technical: "Technical", hr: "HR", stress: "Stress", panel: "Panel" };

/** Weak skills from finished interviews, each with its next spaced review and a short focused session. */
function PracticePlanSection({ plan }: { plan: PracticePlan }) {
  const router = useRouter();
  const [starting, setStarting] = useState("");
  const [error, setError] = useState("");
  const start = async (skill: string) => {
    setStarting(skill);
    setError("");
    try {
      const s = await api.startPractice(skill);
      router.push(`/sessions/${s.session_id}/join`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not start the practice session.");
      setStarting("");
    }
  };
  return (
    <section className="practice-plan" aria-labelledby="plan-title" data-testid="practice-plan">
      <h2 id="plan-title">Practice plan</h2>
      {plan.items.length === 0 ? (
        <p className="muted small">
          Skills you score low on in an interview appear here, with short reviews after {plan.intervals_days.join(", ")} days.
          {plan.completed > 0 && ` You have completed ${plan.completed}.`}
        </p>
      ) : (
        <>
          <ul className="plan-items">
            {plan.items.map((i) => (
              <li key={i.skill} className={i.due ? "is-due" : undefined} data-testid="practice-item">
                <div>
                  <strong>{i.name}</strong>
                  <span className="plan-review muted small">{reviewLabel(i.review, i.reviews_total, i.interval_days)}</span>
                </div>
                <span className={i.due ? "due-label due" : "due-label"} title={new Date(i.due_at).toLocaleString()}>
                  {dueLabel(i.due_at)}
                </span>
                <button type="button" className={i.due ? "btn btn-primary small" : "btn small"}
                  onClick={() => start(i.skill)} disabled={starting !== ""}>
                  {starting === i.skill ? "Starting…" : "Practise this"}
                </button>
              </li>
            ))}
          </ul>
          <p className="muted small">Three questions on one skill. Do well and the next review comes later; struggle and it comes back tomorrow.
            {plan.completed > 0 && ` Completed: ${plan.completed}.`}</p>
        </>
      )}
      {error && <p className="error" role="alert">{error}</p>}
    </section>
  );
}

export default function Dashboard() {
  const ready = useRequireAuth();
  const [progress, setProgress] = useState<Progress | null>(null);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [plan, setPlan] = useState<PracticePlan | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!ready) return;
    Promise.all([api.progress(), api.sessions(), api.practice()])
      .then(([p, s, pl]) => { setProgress(p); setSessions(s); setPlan(pl); })
      .catch((e) => setError(e.message));
  }, [ready]);

  if (!ready) return null;
  if (error) {
    return (
      <main className="page-wide">
        <div className="failure" role="alert">
          <h1>Your progress could not be loaded</h1>
          <p>{error}</p>
          <p>Reload the page. If it keeps failing, sign out and in again from the menu.</p>
        </div>
      </main>
    );
  }
  if (!progress) return <main className="page-wide"><p className="loading">Loading your progress…</p></main>;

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
      {plan && sessions.length > 0 && <PracticePlanSection plan={plan} />}

      {sessions.length === 0 ? (
        <section className="empty" aria-labelledby="empty-title">
          <h2 id="empty-title">No interviews yet</h2>
          <p>Your first interview gives you a baseline: a score for each skill the job asks for, and a practice plan
            for the weakest ones. It takes about 10 minutes.</p>
          <Link className="btn btn-primary" href="/sessions/new">Start your first interview</Link>
        </section>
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
                    <CartesianGrid stroke="rgba(35,42,51,0.10)" vertical={false} />
                    <XAxis dataKey="date" tick={{ fill: "#56606C", fontSize: 12 }} axisLine={false} tickLine={false} />
                    <YAxis domain={[0, 100]} tick={{ fill: "#56606C", fontSize: 12 }} axisLine={false} tickLine={false} />
                    <Tooltip contentStyle={{ background: "#fff", border: "1px solid rgba(35,42,51,0.2)", borderRadius: 6 }} />
                    <Line type="linear" dataKey="score" stroke="#2A4BD7" strokeWidth={2.5} dot={{ r: 3.5, fill: "#2A4BD7" }} isAnimationActive={false} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            ) : (
              <p className="muted small">The line appears after your second scored interview.</p>
            )}

            <h2>Skills, weakest first</h2>
            {skills.length > 0 && <p className="help" style={{ marginTop: 0 }}>The pale band is the uncertainty: it narrows as you answer more questions on a skill.</p>}
            {skills.length === 0 ? <p className="muted small">Skill estimates appear after your first scored answers.</p> : (
              <ul className="skills">
                {skills.slice(0, 8).map((s) => (
                  <li key={s.id}>
                    <div className="row"><span>{s.name || skillLabel(s.id)}</span>
                      <span className="num">{Math.round(s.latest.mastery * 100)}% ± {Math.round(s.latest.sd * 100)}</span></div>
                    <div className="skill-track" aria-hidden>
                      <span className="skill-band" style={{ left: `${Math.max(0, s.latest.mastery - s.latest.sd) * 100}%`,
                        width: `${(Math.min(1, s.latest.mastery + s.latest.sd) - Math.max(0, s.latest.mastery - s.latest.sd)) * 100}%` }} />
                      <span className="skill-fill" style={{ width: `${s.latest.mastery * 100}%` }} />
                    </div>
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
