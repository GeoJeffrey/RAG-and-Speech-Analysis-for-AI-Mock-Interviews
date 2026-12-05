"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { isSignedIn } from "@/lib/api";

const FACTS: [string, string][] = [
  ["Runs on your laptop.", "The interviewer and the scoring use local models. Nothing leaves your computer unless you add an API key."],
  ["Questions come from your resume and the job.", "Paste both, and each question is written for that role and the work you have done."],
  ["Feedback quotes what you said.", "Every score points to the words in your answer that earned it, with a stronger answer to compare."],
];

export default function Home() {
  const [signedIn, setSignedIn] = useState(false);
  useEffect(() => setSignedIn(isSignedIn()), []);

  return (
    <main className="page landing">
      <h1>Practise a job interview as a real video call, then read feedback on what you said.</h1>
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
      <figure className="shot">
        {/* A real screenshot of the call room, taken by npm run screenshots. */}
        <img src="/landing/call-room.png" width={1440} height={900}
             alt="The interview call: two interviewers, Priya Shah and Arjun Mehta, with the current question as a caption and the answer controls below." />
        <figcaption>A panel interview in progress. The question is spoken aloud and shown as a caption.</figcaption>
      </figure>
      <ul className="facts">
        {FACTS.map(([title, text]) => <li key={title}><strong>{title}</strong> <span>{text}</span></li>)}
      </ul>
    </main>
  );
}
