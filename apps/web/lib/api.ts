/**
 * Typed client for the interview API. Tokens live in localStorage; a 401
 * triggers one refresh attempt, then the user is sent to /login.
 */
export const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

// ── types ────────────────────────────────────────────────────────────────────
export type RoundType = "mixed" | "technical" | "hr" | "stress" | "panel";

/** Panel round interviewer (data/personas.yaml). */
export interface Persona {
  id: string;
  name: string;
  title: string;
  voice_hint?: { lang?: string; names?: string[] };
}
/** Experiment switches, fixed per session: no retrieved context, or the plain 1-10 baseline judge. */
export type RetrievalMode = "hybrid" | "none";
export type JudgeMode = "rubric" | "plain";
/** "generated": questions written for this role/JD/resume (default); "bank": hand-written baseline. */
export type QuestionSource = "generated" | "bank";

export interface Me { id: string; email: string; name: string; target_role: string; level: string;
                     study_consent_version?: string | null }

/** Research study (GET /study): whether consent is needed, and the text to show. */
export interface StudyInfo { enabled: boolean; consent_version: string; consent_text: string; consented: boolean }

export interface DocumentInfo {
  id: string;
  kind: "resume" | "jd";
  filename: string;
  status: "pending" | "ready" | "failed";
  error: string | null;
  skills: { id: string; weight: number; evidence: string[] }[] | null;
  created_at: string;
  preview: string | null;
}

export interface Turn {
  id: number;
  seq: number;
  skill: string;
  question_type: string;
  is_followup: boolean;
  question_text: string;
  persona?: Persona | null;
}

export interface SkillGap {
  coverage: number;
  required: { id: string; name: string; weight: number }[];
  matched: string[];
  missing: { id: string; name: string; evidence: string[] }[];
}

export interface SessionStart { session_id: string; skill_gap: SkillGap; first_turn: Turn }

export interface SessionState {
  id: string;
  status: "active" | "scoring" | "completed";
  round_type: RoundType;
  role_title: string;
  max_questions: number;
  retrieval_mode: RetrievalMode;
  judge_mode: JudgeMode;
  question_source: QuestionSource;
  started_at: string | null;
  /** Panel round: both interviewers; [] for a single interviewer. */
  interviewers: Persona[];
  skill_gap: SkillGap | null;
  turns: (Turn & { answer_text: string | null })[];
  open_turn: Turn | null;
  /** The coding question: a snapshot while it is open (live page restores it), else just its stage. */
  coding?: ({ stage: string; include?: boolean } & Partial<import("./live").CodingSnapshot>) | null;
}

export interface CameraSignals {
  eye_contact_pct?: number | null;
  posture_score?: number | null;
  fidget_index?: number | null;
}

export interface AnswerResult {
  done: boolean;
  next_turn: Turn | null;
  progress: { asked: number; total: number };
  transcript?: string | null;
}

export interface Criterion { name: string; score: number; evidence: string; reason: string }

export interface ReportTurn {
  seq: number;
  skill: string;
  question_type: string;
  is_followup: boolean;
  question: string;
  answer: string | null;
  score_status: "pending" | "scoring" | "ok" | "failed" | "no_answer";
  overall: number | null;
  confidence: number | null;
  feedback: string | null;
  model_answer_hint: string | null;
  persona: Persona | null;
  interrupted: boolean;
  question_source: "generated" | "bank" | "fallback";
  /** Exact resume / job-description words the question was based on (verified), if any. */
  grounding: string | null;
  grounding_source: "resume" | "jd" | null;
  criteria: Criterion[];
  signals: {
    wpm: number | null;
    filler_rate_pct: number;
    fillers: Record<string, number> | null;
    hedges: Record<string, number> | null;
    pause_count: number | null;
    eye_contact_pct: number | null;
    posture_score: number | null;
    fidget_index: number | null;
  } | null;
}

export interface Report {
  status: "active" | "scoring" | "completed";
  overall: number | null;
  skill_gap: SkillGap | null;
  models_used: Record<string, { active: string | null; mode: string }> | null;
  retrieval_mode: RetrievalMode;
  judge_mode: JudgeMode;
  question_source: QuestionSource;
  usage: Usage;
  latency: Latency;
  report: null | {
    overall: number | null;
    criteria: Record<string, number>;
    speech: {
      avg_wpm: number | null;
      filler_rate_pct: number | null;
      long_pauses: number;
      eye_contact_pct: number | null;
      posture_score: number | null;
      fidget_index: number | null;
      pitch_variation_st: number | null;
    };
    skills: Record<string, number>;
    summary: string;
    strengths: string[];
    practice_next: { skill: string; why: string; how: string }[];
    failed_turns: number[];
  };
  /** The coding question, when the interview had one (scored apart from the answers). */
  coding?: CodingReport | null;
  turns: ReportTurn[];
}

