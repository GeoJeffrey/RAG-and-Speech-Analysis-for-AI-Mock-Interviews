// Self-host the MediaPipe runtime and models under public/mediapipe/, so the
// camera analysis works offline and nothing is loaded from a CDN at runtime.
//   npm run fetch-models          (also runs after npm install / npm ci)
// The wasm runtime is copied from node_modules; the two .task models are
// downloaded once (skipped when already present). Files are not committed.
import { copyFile, mkdir, readdir, stat, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const web = join(dirname(fileURLToPath(import.meta.url)), "..");
const out = join(web, "public", "mediapipe");
const MODELS = {
  "face_landmarker.task":
    "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task",
  "pose_landmarker_lite.task":
    "https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task",
};

const exists = (p) => stat(p).then((s) => s.size > 0, () => false);

await mkdir(join(out, "wasm"), { recursive: true });
const wasmDir = join(web, "node_modules", "@mediapipe", "tasks-vision", "wasm");
for (const f of await readdir(wasmDir)) await copyFile(join(wasmDir, f), join(out, "wasm", f));
console.log(`copied the MediaPipe wasm runtime to public/mediapipe/wasm`);

// As postinstall (--optional) a failed download only warns: the app then shows
// "Camera feedback unavailable" and everything else works.
const optional = process.argv.includes("--optional");
for (const [name, url] of Object.entries(MODELS)) {
  const dest = join(out, name);
  if (await exists(dest)) { console.log(`${name}: already present`); continue; }
  try {
    const res = await fetch(url);
    if (!res.ok) throw new Error(`HTTP ${res.status} from ${url}`);
    await writeFile(dest, Buffer.from(await res.arrayBuffer()));
    console.log(`${name}: downloaded ${(await stat(dest)).size} bytes`);
  } catch (err) {
    if (!optional) throw err;
    console.warn(`${name}: not downloaded (${err.cause?.code ?? err.message}); camera feedback stays off until npm run fetch-models works`);
  }
}
