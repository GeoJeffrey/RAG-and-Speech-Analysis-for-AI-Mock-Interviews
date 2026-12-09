"use client";
import { CSSProperties, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useRequireAuth } from "@/components/Nav";
import { api, CodingReport, criterionLabel, Report, ReportTurn, SessionEmotion, SessionState, skillLabel } from "@/lib/api";
import { formatCost, seconds } from "@/lib/format";
import { proof } from "@/lib/proof";
import { eyeContactTip, postureTip } from "@/lib/vision";

const fmt = (v: number | null | undefined, digits = 0, unit = "") => (v == null ? "—" : `${v.toFixed(digits)}${unit}`);
const ROUNDS: Record<string, string> = { mixed: "mixed round", technical: "technical round", hr: "HR round",
  stress: "stress round", panel: "panel round" };

function paceTip(wpm: number | null): string {
  if (wpm == null) return "Answer by speaking to measure your pace.";
  if (wpm < 110) return "A little slow; it can sound unsure. Aim for 120–160 words a minute.";
  if (wpm > 170) return "Fast; slow down for the numbers and names that matter.";
  return "A comfortable pace.";
}

function fillerTip(pct: number | null): string {
  if (pct == null) return "";
  return pct < 3 ? "Few filler words." : "Pause silently instead of saying “um” or “like”.";
}

/** "Backend engineer, technical round, 8 Dec 2026, 6 answers" */
function metaLine(s: SessionState | null, answers: number): string {
  const parts = [
    s?.role_title || "Practice interview",
    s ? ROUNDS[s.round_type] ?? s.round_type : null,
    s?.started_at ? new Date(s.started_at).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : null,
    `${answers} answer${answers === 1 ? "" : "s"}`,
  ];
  return parts.filter(Boolean).join(", ");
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
      setError(`The PDF could not be made: ${e instanceof Error ? e.message : "unknown error"}. Try again in a moment.`);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="report-actions">
      <button type="button" className="btn" data-testid="download-pdf" onClick={save} disabled={busy}>
        {busy ? "Preparing the PDF…" : "Download PDF report"}
      </button>
      {error && <p className="error" role="alert">{error}</p>}
    </div>
  );
}

/** A line through the answers' values (0-100), with gaps where a value is missing. */
function Trace({ values, label }: { values: (number | null)[]; label: string }) {
  const n = values.length;
  const x = (i: number) => ((i + 0.5) / n) * 100;
  const y = (v: number) => 30 - (v / 100) * 26;
  const segments: string[] = [];
  let cur: string[] = [];
  values.forEach((v, i) => {
    if (v == null) { if (cur.length) segments.push(cur.join(" ")); cur = []; return; }
    cur.push(`${x(i).toFixed(2)},${y(v).toFixed(2)}`);
  });
  if (cur.length) segments.push(cur.join(" "));
  const summary = `${label} by answer: ${values.map((v, i) => `${i + 1}: ${v == null ? "not measured" : Math.round(v)}`).join(", ")}`;
  return (
    <div className="trace" role="img" aria-label={summary}>
      <span className="trace-label">{label}</span>
      <svg viewBox="0 0 100 32" preserveAspectRatio="none" aria-hidden>
        <line x1="0" x2="100" y1={y(50)} y2={y(50)} className="trace-mid" />
        {segments.map((pts) => <polyline key={pts} points={pts} className="trace-line" />)}
      </svg>
      <span className="trace-dots" aria-hidden>
        {values.map((v, i) => <span key={i}>{v != null && <i style={{ bottom: `${(v / 100) * (26 / 32) * 100 + (2 / 32) * 100}%` }} />}</span>)}
      </span>
      <span className="trace-values" aria-hidden>
        {values.map((v, i) => <span key={i}>{v == null ? "—" : Math.round(v)}</span>)}
      </span>
    </div>
  );
}

/** The run-through: one tape mark per answer (height = score), eye contact and posture underneath. */
const ENDED: Record<string, string> = { time_up: "time ran out", submitted: "you submitted it", left: "you left the interview" };

