"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { isSignedIn } from "@/lib/api";

const FEATURES = [
  ["Grounded in your resume", "Questions come from the skills a job asks for and the projects on your resume, found with hybrid search."],
  ["Adapts as you answer", "Each skill has a level and an uncertainty; the next question targets what is still unclear, at the right difficulty."],
  ["Scored on a rubric", "Every answer is scored per criterion with quotes from what you said, and a model answer to compare."],
  ["Speech feedback", "Pace, pauses, filler words and hedges from your spoken answers, transcribed on your own machine."],
];

export default function Home() {
  const [signedIn, setSignedIn] = useState(false);
  useEffect(() => setSignedIn(isSignedIn()), []);

  return (
    <main className="page">
      <h1 style={{ fontSize: 36, marginTop: 24 }}>Practise interviews that adapt to you</h1>
      <p className="sub" style={{ fontSize: 17, maxWidth: 640 }}>
        Upload your resume and a job description, answer by voice or text, and get rubric-based scores,
        speech feedback and a plan for what to practise next. Runs on local models; no data leaves your
        machine unless you add an API key.
      </p>
      <div className="row" style={{ marginBottom: 36 }}>
        {signedIn ? (
          <>
            <Link className="btn btn-primary" href="/sessions/new">Start an interview</Link>
            <Link className="btn" href="/dashboard">See my progress</Link>
          </>
        ) : (
          <>
            <Link className="btn btn-primary" href="/login?mode=register">Create an account</Link>
            <Link className="btn" href="/login">Sign in</Link>
          </>
        )}
      </div>
      <div className="grid grid-2">
        {FEATURES.map(([title, text]) => (
          <div className="card" key={title}>
            <h3>{title}</h3>
            <p className="muted small" style={{ margin: 0, lineHeight: 1.6 }}>{text}</p>
          </div>
        ))}
      </div>
    </main>
  );
}
