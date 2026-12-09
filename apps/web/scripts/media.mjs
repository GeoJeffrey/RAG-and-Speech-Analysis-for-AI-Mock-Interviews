// npm run media: records the README clips (e2e/media.spec.ts) and turns each into a GIF in docs/media/
// with ffmpeg (palettegen + paletteuse), 960 px wide at 12 fps. Needs ffmpeg on PATH, or FFMPEG=<path>.
import { spawnSync } from "node:child_process";
import { mkdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";

const WEB = path.resolve(import.meta.dirname, "..");
const SRC = path.join(WEB, "test-results", "media");
const DEST = path.resolve(WEB, "..", "..", "docs", "media");
const FFMPEG = process.env.FFMPEG ?? "ffmpeg";
const WIDTH = Number(process.env.MEDIA_WIDTH ?? 960);
const FPS = Number(process.env.MEDIA_FPS ?? 12);
const LIMIT = 4 * 1024 * 1024;

if (!process.argv.includes("--convert-only")) {
  const run = spawnSync("npx", ["playwright", "test", "e2e/media.spec.ts", "--project=chromium", "--reporter=list"], {
    cwd: WEB, stdio: "inherit", shell: true, env: { ...process.env, MEDIA: "1" },
  });
  if (run.status !== 0) process.exit(run.status ?? 1);
}

mkdirSync(DEST, { recursive: true });
const trims = JSON.parse(readFileSync(path.join(SRC, "trims.json"), "utf-8"));
let failed = false;
for (const [name, { start, end, cutStart, cutEnd }] of Object.entries(trims)) {
  const out = path.join(DEST, `${name}.gif`);
  // A stretch of dead time (cutStart to cutEnd, seconds in the video) can be left out.
  const cut = cutStart == null ? "" : `select='not(between(t,${(cutStart - start).toFixed(3)},${(cutEnd - start).toFixed(3)}))',setpts=N/(${FPS}*TB),`;
  const kept = end - start - (cutStart == null ? 0 : cutEnd - cutStart);
  const filter = `fps=${FPS},${cut}mpdecimate,scale=${WIDTH}:-1:flags=lanczos,split[a][b];`
    + `[a]palettegen=max_colors=128:stats_mode=diff[p];[b][p]paletteuse=dither=none:diff_mode=rectangle`;
  const args = ["-y", "-loglevel", "error", "-ss", String(start), "-t", String(end - start),
                "-i", path.join(SRC, `${name}.webm`), "-filter_complex", filter, "-fps_mode", "vfr", out];
  const r = spawnSync(FFMPEG, args, { stdio: "inherit" });
  if (r.status !== 0) { failed = true; continue; }
  const size = statSync(out).size;
  console.log(`${name}.gif  ${(size / 1024 / 1024).toFixed(2)} MB  ${kept.toFixed(1)} s${size > LIMIT ? "  OVER 4 MB" : ""}`);
  if (size > LIMIT) failed = true;
}
process.exit(failed ? 1 : 0);
