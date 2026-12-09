"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { isSignedIn } from "@/lib/api";

const FACTS: [string, string][] = [
  ["It runs on your laptop.", "The interviewer and the scoring use local models. Nothing leaves your computer unless you add an API key."],
  ["Questions come from your resume and the job.", "Add both, and each question is written for that role and the work you have done."],
  ["The notes quote what you said.", "Every score points to the words in your answer that earned it, with a stronger answer to compare."],
];

/** How the report marks an answer: the same markup the report uses, with words from the fictional demo interview. */
function Specimen() {
  return (
    <figure className="specimen" aria-labelledby="specimen-caption">
      <div className="script script-face">
        <p className="line">
          <span className="speaker">Interviewer</span>
          <span className="said">You fixed a slow query on the orders table with an index. How did you find the problem?</span>
        </p>
        <p className="line you">
          <span className="speaker">You</span>
          <span className="said">
            The tracking page was slow, <s className="filler">so</s> I looked at the logs. I ran it with EXPLAIN
            and <mark className="evidence">it was doing a sequential scan on orders<sup aria-hidden>1</sup></mark>. I added
            an index on driver id and <mark className="evidence">the page went down to about 50 milliseconds<sup aria-hidden>2</sup></mark>.
          </span>
        </p>
      </div>
      <ol className="criteria specimen-notes">
        <li><span className="criterion"><span className="note-n">1</span><strong>Correctness</strong>
          <span className="pips num"><i className="on" /><i className="on" /><i className="on" /><i className="on" /><i />4.0/5</span></span>
          <span className="reason">Correct diagnosis.</span></li>
        <li><span className="criterion"><span className="note-n">2</span><strong>Application</strong>
          <span className="pips num"><i className="on" /><i className="on" /><i className="on" /><i className="on" /><i />4.0/5</span></span>
          <span className="reason">Measured the effect.</span></li>
      </ol>
      <figcaption id="specimen-caption">How the report marks an answer: highlighted words earned a score, struck words are
        fillers. The candidate is fictional.</figcaption>
    </figure>
  );
}

export default function Home() {
  const [signedIn, setSignedIn] = useState(false);
  useEffect(() => setSignedIn(isSignedIn()), []);

  return (
    <main className="landing">
      <div className="landing-top">
        <div className="landing-intro">
          <h1>Practise a job interview as a real video call, then read notes on what you said.</h1>
          <p className="lede">For students and early-career engineers. A practice run with a spoken interviewer, and a
            report you can act on before the real one.</p>
          <div className="actions">
            {signedIn ? (
              <>
                <Link className="btn btn-primary" href="/sessions/new">Start a practice interview</Link>
                <Link className="btn" href="/dashboard">See your progress</Link>
              </>
            ) : (
              <>
                <Link className="btn btn-primary" href="/login?mode=register">Create an account</Link>
                <Link className="btn" href="/login">Sign in</Link>
              </>
            )}
          </div>
          <ul className="facts">
            {FACTS.map(([title, text]) => <li key={title}><strong>{title}</strong> {text}</li>)}
          </ul>
        </div>
        <Specimen />
      </div>
      <figure className="shot">
        {/* A real screenshot of the call room, taken by npm run screenshots. */}
        <img src="/landing/call-room.png" width={1440} height={900}
             alt="The interview call: two interviewers, Priya Shah and Arjun Mehta, with the current question as a caption and the answer controls below." />
        <figcaption>The interview itself: a panel round in progress, with the question spoken aloud and shown as a caption.</figcaption>
      </figure>
    </main>
  );
}
