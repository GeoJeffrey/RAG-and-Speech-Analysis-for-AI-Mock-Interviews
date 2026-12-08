"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { PolarAngleAxis, PolarGrid, PolarRadiusAxis, Radar, RadarChart, ResponsiveContainer } from "recharts";
import { useRequireAuth } from "@/components/Nav";
import { api, criterionLabel, Report, ReportTurn, SessionEmotion, skillLabel } from "@/lib/api";
import { formatCost, seconds } from "@/lib/format";
import { eyeContactTip, postureTip } from "@/lib/vision";

const fmt = (v: number | null | undefined, digits = 0, unit = "") => (v == null ? "—" : `${v.toFixed(digits)}${unit}`);

function paceTip(wpm: number | null): string {
  if (wpm == null) return "Answer by speaking to measure your pace.";
  if (wpm < 110) return "A little slow; it can sound unsure. Aim for 120–160 words a minute.";
  if (wpm > 170) return "Fast; slow down for the numbers and names that matter.";
  return "A comfortable pace.";
}

/** Voice emotion estimate (VOICE_EMOTION=1): an experimental signal, never part of the score. */
function VoiceTone({ data }: { data: SessionEmotion }) {
  if (data.turns.length === 0) return null;
  return (
    <section aria-labelledby="tone-title" data-testid="voice-tone">
      <h2 id="tone-title">Voice tone <span className="tag">experimental signal, not a score</span></h2>
      <p className="help">{data.note}</p>
      <table>
        <thead><tr><th scope="col">Answer</th><th scope="col">Sounded</th><th scope="col">Strongest emotion</th></tr></thead>
        <tbody>
          {data.turns.map((t) => (
            <tr key={t.seq}>
              <td>{t.seq}</td>
              <td>{t.indicator} ({Math.round(100 * (t.indicator_probs[t.indicator] ?? 0))}%)</td>
              <td>{t.label}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function fillerTip(pct: number | null): string {
  if (pct == null) return "";
  return pct < 3 ? "Few filler words." : "Pause silently instead of saying “um” or “like”.";
}

/** Ask the API for the PDF and save it (the API needs the sign-in token, so a plain link will not do). */
function DownloadPdf({ id }: { id: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const { blob, filename } = await api.reportPdf(id);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10_000);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not make the PDF.");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="report-actions">
      <button type="button" className="btn" data-testid="download-pdf" onClick={save} disabled={busy}>
        {busy ? "Preparing PDF…" : "Download PDF"}
      </button>
      {error && <p className="error" role="alert">{error}</p>}
    </div>
  );
}

function QuestionSection({ t, n }: { t: ReportTurn; n: number }) {
  const fillers = Object.entries(t.signals?.fillers ?? {});
  const s = t.signals;
  const numbers = [
    s?.wpm != null && `Pace ${Math.round(s.wpm)} words a minute`,
    s && `fillers ${s.filler_rate_pct.toFixed(1)}%${fillers.length ? ` (${fillers.map(([k, v]) => `${k} ×${v}`).join(", ")})` : ""}`,
    s?.eye_contact_pct != null && `eye contact ${Math.round(s.eye_contact_pct)}%`,
    s?.posture_score != null && `posture ${Math.round(s.posture_score)}`,
  ].filter(Boolean);

  return (
    <section className="qa" aria-labelledby={`q${t.seq}`}>
      <div className="qa-meta">
        <span>{t.is_followup ? "Follow-up" : `Question ${n}`}</span>
        {t.persona && (
          <span className="asker" data-testid="asked-by">
            <span className="avatar" aria-hidden>{t.persona.name.slice(0, 1)}</span>
            <span>{t.persona.name}<span className="muted" style={{ fontWeight: 400 }}>, {t.persona.title}</span></span>
          </span>
        )}
        <span>{skillLabel(t.skill)}</span>
        {t.interrupted && <span className="tag" title="You started answering while the question was being asked">You interrupted</span>}
        <span className="points">{t.score_status === "failed" ? "Not scored" : `${fmt(t.overall)} / 100`}</span>
      </div>
      <p className="question-text" id={`q${t.seq}`}>{t.question}</p>
      {t.grounding && (
        <p className="grounding" data-testid="grounding">
          Based on {t.grounding_source === "jd" ? "the job description" : "your resume"}: “{t.grounding}”
        </p>
      )}
      <h3>Your answer</h3>
      <p className="transcript">{t.answer || "No answer was given."}</p>
      {t.feedback && <p className="feedback">{t.feedback}</p>}
      {t.criteria.length > 0 && (
        <table>
          <thead><tr><th scope="col">Criterion</th><th scope="col">Score</th><th scope="col">Why, with your words</th></tr></thead>
          <tbody>
            {t.criteria.map((c) => (
              <tr key={c.name}>
                <td>{criterionLabel(c.name)}</td>
                {/* The plain baseline judge gives one "overall" score out of 10. */}
                <td>{c.score.toFixed(1)} / {c.name === "overall" ? 10 : 5}</td>
                <td>{c.reason}{c.evidence && <div className="quote">“{c.evidence}”</div>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {t.model_answer_hint && (<><h3>A stronger answer would</h3><p>{t.model_answer_hint}</p></>)}
      {numbers.length > 0 && <p className="numbers">{numbers.join(" · ")}</p>}
    </section>
  );
}

export default function ReportPage() {
  const ready = useRequireAuth();
  const { id } = useParams<{ id: string }>();
  const [data, setData] = useState<Report | null>(null);
  const [tone, setTone] = useState<SessionEmotion | null>(null);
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
        else api.emotion(id).then((e) => { if (!stop) setTone(e); });
      } catch (e) {
        setError(e instanceof Error ? e.message : "Could not load the report.");
      }
    };
    load();
    return () => { stop = true; };
  }, [ready, id]);

  if (!ready) return null;
  if (error) return <main className="page"><p className="error">{error}</p></main>;
  if (!data) return <main className="page"><p className="muted">Loading your report…</p></main>;
  if (data.status !== "completed" || !data.report) {
    const scored = data.turns.filter((t) => ["ok", "failed", "no_answer"].includes(t.score_status)).length;
    return (
      <main className="page">
        <h1>Scoring your interview</h1>
        <p className="sub">{scored} of {data.turns.length} answers scored. On a laptop this can take a minute or two.</p>
        <div className="bar" role="progressbar" aria-valuemin={0} aria-valuemax={data.turns.length} aria-valuenow={scored}>
          <span style={{ width: `${(100 * scored) / Math.max(data.turns.length, 1)}%` }} />
        </div>
      </main>
    );
  }

  const r = data.report;
  const radar = Object.entries(r.criteria).map(([name, v]) => ({ name: criterionLabel(name), value: v }));
  const judge = data.models_used?.judge?.active;
  let main = 0;

  return (
    <main className="page report">
      <div className="report-head">
        <h1>Interview report</h1>
        <DownloadPdf id={id} />
      </div>
      <div className="score">
        <span className="figure" data-testid="overall-score">{fmt(r.overall)}</span>
        <span>out of 100</span>
      </div>
      <p className="lede">{r.summary}</p>

      <h2>Practise next</h2>
      <ol className="practice">
        {r.practice_next.map((p) => (
          <li key={p.skill}><strong>{p.skill}</strong><p>{p.why}</p><p className="how">{p.how}</p></li>
        ))}
      </ol>
      {r.strengths.length > 0 && (
        <>
          <h3 style={{ marginTop: 24 }}>What went well</h3>
          <ul>{r.strengths.map((s) => <li key={s}>{s}</li>)}</ul>
        </>
      )}

      <h2>How you came across</h2>
      <dl className="measures">
        <div><dt>Pace</dt><dd>{r.speech.avg_wpm == null ? "—" : `${Math.round(r.speech.avg_wpm)} wpm`}</dd><dd>{paceTip(r.speech.avg_wpm)}</dd></div>
        <div><dt>Filler words</dt><dd>{fmt(r.speech.filler_rate_pct, 1, "%")}</dd><dd>{fillerTip(r.speech.filler_rate_pct)}</dd></div>
        <div data-testid="eye-contact"><dt>Eye contact</dt><dd>{fmt(r.speech.eye_contact_pct, 0, "%")}</dd><dd>{eyeContactTip(r.speech.eye_contact_pct)}</dd></div>
        <div data-testid="posture"><dt>Posture</dt><dd>{fmt(r.speech.posture_score)}</dd><dd>{postureTip(r.speech.posture_score, r.speech.fidget_index)}</dd></div>
      </dl>

      {tone && <VoiceTone data={tone} />}

      {radar.length > 0 && (
        <>
          <h2>Rubric averages</h2>
          <div className="rubric-overview">
            <table>
              <thead><tr><th scope="col">Criterion</th><th scope="col">Average (1–5)</th></tr></thead>
              <tbody>{radar.map((c) => <tr key={c.name}><td>{c.name}</td><td>{c.value.toFixed(1)}</td></tr>)}</tbody>
            </table>
            {radar.length >= 3 && (
              <div className="radar" aria-hidden>
                <ResponsiveContainer>
                  <RadarChart data={radar} outerRadius="56%">
                    <PolarGrid stroke="rgba(24,33,43,0.15)" />
                    <PolarAngleAxis dataKey="name" tick={{ fill: "#5B6673", fontSize: 10 }} />
                    <PolarRadiusAxis domain={[1, 5]} tick={false} axisLine={false} />
                    <Radar dataKey="value" stroke="#0F8B8D" fill="#0F8B8D" fillOpacity={0.18} />
                  </RadarChart>
                </ResponsiveContainer>
              </div>
            )}
          </div>
        </>
      )}

      <h2>Question by question</h2>
      {data.turns.map((t) => <QuestionSection key={t.seq} t={t} n={t.is_followup ? main : ++main} />)}

      <div className="form-actions">
        <Link className="btn btn-primary" href="/sessions/new">Start another practice interview</Link>
        <Link className="btn" href="/dashboard">See your progress</Link>
      </div>
      <p className="fineprint" data-testid="usage" style={{ marginTop: 32 }}>
        Model usage: {(data.usage.prompt_tokens + data.usage.completion_tokens).toLocaleString()} tokens in{" "}
        {data.usage.calls} calls · cost {formatCost(data.usage)}
        {data.latency.turns > 0 && <> · reply time median {seconds(data.latency.median_ms)}, p95 {seconds(data.latency.p95_ms)}
          {data.latency.first_word_median_ms != null && <> (first word after {seconds(data.latency.first_word_median_ms)})</>}</>}
      </p>
      <p className="fineprint">
        Scored by {judge ?? "the judge model"} against a rubric; quotes are checked against your words.
        {r.failed_turns.length > 0 && ` ${r.failed_turns.length} answer(s) could not be scored and are left out of the averages.`}
      </p>
    </main>
  );
}
