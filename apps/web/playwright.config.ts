/**
 * Browser test of a full interview against the real API and web app, with a
 * fake OpenAI-compatible model server (tests/fake_llm_server.py) so results
 * are deterministic and no GPU or API key is needed.
 *
 *   cd apps/web && npx playwright install chromium && npm run e2e
 *
 * Python: uses the repo's .venv if there is one, else `python`; override with
 * E2E_PYTHON. Every run gets a fresh SQLite database in a temp folder.
 */
import { existsSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { defineConfig, devices } from "@playwright/test";

const ROOT = path.resolve(__dirname, "../..");
const API_DIR = path.join(ROOT, "apps", "api");

const LLM_PORT = Number(process.env.FAKE_LLM_PORT ?? 11999);
const API_PORT = Number(process.env.E2E_API_PORT ?? 18000);
const WEB_PORT = Number(process.env.E2E_WEB_PORT ?? 13000);
const API_URL = `http://127.0.0.1:${API_PORT}`;
const WEB_URL = `http://localhost:${WEB_PORT}`;

function python(): string {
  if (process.env.E2E_PYTHON) return process.env.E2E_PYTHON;
  const venv = [path.join(ROOT, ".venv", "Scripts", "python.exe"), path.join(ROOT, ".venv", "bin", "python")];
  const found = venv.find((p) => existsSync(p));
  return found ? `"${found}"` : "python";
}

// For the screenshots and README GIFs only (npm run screenshots, npm run media): a silhouette instead
// of Chrome's green test pattern as the camera, and the demo interview's replies from the fake model.
const CAPTURE = process.env.SCREENSHOTS === "1" || process.env.MEDIA === "1";
const SELF_VIEW = path.join(__dirname, "e2e", "fixtures", "self-view.mjpeg").replace(/\\/g, "/");
const FAKE_MEDIA = ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                    ...(CAPTURE ? [`--use-file-for-fake-video-capture=${SELF_VIEW}`] : [])];
const SPOKEN_WAV = path.join(__dirname, "e2e", "fixtures", "spoken-answer.wav").replace(/\\/g, "/");

// The config is also loaded by worker processes; they inherit this variable,
// so only the first load creates the temp folder.
process.env.E2E_TMP ??= mkdtempSync(path.join(tmpdir(), "interview-e2e-"));
const TMP = process.env.E2E_TMP.replace(/\\/g, "/");

export default defineConfig({
  testDir: "./e2e",
  timeout: 120_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  forbidOnly: !!process.env.CI,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : [["list"], ["html", { open: "on-failure" }]],
  use: {
    baseURL: WEB_URL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    {
      name: "chromium",
      testIgnore: /spoken.spec/,
      use: {
        ...devices["Desktop Chrome"],
        // A fake microphone (a beep) and camera, granted without a prompt.
        permissions: ["microphone", "camera"],
        launchOptions: { args: FAKE_MEDIA },
      },
    },
    {
      // The fake microphone plays a recorded spoken answer, transcribed by the real Whisper.
      name: "chromium-spoken",
      testMatch: /spoken.spec/,
      use: {
        ...devices["Desktop Chrome"],
        permissions: ["microphone", "camera"],
        launchOptions: { args: [...FAKE_MEDIA, `--use-file-for-fake-audio-capture=${SPOKEN_WAV}`] },
      },
    },
  ],
  webServer: [
    {
      command: `${python()} tests/fake_llm_server.py`,
      cwd: ROOT,
      url: `http://127.0.0.1:${LLM_PORT}/health`,
      env: { FAKE_LLM_PORT: String(LLM_PORT), FAKE_LLM_DEMO: CAPTURE ? "1" : "" },
      reuseExistingServer: false,
      timeout: 30_000,
    },
    {
      command: `${python()} -m uvicorn app.main:app --host 127.0.0.1 --port ${API_PORT}`,
      cwd: API_DIR,
      url: `${API_URL}/health`,
      env: {
        DATABASE_URL: `sqlite+aiosqlite:///${TMP}/e2e.db`,
        STORAGE_DIR: `${TMP}/storage`,
        JWT_SECRET: "e2e-secret-" + "x".repeat(40),
        OLLAMA_BASE_URL: `http://127.0.0.1:${LLM_PORT}/v1`,
        CORS_ORIGINS: `${WEB_URL},http://127.0.0.1:${WEB_PORT}`,
        REDIS_URL: "",   // jobs run in-process
        // The repo's models config and defaults, whatever a local .env says (real env vars win over .env).
        MODELS_CONFIG: path.join(ROOT, "config", "models.yaml"),
        LLM_CHAT_MODEL: "", LLM_QGEN_MODEL: "", LLM_JUDGE_MODEL: "", LLM_EMBED_MODEL: "",
        WHISPER_MODEL: process.env.E2E_WHISPER_MODEL ?? "tiny.en",   // small and fast for the spoken test
        WHISPER_PARTIAL_MODEL: "tiny.en",                              // live captions
        WHISPER_DEVICE: "cpu",
        HF_HUB_DISABLE_SYMLINKS_WARNING: "1",
        // The coding round (e2e/coding.spec.ts) in the local-process sandbox: no Docker in CI's e2e job.
        CODING_ROUND: "1",
        CODING_SANDBOX: "subprocess",
        // The coding question inside an interview (e2e/coding-in-interview.spec.ts) times out after this many seconds.
        CODING_TIME_LIMIT_S: "8",
      },
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      // NEXT_PUBLIC_API_URL is baked in at build time, so build here.
      command: `npm run build && npm run start -- --port ${WEB_PORT}`,
      cwd: __dirname,
      url: WEB_URL,
      env: { NEXT_PUBLIC_API_URL: API_URL },
      reuseExistingServer: false,
      timeout: 300_000,
    },
  ],
});
