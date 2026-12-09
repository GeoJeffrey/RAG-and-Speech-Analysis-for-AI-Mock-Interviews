// Draws the placeholder shown in the self-view tile of the screenshots and README GIFs, instead of
// Chrome's green test pattern: a head-and-shoulders silhouette on the call room's stage colour.
// Capture setup only; the app itself never uses it. Needs ffmpeg on PATH, or FFMPEG=<path>.
//   node scripts/make-self-view.mjs     ->  e2e/fixtures/self-view.mjpeg
import { spawnSync } from "node:child_process";
import { mkdirSync, rmSync } from "node:fs";
import path from "node:path";
import { chromium } from "@playwright/test";

const OUT = path.resolve(import.meta.dirname, "..", "e2e", "fixtures");
const PNG = path.join(OUT, "self-view.png");
const SVG = `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="480" viewBox="0 0 640 480">
  <rect width="640" height="480" fill="#1D2733"/>
  <circle cx="320" cy="190" r="84" fill="#3A4859"/>
  <path d="M120 480 C120 372 210 316 320 316 C430 316 520 372 520 480 Z" fill="#3A4859"/>
</svg>`;

mkdirSync(OUT, { recursive: true });
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 640, height: 480 } });
await page.setContent(`<body style="margin:0">${SVG}</body>`);
await page.screenshot({ path: PNG });
await browser.close();

// A few identical frames: Chrome plays the file in a loop as the camera.
const r = spawnSync(process.env.FFMPEG ?? "ffmpeg", ["-y", "-loglevel", "error", "-loop", "1", "-framerate", "10", "-t", "1",
  "-i", PNG, "-c:v", "mjpeg", "-q:v", "3", "-pix_fmt", "yuvj420p", "-f", "mjpeg", path.join(OUT, "self-view.mjpeg")], { stdio: "inherit" });
rmSync(PNG, { force: true });
process.exit(r.status ?? 1);
