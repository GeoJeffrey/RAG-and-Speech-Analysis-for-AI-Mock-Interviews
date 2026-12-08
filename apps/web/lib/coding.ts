/** Coding round (CODING_ROUND=1 on the API): types, calls and display helpers. */
import { request } from "./api";

export type Language = "python" | "javascript";

export interface CodingConfig { enabled: boolean; sandbox: "docker" | "subprocess"; languages: Language[]; sandbox_note: string | null }

export interface Example { args: unknown[]; expected: unknown; explanation?: string }

export interface Problem {
  id: string; title: string; difficulty: "easy" | "medium" | "hard"; topic: string; minutes: number;
  statement: string; function: Record<Language, string>; starter: Record<Language, string>;
  examples: Example[]; hidden_tests: number;
}

export interface CaseResult {
  i: number; ok: boolean; hidden: boolean; got?: unknown; error?: string | null; ms?: number | null;
  stdout?: string; args?: unknown[]; expected?: unknown;
}

export interface RunResult {
  status: "ok" | "compile_error" | "timeout" | "memory_limit" | "error";
  sandbox: string; passed: number; total: number; runtime_ms: number; message: string; cases: CaseResult[];
}

export interface Review {
  approach: string; time_complexity: string; space_complexity: string; edge_cases: string[]; follow_up: string;
  scores: { approach: number; complexity: number; clarity: number };
}

export interface Attempt {
  id: string; problem: Problem; language: Language; code: string | null;
  status: "open" | "reviewing" | "reviewed" | "review_failed";
  sandbox: string | null; run_status: RunResult["status"] | null; tests_passed: number | null; tests_total: number | null;
  cases: CaseResult[] | null; message: string | null; review: Review | null;
  scores: { correctness: number; approach?: number; complexity?: number; clarity?: number; overall: number | null } | null;
  elapsed_s: number | null;
}

export const coding = {
  /** null when the coding round is switched off (the API answers 404). */
  async config(): Promise<CodingConfig | null> {
    try { return await request<CodingConfig>("/coding/config"); } catch { return null; }
  },
  start: (difficulty?: Problem["difficulty"]) =>
    request<Attempt>("/coding/attempts", { method: "POST", body: JSON.stringify({ difficulty: difficulty ?? null }) }),
  get: (id: string) => request<Attempt>(`/coding/attempts/${id}`),
  run: (id: string, language: Language, code: string) =>
    request<RunResult>(`/coding/attempts/${id}/run`, { method: "POST", body: JSON.stringify({ language, code }) }),
  submit: (id: string, language: Language, code: string, elapsed_s: number) =>
    request<Attempt>(`/coding/attempts/${id}/submit`, { method: "POST", body: JSON.stringify({ language, code, elapsed_s }) }),
};

/** 125 -> "2:05"; negative (over time) -> "-0:30". */
export function clock(seconds: number): string {
  const sign = seconds < 0 ? "-" : "";
  const s = Math.abs(Math.trunc(seconds));
  return `${sign}${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** A one-line verdict for a run. */
export function runSummary(r: Pick<RunResult, "status" | "passed" | "total" | "message">): string {
  switch (r.status) {
    case "compile_error": return "Your code did not run: " + r.message;
    case "timeout": return `Time limit reached (5 s). ${r.passed} of ${r.total} tests passed.`;
    case "memory_limit": return `Memory limit reached (128 MB). ${r.passed} of ${r.total} tests passed.`;
    case "error": return `The program stopped: ${r.message}`;
    default: return r.passed === r.total ? `All ${r.total} tests passed.` : `${r.passed} of ${r.total} tests passed.`;
  }
}

/** Show values as the candidate would write them in the chosen language. */
export function show(value: unknown, language: Language): string {
  if (language === "javascript") return JSON.stringify(value) ?? "undefined";
  const py = (v: unknown): string => {
    if (v === null || v === undefined) return "None";
    if (typeof v === "boolean") return v ? "True" : "False";
    if (Array.isArray(v)) return `[${v.map(py).join(", ")}]`;
    if (typeof v === "object") return `{${Object.entries(v as Record<string, unknown>).map(([k, x]) => `${JSON.stringify(k)}: ${py(x)}`).join(", ")}}`;
    return JSON.stringify(v);
  };
  return py(value);
}
