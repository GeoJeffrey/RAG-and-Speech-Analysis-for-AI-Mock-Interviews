// Load test: concurrent mock interviews against the API (docs/SCALING.md).
//
//   k6 run -e API=http://127.0.0.1:8001 -e VUS=50 -e DURATION=60s load/k6_interview.js
//
// Each virtual user signs up, pastes a resume and a job description, waits until both are read,
// starts a 4-question interview, answers every question in text, and opens the report.
// Run it against an API that uses the fake model server (tests/fake_llm_server.py), a separate
// database and a separate port: load/run_load_test.ps1 sets all of that up. It never needs a
// model key or the GPU, and never touches the study database.
import http from "k6/http";
import { check, sleep, fail } from "k6";
import { Trend, Counter } from "k6/metrics";

const API = __ENV.API || "http://127.0.0.1:8001";
const QUESTIONS = Number(__ENV.QUESTIONS || 4);
const VUS = Number(__ENV.VUS || 50);
const DURATION = __ENV.DURATION || "60s";
const STEPS = ["register", "document", "document_status", "start", "answer", "report"];

// One load level per run: VUS users, each running interviews back to back for DURATION.
// run_load_test.ps1 runs 10, 25 and 50 users in turn, one table row each.
export const options = {
  scenarios: {
    interviews: { executor: "constant-vus", vus: VUS, duration: DURATION, gracefulStop: "60s" },
  },
  // The per-step thresholds are loose on purpose: they make k6 report each step's latency separately.
  thresholds: Object.assign({ http_req_failed: ["rate<0.05"] },
    ...STEPS.map((s) => ({ [`http_req_duration{step:${s}}`]: ["p(95)<60000"] }))),
  summaryTrendStats: ["avg", "med", "p(90)", "p(95)", "max", "count"],
};

const interviewTime = new Trend("interview_seconds", false);
const interviews = new Counter("interviews_completed");

const RESUME = `# Asha Kumar
## Skills
Python, FastAPI, PostgreSQL, Docker, React
## Experience
Built a REST API in FastAPI serving 5,000 users; added caching that cut latency by 40%.`;
const JD = `Backend Engineer
Requirements: Python, REST APIs, SQL, system design.
Nice to have: AWS. Good communication.`;
const ANSWER = "I designed the schema, wrote the FastAPI endpoints and added tests for the caching layer, " +
  "which cut the p95 latency from 300 to 180 milliseconds.";

const params = (token, step) => ({
  headers: Object.assign({ "Content-Type": "application/json" }, token ? { Authorization: `Bearer ${token}` } : {}),
  tags: { step },
});

function post(path, body, token, step) {
  return http.post(`${API}${path}`, JSON.stringify(body), params(token, step));
}

function get(path, token, step) {
  return http.get(`${API}${path}`, params(token, step));
}

function waitReady(id, token) {
  for (let i = 0; i < 60; i++) {
    const r = get(`/documents/${id}`, token, "document_status");
    if (r.status === 200 && r.json("status") === "ready") return true;
    if (r.status === 200 && r.json("status") === "failed") return false;
    sleep(0.5);
  }
  return false;
}

export default function () {
  const started = Date.now();
  const email = `load-${__VU}-${__ITER}-${Math.random().toString(36).slice(2, 8)}@example.com`;
  const reg = post("/auth/register", { email, password: "password123", consent: true }, null, "register");
  if (!check(reg, { "registered": (r) => r.status === 201 })) { sleep(1); return; }
  const token = reg.json("access_token");

  const resume = post("/documents/text", { kind: "resume", text: RESUME, title: "Resume" }, token, "document");
  const jd = post("/documents/text", { kind: "jd", text: JD, title: "JD" }, token, "document");
  if (!check(resume, { "resume saved": (r) => r.status === 201 || r.status === 200 })
      || !check(jd, { "jd saved": (r) => r.status === 201 || r.status === 200 })) { sleep(1); return; }
  if (!waitReady(resume.json("id"), token) || !waitReady(jd.json("id"), token)) { fail("documents never became ready"); }

  const start = post("/sessions", { resume_id: resume.json("id"), jd_id: jd.json("id"), max_questions: QUESTIONS },
                     token, "start");
  if (!check(start, { "interview started": (r) => r.status === 201 })) { sleep(1); return; }
  const sid = start.json("session_id");

  let done = false;
  for (let i = 0; i < QUESTIONS + 4 && !done; i++) {
    sleep(1 + Math.random());                       // a little "thinking" time between turns
    const r = post(`/sessions/${sid}/answer`, { text: ANSWER }, token, "answer");
    if (!check(r, { "answer accepted": (x) => x.status === 200 })) return;
    done = r.json("done");
  }
  for (let i = 0; i < 40; i++) {                     // the report is built in the background
    const r = get(`/sessions/${sid}/report`, token, "report");
    if (r.status === 200 && r.json("status") === "completed") {
      interviews.add(1);
      interviewTime.add((Date.now() - started) / 1000);
      return;
    }
    sleep(1);
  }
}