export interface CodingReport {
  problem: { id: string; title: string | null; difficulty: string | null; statement: string | null; topic: string | null };
  language: string; code: string | null; status: string; time_used_s: number | null; time_limit_s: number | null;
  ended_reason: string | null; tests_passed: number | null; tests_total: number | null; run_status: string | null;
  sandbox: string | null; hints_used: number; hints: { n: number; text: string }[];
  clarifications: { q: string; a: string }[];
  scores: { correctness?: number; approach?: number; complexity?: number; clarity?: number; communication?: number; overall: number | null } | null;
  review: { works?: string; approach?: string; time_complexity?: string; space_complexity?: string; improve?: string;
            edge_cases?: string[]; stronger_approach?: string } | null;
  spoken_review: string | null; follow_up: string | null; follow_up_answer: string | null;
}

export interface SessionSummary {
  id: string;
  role_title: string;
  round_type: RoundType;
  status: string;
  overall_score: number | null;
  started_at: string;
  ended_at: string | null;
}

/** One weak skill on the practice plan (spaced repetition: reviews after 1, 3, 7 and 14 days). */
export interface PracticeItem {
  skill: string;
  name: string;
  review: number;            // the review that comes next, 1-4
  reviews_total: number;
  interval_days: number;
  due_at: string;
  due: boolean;
  mastery: number | null;
  reviews_done: number;
  source_session_id: string | null;
}

export interface PracticePlan {
  items: PracticeItem[];
  completed: number;
  intervals_days: number[];
}

export interface TurnEmotion {
  seq: number; label: string; indicator: "calm" | "nervous" | "confident";
  indicator_probs: Record<string, number>; probs: Record<string, number>; analysed_s: number;
}
export interface SessionEmotion { note: string; turns: TurnEmotion[] }

export interface Progress {
  sessions: { id: string; at: string; overall: number | null; round_type: string }[];
  skills: { id: string; name: string; history: { at: string; mastery: number; sd: number }[] }[];
  recommendation: { focus_skills: { id: string; name: string; mastery: number }[]; round_type: string; note: string };
}

/** Model calls, tokens and cost (local models cost 0; cost_complete is false when an API model had no price). */
export interface Usage {
  calls: number;
  failed_calls: number;
  prompt_tokens: number;
  completion_tokens: number;
  cost_usd: number;
  cost_inr: number;
  cost_complete: boolean;
  by_role: Record<string, { calls: number; tokens: number; latency_ms_median: number | null }>;
}

export interface Latency {
  turns: number;
  median_ms: number | null;
  p95_ms: number | null;
  first_word_median_ms: number | null;
  first_word_p95_ms: number | null;
}

export type ModelsInUse = Record<string, { active: string | null; candidates: string[]; mode: string }>;

// ── token storage ────────────────────────────────────────────────────────────
const ACCESS = "ie_access";
const REFRESH = "ie_refresh";

export function isSignedIn(): boolean {
  return typeof window !== "undefined" && !!localStorage.getItem(ACCESS);
}

function saveTokens(t: { access_token: string; refresh_token: string }) {
  localStorage.setItem(ACCESS, t.access_token);
  localStorage.setItem(REFRESH, t.refresh_token);
}

export function signOut() {
  localStorage.removeItem(ACCESS);
  localStorage.removeItem(REFRESH);
}

/** The current access token (for the live WebSocket, which cannot send headers). */
export function accessToken(): string | null {
  return typeof window !== "undefined" ? localStorage.getItem(ACCESS) : null;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function tryRefresh(): Promise<boolean> {
  const refresh = localStorage.getItem(REFRESH);
  if (!refresh) return false;
  const res = await fetch(`${API_URL}/auth/refresh`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: refresh }),
  });
  if (!res.ok) return false;
  saveTokens(await res.json());
  return true;
}

export async function request<T>(path: string, init: RequestInit = {}, retry = true): Promise<T> {
  const res = await send(path, init, retry);
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

/** A file from the API (signed in), with the name the server gave it. */
async function download(path: string, fallbackName: string): Promise<{ blob: Blob; filename: string }> {
  const res = await send(path);
  const match = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") ?? "");
  return { blob: await res.blob(), filename: match?.[1] ?? fallbackName };
}

/** Fetch with the access token; refresh it once on 401; throw ApiError on failure. */
async function send(path: string, init: RequestInit = {}, retry = true): Promise<Response> {
  const headers = new Headers(init.headers);
  const token = typeof window !== "undefined" ? localStorage.getItem(ACCESS) : null;
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");

  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, { ...init, headers });
  } catch {
    throw new ApiError(0, "Cannot reach the app's server at " + API_URL + ". Start it with scripts/start (or check it is still running), then try again.");
  }
  if (res.status === 401 && retry && (await tryRefresh())) return send(path, init, false);
  if (res.status === 401) {
    signOut();
    if (typeof window !== "undefined" && !window.location.pathname.startsWith("/login")) window.location.href = "/login";
  }
  if (!res.ok) {
    let message = res.statusText;
    try {
      const body = await res.json();
      message = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body);
    } catch { /* not JSON */ }
    throw new ApiError(res.status, message);
  }
  return res;
}

const json = (body: unknown) => JSON.stringify(body);

