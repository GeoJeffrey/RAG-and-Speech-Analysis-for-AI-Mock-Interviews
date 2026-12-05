"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { PolarAngleAxis, PolarGrid, PolarRadiusAxis, Radar, RadarChart, ResponsiveContainer } from "recharts";
import { useRequireAuth } from "@/components/Nav";
import { api, Report, ReportTurn, skillLabel } from "@/lib/api";
import { formatCost, seconds } from "@/lib/format";
import { eyeContactTip, postureTip } from "@/lib/vision";

const fmt = (v: number | null | undefined, digits = 0, unit = "") =>
  v == null ? "—" : `${v.toFixed(digits)}${unit}`;

function scoreColour(v: number | null) {
  if (v == null) return "var(--muted)";
  return v >= 70 ? "var(--good)" : v >= 45 ? "var(--warn)" : "var(--bad)";
}

function TurnCard({ t }: { t: ReportTurn }) {
  const [open, setOpen] = useState(false);
  const fillers = Object.entries(t.signals?.fillers ?? {});
  return (
    <div className="card">
      <div className="row">
        {t.persona && (
          <span className="row small" style={{ gap: 6 }} data-testid="asked-by">
            <span className="avatar" aria-hidden>{t.persona.name.slice(0, 1)}</span>
            <span>{t.persona.name} <span className="muted">· {t.persona.title}</span></span>
          </span>
        )}
        <span className="chip">{t.is_followup ? "follow-up" : skillLabel(t.skill)}</span>
        {t.interrupted && <span className="chip" title="You started answering while the question was being asked">interrupted</span>}
        <span className="spacer" />
        {t.score_status === "failed" ? (
          <span className="chip chip-bad">not scored</span>
        ) : (
          <strong style={{ color: scoreColour(t.overall) }}>{fmt(t.overall)} / 100</strong>
        )}
      </div>
      <p style={{ fontWeight: 600, lineHeight: 1.5 }}>{t.question}</p>
      {t.grounding && (
        <p className="muted small" data-testid="grounding" style={{ marginTop: -6 }}>
          Based on {t.grounding_source === "jd" ? "the job description" : "your resume"}: “{t.grounding}”
        </p>
      )}
      {t.feedback && <p className="muted" style={{ marginTop: 0 }}>{t.feedback}</p>}
      <button className="btn small" onClick={() => setOpen(!open)}>{open ? "Hide details" : "Show answer and scores"}</button>
      {open && (
        <div style={{ marginTop: 14 }}>
          <h3>Your answer</h3>
          <p className="transcript">{t.answer || "—"}</p>
          {t.criteria.length > 0 && (
            <table>
              <thead><tr><th>Criterion</th><th>Score</th><th>Why</th></tr></thead>
              <tbody>
                {t.criteria.map((c) => (
                  <tr key={c.name}>
                    <td>{skillLabel(c.name)}</td>
                    {/* The plain baseline judge gives one "overall" score out of 10. */}
                    <td>{c.score.toFixed(1)} / {c.name === "overall" ? 10 : 5}</td>
                    <td>
                      {c.reason}
                      {c.evidence && <div className="quote">“{c.evidence}”</div>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {t.model_answer_hint && (<><h3 style={{ marginTop: 16 }}>A strong answer would</h3><p className="muted">{t.model_answer_hint}</p></>)}
          {t.signals && (
            <p className="small muted">
              {t.signals.wpm != null && <>Pace {Math.round(t.signals.wpm)} wpm · </>}
              Fillers {t.signals.filler_rate_pct.toFixed(1)}%{fillers.length > 0 && ` (${fillers.map(([k, v]) => `${k} ×${v}`).join(", ")})`}
              {t.signals.eye_contact_pct != null && <> · Eye contact {Math.round(t.signals.eye_contact_pct)}%</>}
              {t.signals.posture_score != null && <> · Posture {Math.round(t.signals.posture_score)}</>}
            </p>
          )}
        </div>
      )}
    </div>
  );
}

export default function ReportPage() {
  const ready = useRequireAuth();
  const { id } = useParams<{ id: string }>();
  const [data, setData] = useState<Report | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!ready) return;
    let stop = false;
    const load = async () => {
      try {
        const r = await api.report(id);
        if (stop) return;
        setData(r);
        if (r.status !== "completed") setTimeout(load, 3000);
      } catch (e) {
        setError(e instanceof Error ? e.message : "Could not load the report.");
      }
    };
    load();
    return () => { stop = true; };
  }, [ready, id]);

  if (!ready) return null;
  if (error) return <main className="page"><p className="error">{error}</p></main>;
  if (!data) return <main className="page"><p className="muted">Loading…</p></main>;
  if (data.status !== "completed" || !data.report) {
    const scored = data.turns.filter((t) => ["ok", "failed", "no_answer"].includes(t.score_status)).length;
    return (
      <main className="page">
        <h1>Scoring your interview…</h1>
        <p className="sub">{scored} of {data.turns.length} answers scored. On a laptop GPU this can take a minute or two.</p>
        <div className="bar"><span style={{ width: `${(100 * scored) / Math.max(data.turns.length, 1)}%` }} /></div>
      </main>
    );
  }

  const r = data.report;
  const radar = Object.entries(r.criteria).map(([name, v]) => ({ name: skillLabel(name), value: v }));
  const judge = data.models_used?.judge?.active;

  return (
    <main className="page">
      <div className="row">
        <h1 style={{ margin: 0 }}>Interview report</h1>
        <span className="spacer" />
        <Link className="btn" href="/sessions/new">Practise again</Link>
      </div>
      <p className="sub" style={{ marginTop: 8 }}>{r.summary}</p>

      <div className="grid grid-4">
        <div className="card stat"><div className="label">Overall</div>
          <div className="value" data-testid="overall-score" style={{ color: scoreColour(r.overall) }}>{fmt(r.overall)}</div>
          <div className="hint">out of 100</div></div>
        <div className="card stat"><div className="label">Pace</div>
          <div className="value">{fmt(r.speech.avg_wpm)}</div><div className="hint">words per minute (120–160 is comfortable)</div></div>
        <div className="card stat"><div className="label">Filler words</div>
          <div className="value">{fmt(r.speech.filler_rate_pct, 1, "%")}</div><div className="hint">of words; under 3% is good</div></div>
        <div className="card stat" data-testid="eye-contact"><div className="label">Eye contact</div>
          <div className="value">{fmt(r.speech.eye_contact_pct, 0, "%")}</div>
          <div className="hint">{eyeContactTip(r.speech.eye_contact_pct)}</div></div>
        <div className="card stat" data-testid="posture"><div className="label">Posture</div>
          <div className="value">{fmt(r.speech.posture_score)}</div>
          <div className="hint">{postureTip(r.speech.posture_score, r.speech.fidget_index)}</div></div>
      </div>

      <div className="grid grid-2" style={{ marginTop: 16 }}>
        <div className="card">
          <h3>Rubric average (1–5)</h3>
          {radar.length >= 3 ? (
            <div style={{ height: 280 }}>
              <ResponsiveContainer>
                <RadarChart data={radar} outerRadius="70%">
                  <PolarGrid stroke="#2a2f3a" />
                  <PolarAngleAxis dataKey="name" tick={{ fill: "#9aa3b2", fontSize: 12 }} />
                  <PolarRadiusAxis domain={[1, 5]} tickCount={5} tick={{ fill: "#9aa3b2", fontSize: 10 }} />
                  <Radar dataKey="value" stroke="#6c8cff" fill="#6c8cff" fillOpacity={0.3} />
                </RadarChart>
              </ResponsiveContainer>
            </div>
          ) : (
            radar.map((c) => <p key={c.name}>{c.name}: {c.value.toFixed(1)}</p>)
          )}
        </div>
        <div className="card">
          <h3>Practise next</h3>
          {r.practice_next.map((p) => (
            <div key={p.skill} style={{ marginBottom: 14 }}>
              <strong>{p.skill}</strong>
              <div className="muted small">{p.why}</div>
              <div className="small">{p.how}</div>
            </div>
          ))}
          {r.strengths.length > 0 && (<><h3 style={{ marginTop: 18 }}>Strengths</h3>
            <ul className="small" style={{ paddingLeft: 18 }}>{r.strengths.map((s) => <li key={s}>{s}</li>)}</ul></>)}
        </div>
      </div>

      <h2>Question by question</h2>
      {data.turns.map((t) => <TurnCard key={t.seq} t={t} />)}
      <p className="muted small" style={{ marginTop: 20 }} data-testid="usage">
        Model usage: {(data.usage.prompt_tokens + data.usage.completion_tokens).toLocaleString()} tokens in{" "}
        {data.usage.calls} calls · cost {formatCost(data.usage)}
        {data.latency.turns > 0 && <> · reply time median {seconds(data.latency.median_ms)}, p95 {seconds(data.latency.p95_ms)}
          {data.latency.first_word_median_ms != null && <> (first word after {seconds(data.latency.first_word_median_ms)})</>}</>}
      </p>
      <p className="muted small">
        Scored by {judge ?? "the judge model"} using a rubric, several times per answer; quotes are checked against your words.
        {r.failed_turns.length > 0 && ` ${r.failed_turns.length} answer(s) could not be scored and are left out of the averages.`}
      </p>
    </main>
  );
}