function CodingSection({ c }: { c: CodingReport }) {
  const mmss = (s: number | null) => (s == null ? "—" : `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}`);
  const used = mmss(c.time_used_s);
  const rv = c.review;
  const score = c.scores?.overall;
  return (
    <section aria-labelledby="coding-title" className="coding-report" data-testid="coding-report">
      <h2 id="coding-title">Coding question</h2>
      <p className="coding-line"><b>{c.problem.title}</b> ({c.problem.difficulty}, {c.language === "python" ? "Python" : "JavaScript"})</p>
      <dl className="measures">
        <div><dt>Tests passed</dt><dd className="num" data-testid="coding-tests">{c.tests_passed ?? "—"} of {c.tests_total ?? "—"}</dd>
          <dd>{c.run_status && c.run_status !== "ok" ? `Run status: ${c.run_status.replace("_", " ")}` : `Run in ${c.sandbox ?? "a sandbox"}`}</dd></div>
        <div><dt>Time</dt><dd className="num">{used} of {mmss(c.time_limit_s)}</dd>
          <dd>Ended because {ENDED[c.ended_reason ?? ""] ?? "it was submitted"}.</dd></div>
        <div><dt>Hints used</dt><dd className="num">{c.hints_used}</dd><dd>Each hint lowers the coding score a little.</dd></div>
        <div><dt>Coding score</dt><dd className="num">{score == null ? "not scored" : `${Math.round(score)} of 100`}</dd><dd>Separate from your answer scores.</dd></div>
      </dl>
      {c.spoken_review && <p><b>The interviewer said:</b> {c.spoken_review}</p>}
      {rv && (
        <ul className="coding-review">
          {rv.works && <li><b>What works.</b> {rv.works}</li>}
          {rv.approach && <li><b>Your approach.</b> {rv.approach}</li>}
          {(rv.time_complexity || rv.space_complexity) && <li><b>Complexity.</b> Time {rv.time_complexity}; space {rv.space_complexity}</li>}
          {rv.improve && <li><b>One thing to improve.</b> {rv.improve}</li>}
          {rv.stronger_approach && <li><b>A stronger approach.</b> {rv.stronger_approach}</li>}
        </ul>
      )}
      {c.follow_up && <p><b>Follow-up question:</b> {c.follow_up}{c.follow_up_answer ? <> <i>You said:</i> {c.follow_up_answer}</> : null}</p>}
      {c.hints.length > 0 && <details><summary>Hints you were given</summary><ol>{c.hints.map((h) => <li key={h.n}>{h.text}</li>)}</ol></details>}
      {c.code && <details><summary>Your final code</summary><pre className="code-final" data-testid="coding-code">{c.code}</pre></details>}
    </section>
  );
}