// ── endpoints ────────────────────────────────────────────────────────────────
export const api = {
  async register(email: string, password: string, name: string, consent: boolean) {
    saveTokens(await request("/auth/register", { method: "POST", body: json({ email, password, name, consent }) }, false));
  },
  async login(email: string, password: string) {
    saveTokens(await request("/auth/login", { method: "POST", body: json({ email, password }) }, false));
  },
  /** Sign in or up with a Google ID token (Google Identity Services). */
  async google(credential: string, consent: boolean) {
    saveTokens(await request("/auth/google", { method: "POST", body: json({ credential, consent }) }, false));
  },
  authConfig: () => request<{ google_client_id: string | null }>("/auth/config", {}, false),
  me: () => request<Me>("/me"),
  study: () => request<StudyInfo>("/study"),
  giveConsent: (version: string) =>
    request<StudyInfo>("/study/consent", { method: "POST", body: JSON.stringify({ version, agree: true }) }),
  updateMe: (patch: Partial<Pick<Me, "name" | "target_role" | "level">>) =>
    request<Me>("/me", { method: "PATCH", body: json(patch) }),
  exportData: () => request<unknown>("/me/data"),
  deleteAccount: () => request<void>("/me/data", { method: "DELETE" }),
  models: () => request<ModelsInUse>("/models"),
  usage: () => request<Usage & { sessions: number }>("/models/usage"),

  documents: () => request<DocumentInfo[]>("/documents"),
  document: (id: string) => request<DocumentInfo>(`/documents/${id}`),
  uploadDocument(kind: "resume" | "jd", file: File) {
    const form = new FormData();
    form.append("kind", kind);
    form.append("file", file);
    return request<DocumentInfo>("/documents", { method: "POST", body: form });
  },
  pasteDocument: (kind: "resume" | "jd", text: string, title: string) =>
    request<DocumentInfo>("/documents/text", { method: "POST", body: json({ kind, text, title }) }),
  deleteDocument: (id: string) => request<void>(`/documents/${id}`, { method: "DELETE" }),

  startSession: (body: {
    resume_id: string; jd_id: string; role_title: string; round_type: RoundType; max_questions: number;
    retrieval_mode?: RetrievalMode; judge_mode?: JudgeMode; question_source?: QuestionSource;
    include_coding?: boolean; coding_language?: "python" | "javascript";
  }) =>
    request<SessionStart>("/sessions", { method: "POST", body: json(body) }),
  session: (id: string) => request<SessionState>(`/sessions/${id}`),
  practice: () => request<PracticePlan>("/practice"),
  startPractice: (skill: string) =>
    request<SessionStart>(`/practice/${encodeURIComponent(skill)}/start`, { method: "POST" }),
  sessions: () => request<SessionSummary[]>("/sessions"),
  /** Camera numbers (eye contact, posture, fidgeting) travel with the answer; video never does. */
  answerText: (id: string, text: string, signals: CameraSignals = {}) =>
    request<AnswerResult>(`/sessions/${id}/answer`, {
      method: "POST",
      body: json({ text, ...signals }),
    }),
  answerAudio(id: string, audio: Blob, signals: CameraSignals = {}) {
    const form = new FormData();
    form.append("audio", audio, "answer.webm");
    for (const [k, v] of Object.entries(signals)) if (v != null) form.append(k, String(v));
    return request<AnswerResult>(`/sessions/${id}/answer/audio`, { method: "POST", body: form });
  },
  endSession: (id: string) => request<{ status: string }>(`/sessions/${id}/end`, { method: "POST" }),
  report: (id: string) => request<Report>(`/sessions/${id}/report`),
  reportPdf: (id: string) => download(`/sessions/${id}/report.pdf`, "interview-report.pdf"),
  progress: () => request<Progress>("/progress"),
  /** Voice emotion estimates (VOICE_EMOTION=1); null when the feature is switched off. */
  async emotion(id: string): Promise<SessionEmotion | null> {
    try { return await request<SessionEmotion>(`/sessions/${id}/emotion`); } catch { return null; }
  },
};

/** Display names from data/skills.yaml (and rubric criteria); anything else is tidied up. */
const SKILL_NAMES: Record<string, string> = {
  python: "Python", java: "Java", javascript: "JavaScript", typescript: "TypeScript", cpp: "C++", csharp: "C#", go: "Go",
  sql: "SQL", dsa: "Data structures and algorithms", oop: "Object-oriented design", os: "Operating systems",
  networking: "Computer networks", dbms: "Database design", backend: "Backend development",
  frontend: "Frontend development", system_design: "System design", cloud: "Cloud platforms", devops: "DevOps and CI/CD",
  testing: "Testing", git: "Git and version control", security: "Security", ml: "Machine learning", dl: "Deep learning",
  nlp: "NLP", cv: "Computer vision", llm: "LLMs and GenAI", data_analysis: "Data analysis", mlops: "MLOps",
  teamwork: "Teamwork", communication: "Communication", leadership: "Leadership", problem_solving: "Problem solving",
  ownership: "Ownership and initiative", adaptability: "Adaptability",
};
/** Rubric criteria keep their own short names (e.g. "ownership", not the skill "Ownership and initiative"). */
export const criterionLabel = (name: string) => name.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
export const skillLabel = (id: string) =>
  SKILL_NAMES[id] ?? id.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