function RunThrough({ turns }: { turns: ReportTurn[] }) {
  let main = 0;
  const cols = turns.map((t) => ({ t, n: t.is_followup ? null : ++main }));
  const style = { "--answers": turns.length } as CSSProperties;
  const hasCamera = turns.some((t) => t.signals?.eye_contact_pct != null || t.signals?.posture_score != null);
  return (
    <section className="runthrough" aria-labelledby="runthrough-title" style={style}>
      <h2 id="runthrough-title">The run-through</h2>
      <p className="runthrough-help">One mark per answer, in the order you gave them. Taller is a higher score; select a mark
        to read that answer.</p>
      <div className="runthrough-scroll">
        <ol className="tape" aria-label="Scores by answer">
          {cols.map(({ t, n }, i) => {
            const scored = t.score_status === "ok" && t.overall != null;
            const h = scored ? Math.max(4, t.overall!) : 0;
            return (
              <li key={t.seq} style={{ "--i": i } as CSSProperties}>
                <a href={`#answer-${t.seq}`} className={scored ? "tape-col" : "tape-col unscored"}
                   aria-label={`${n ? `Question ${n}` : "Follow-up"}, ${skillLabel(t.skill)}: ${scored ? `${Math.round(t.overall!)} of 100` : "not scored"}`}>
                  <span className="tape-score num" aria-hidden>{scored ? Math.round(t.overall!) : "—"}</span>
                  <span className="tape-track" aria-hidden><span className="tape-mark" style={{ height: `${h}%` }} /></span>
                  <span className="tape-n" aria-hidden>{n ?? "f"}</span>
                  <span className="tape-skill" aria-hidden>{skillLabel(t.skill)}</span>
                </a>
              </li>
            );
          })}
        </ol>
        {hasCamera && (
          <div className="traces">
            <Trace label="Eye contact %" values={turns.map((t) => t.signals?.eye_contact_pct ?? null)} />
            <Trace label="Posture" values={turns.map((t) => t.signals?.posture_score ?? null)} />
          </div>
        )}
      </div>
      {turns.some((t) => t.is_followup) && <p className="small muted">“f” marks a follow-up question.</p>}
    </section>
  );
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

/** The candidate's answer with the notes drawn on it. */
function MarkedAnswer({ t, noteOf }: { t: ReportTurn; noteOf: Map<number, number> }) {
  if (!t.answer) return <span className="said muted">No answer was given.</span>;
  const runs = proof(t.answer, {
    evidence: t.criteria.map((c) => c.evidence),
    fillers: t.signals?.fillers ?? null,
    hedges: t.signals?.hedges ?? null,
  });
  return (
    <span className="said">
      {runs.map((r, i) => {
        const pieces = r.pieces.map((p, j) =>
          p.mark === "filler" ? <s key={j} className="filler" title="Filler word">{p.text}</s>
            : p.mark === "hedge" ? <span key={j} className="hedge" title="Hedge">{p.text}</span>
              : <span key={j}>{p.text}</span>);
        if (r.evidence === undefined) return <span key={i}>{pieces}</span>;
        const n = noteOf.get(r.evidence);
        return (
          <mark key={i} className="evidence" aria-describedby={n ? `note-${t.seq}-${n}` : undefined}>
            {pieces}{n && <sup aria-hidden>{n}</sup>}
          </mark>
        );
      })}
    </span>
  );
}

function AnswerSection({ t, n, total }: { t: ReportTurn; n: number; total: number }) {
  // Notes are numbered in reading order: the first highlight in the answer is note 1.
  const noteOf = new Map<number, number>();
  proof(t.answer ?? "", { evidence: t.criteria.map((c) => c.evidence) })
    .forEach((r) => { if (r.evidence !== undefined && !noteOf.has(r.evidence)) noteOf.set(r.evidence, noteOf.size + 1); });
  const ordered = t.criteria.map((c, i) => ({ c, i, k: noteOf.get(i) }))
    .sort((x, y) => (x.k ?? 99) - (y.k ?? 99) || x.i - y.i);
  const s = t.signals;
  const fillers = Object.entries(s?.fillers ?? {});
  const facts = [
    s?.wpm != null && `${Math.round(s.wpm)} words a minute`,
    s && `fillers ${s.filler_rate_pct.toFixed(1)}%${fillers.length ? ` (${fillers.map(([k, v]) => `${k} ×${v}`).join(", ")})` : ""}`,
    s?.eye_contact_pct != null && `eye contact ${Math.round(s.eye_contact_pct)}%`,
    s?.posture_score != null && `posture ${Math.round(s.posture_score)}`,
  ].filter(Boolean) as string[];

  return (
    <section className="answer" id={`answer-${t.seq}`} aria-labelledby={`h${t.seq}`}>
      <header className="answer-head">
        <h3 className="answer-title" id={`h${t.seq}`}>
          {t.is_followup ? `Follow-up to question ${n}` : `Question ${n} of ${total}`}
          <span className="answer-skill">, {skillLabel(t.skill)}</span>
        </h3>
        {t.interrupted && <span className="tag" title="You started answering while the question was being asked">You interrupted</span>}
        <span className="answer-score num">{t.score_status === "failed" ? "Not scored" : t.overall == null ? "—" : `${Math.round(t.overall)} of 100`}</span>
      </header>

      <div className="answer-body">
        <div className="script script-face">
          <p className="line">
            <span className="speaker">
              {t.persona
                ? <span data-testid="asked-by">{t.persona.name}<span className="speaker-title">, {t.persona.title}</span></span>
                : "Interviewer"}
            </span>
            <span className="said" id={`q${t.seq}`}>{t.question}</span>
          </p>
          <p className="line you"><span className="speaker">You</span><MarkedAnswer t={t} noteOf={noteOf} /></p>
        </div>

        <aside className="notes" aria-label={`Notes on ${t.is_followup ? `the follow-up to question ${n}` : `question ${n}`}`}>
          {t.grounding && (
            <p className="grounding" data-testid="grounding">
              Based on {t.grounding_source === "jd" ? "the job description" : "your resume"}: “{t.grounding}”
            </p>
          )}
          {t.score_status === "failed" && (
            <p className="note-failed">This answer could not be scored: the scoring model did not reply. With local models,
              check the Ollama app is running. The other answers still count.</p>
          )}
          {t.criteria.length > 0 && (
            <ol className="criteria">
              {ordered.map(({ c, k }) => {
                const outOf = c.name === "overall" ? 10 : 5;   // the plain baseline judge gives one score out of 10
                return (
                  <li key={c.name} id={k ? `note-${t.seq}-${k}` : undefined}>
                    <span className="criterion">
                      {k ? <span className="note-n">{k}</span> : <span className="note-n none" aria-hidden />}
                      <strong>{criterionLabel(c.name)}</strong>
                      <span className="pips num">
                        {outOf === 5 && [1, 2, 3, 4, 5].map((p) => <i key={p} aria-hidden className={c.score >= p - 0.25 ? "on" : ""} />)}
                        {c.score.toFixed(1)}/{outOf}
                      </span>
                    </span>
                    <span className="reason">{c.reason}</span>
                    {c.evidence && !k && <span className="quote">“{c.evidence}”</span>}
                  </li>
                );
              })}
            </ol>
          )}
        </aside>
      </div>

      {(t.feedback || t.model_answer_hint || facts.length > 0) && (
        <div className="answer-after">
          {t.feedback && <p className="feedback">{t.feedback}</p>}
          {t.model_answer_hint && (<><h4>A stronger answer would</h4><p>{t.model_answer_hint}</p></>)}
          {facts.length > 0 && <p className="small muted">In this answer: {facts.join(", ")}.</p>}
        </div>
      )}
    </section>
  );
}

export default function ReportPage() {
  const ready = useRequireAuth();
  const { id } = useParams<{ id: string }>();
  const [data, setData] = useState<Report | null>(null);
  const [session, setSession] = useState<SessionState | null>(null);
  const [tone, setTone] = useState<SessionEmotion | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!ready) return;
    let stop = false;
    api.session(id).then((s) => { if (!stop) setSession(s); }).catch(() => undefined);
    const load = async () => {
      try {
        const r = await api.report(id);
        if (stop) return;
        setData(r);
        if (r.status !== "completed") setTimeout(load, 3000);
        else api.emotion(id).then((e) => { if (!stop) setTone(e); });
      } catch (e) {
        setError(e instanceof Error ? e.message : "unknown error");
      }
    };
    load();
    return () => { stop = true; };
  }, [ready, id]);

  if (!ready) return null;
  if (error) {
    return (
      <main className="page">
        <div className="failure" role="alert">
          <h1>This report could not be opened</h1>
          <p>{error}</p>
          <p>A report opens only for the account that took the interview. Check you are signed in as that account,
            then reload the page, or <Link href="/dashboard">go to your interviews</Link>.</p>
        </div>
      </main>
    );
  }
  if (!data) return <main className="page"><p className="loading">Loading your report…</p></main>;
  if (data.status !== "completed" || !data.report) {
    const scored = data.turns.filter((t) => ["ok", "failed", "no_answer"].includes(t.score_status)).length;
    return (
      <main className="page scoring">
        <h1>Scoring your interview</h1>
        <p className="sub">{scored} of {data.turns.length} answers scored. On a laptop this can take a minute or two; the
          report opens here when it is ready.</p>
        <div className="bar" role="progressbar" aria-label="Answers scored" aria-valuemin={0}
             aria-valuemax={data.turns.length} aria-valuenow={scored}>
          <span style={{ width: `${(100 * scored) / Math.max(data.turns.length, 1)}%` }} />
        </div>
        <p className="help" style={{ marginTop: 16 }}>Still at 0 after a few minutes? The scoring model is not replying.
          With local models, start the Ollama app; with an API, check its key in <code>.env</code>. Then reload this page.</p>
      </main>
    );
  }

  const r = data.report;
  const criteria = Object.entries(r.criteria).map(([name, v]) => ({ name: criterionLabel(name), value: v }));
  const judge = data.models_used?.judge?.active;
  const total = data.turns.filter((t) => !t.is_followup).length;
  let main = 0;

  return (
    <main className="page-wide report">
      <header className="report-head">
        <div>
          <h1>Interview report</h1>
          <p className="report-meta">{metaLine(session, data.turns.length)}</p>
        </div>
        <DownloadPdf id={id} />
      </header>

      <div className="verdict">
        <p className="verdict-score">
          {r.overall == null
            ? <>This interview was <span data-testid="overall-score">not scored</span>.</>
            : <>You scored <span className="num" data-testid="overall-score">{fmt(r.overall)}</span> of 100.</>}
        </p>
        <p className="verdict-summary">{r.summary}</p>
      </div>

      {data.turns.length > 0 && <RunThrough turns={data.turns} />}

      <div className="next-grid">
        <section aria-labelledby="next-title" className="next">
          <h2 id="next-title">{r.practice_next.length > 0 ? "Practise next" : "Next step"}</h2>
          <ol className="practice">
            {r.practice_next.map((p) => (
              <li key={p.skill}><strong>{p.skill}</strong><p className="why">{p.why}</p><p className="how">{p.how}</p></li>
            ))}
          </ol>
          <div className="row next-actions">
            <Link className="btn btn-primary" href="/sessions/new">Start a practice interview</Link>
            <Link href="/dashboard">See your practice plan</Link>
          </div>
          {r.strengths.length > 0 && (
            <>
              <h3 className="went-well">What went well</h3>
              <ul className="strengths">{r.strengths.map((s) => <li key={s}>{s}</li>)}</ul>
            </>
          )}
        </section>

        {criteria.length > 0 && (
          <section aria-labelledby="rubric-title" className="rubric">
            <h2 id="rubric-title">Rubric averages</h2>
            <p className="help" style={{ marginTop: 0 }}>Each answer is scored from 1 to 5 on these. The bars are your averages.</p>
            <ul className="rubric-bars">
              {criteria.map((c) => (
                <li key={c.name}>
                  <span className="rubric-name">{c.name}</span>
                  <span className="rubric-track" aria-hidden><span style={{ width: `${(c.value / 5) * 100}%` }} /></span>
                  <span className="rubric-value num">{c.value.toFixed(1)}</span>
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>

      <section aria-labelledby="came-across-title">
        <h2 id="came-across-title">How you came across</h2>
        <dl className="measures">
          <div><dt>Pace</dt><dd className="num">{r.speech.avg_wpm == null ? "—" : `${Math.round(r.speech.avg_wpm)} wpm`}</dd><dd>{paceTip(r.speech.avg_wpm)}</dd></div>
          <div><dt>Filler words</dt><dd className="num">{fmt(r.speech.filler_rate_pct, 1, "%")}</dd><dd>{fillerTip(r.speech.filler_rate_pct)}</dd></div>
          <div data-testid="eye-contact"><dt>Eye contact</dt><dd className="num">{fmt(r.speech.eye_contact_pct, 0, "%")}</dd><dd>{eyeContactTip(r.speech.eye_contact_pct)}</dd></div>
          <div data-testid="posture"><dt>Posture</dt><dd className="num">{fmt(r.speech.posture_score)}</dd><dd>{postureTip(r.speech.posture_score, r.speech.fidget_index)}</dd></div>
        </dl>
      </section>

      {tone && <VoiceTone data={tone} />}

      {data.coding && <CodingSection c={data.coding} />}

      <section aria-labelledby="answers-title" className="answers">
        <h2 id="answers-title">Question by question</h2>
        <ul className="key" aria-label="How to read the marks">
          <li><mark className="evidence">Highlighted</mark> words are what a score was based on; the number points to its note.</li>
          <li><s className="filler">Struck</s> words are filler words the speech analysis counted.</li>
          <li><span className="hedge">Dotted</span> words are hedges, such as “kind of” or “I guess”.</li>
        </ul>
        {data.turns.map((t) => <AnswerSection key={t.seq} t={t} n={t.is_followup ? main : ++main} total={total} />)}
      </section>

      <div className="form-actions">
        <Link className="btn btn-primary" href="/sessions/new">Start another practice interview</Link>
        <Link className="btn" href="/dashboard">See your progress</Link>
      </div>
      {(data.usage.calls > 0 || data.latency.turns > 0) && (
        <p className="fineprint" data-testid="usage" style={{ marginTop: 32 }}>
          {data.usage.calls > 0 && <>Model usage: {(data.usage.prompt_tokens + data.usage.completion_tokens).toLocaleString()} tokens in{" "}
            {data.usage.calls} calls · cost {formatCost(data.usage)}</>}
          {data.latency.turns > 0 && <>{data.usage.calls > 0 ? " · reply time" : "Reply time"} median {seconds(data.latency.median_ms)}, p95 {seconds(data.latency.p95_ms)}
            {data.latency.first_word_median_ms != null && <> (first word after {seconds(data.latency.first_word_median_ms)})</>}</>}
        </p>
      )}
      <p className="fineprint">
        Scored by {judge ?? "the judge model"} against a rubric; quotes are checked against your words.
        {r.failed_turns.length > 0 && ` ${r.failed_turns.length} answer(s) could not be scored and are left out of the averages.`}
      </p>
    </main>
  );
}
