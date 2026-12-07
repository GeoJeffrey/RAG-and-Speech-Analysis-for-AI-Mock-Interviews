// Diagnose real microphones and cameras in Chrome on this machine:
//   node scripts/probe-devices.mjs [http://localhost:3000]
// Lists devices with labels, then records ~2 s of background sound from every
// microphone (RMS / peak) and grabs frames from every camera (size, brightness).
// Needs the web app running (a secure context such as http://localhost).
import { chromium } from "@playwright/test";

const url = process.argv[2] ?? "http://localhost:3000";
const channel = process.env.PROBE_CHANNEL ?? "chrome";   // the installed Google Chrome; "chromium" for Playwright's
const browser = await chromium.launch({ channel: channel === "chromium" ? undefined : channel, headless: true });
const context = await browser.newContext({ permissions: ["microphone", "camera"] });
const page = await context.newPage();
await page.goto(url);

const result = await page.evaluate(async () => {
  const out = { secure: window.isSecureContext, devices: [], mics: [], cameras: [] };
  try {
    const s = await navigator.mediaDevices.getUserMedia({ audio: true, video: true });
    out.defaultAudio = s.getAudioTracks()[0]?.label;
    out.defaultVideo = s.getVideoTracks()[0]?.label;
    s.getTracks().forEach((t) => t.stop());
  } catch (e) { out.defaultError = `${e.name}: ${e.message}`; }
  const devices = await navigator.mediaDevices.enumerateDevices();
  out.devices = devices.map((d) => `${d.kind} | ${d.deviceId.slice(0, 8)} | ${d.label}`);

  for (const d of devices.filter((x) => x.kind === "audioinput")) {
    try {
      const s = await navigator.mediaDevices.getUserMedia({ audio: { deviceId: { exact: d.deviceId },
        echoCancellation: false, noiseSuppression: false, autoGainControl: false } });
      const ctx = new AudioContext();
      await ctx.resume();
      const an = ctx.createAnalyser();
      an.fftSize = 2048;
      ctx.createMediaStreamSource(s).connect(an);
      const buf = new Float32Array(an.fftSize);
      let sum = 0, n = 0, peak = 0;
      const end = performance.now() + 2000;
      while (performance.now() < end) {
        await new Promise((r) => setTimeout(r, 50));
        an.getFloatTimeDomainData(buf);
        for (const v of buf) { sum += v * v; n++; peak = Math.max(peak, Math.abs(v)); }
      }
      const t = s.getAudioTracks()[0];
      out.mics.push({ id: d.deviceId.slice(0, 8), label: d.label, rms: Math.sqrt(sum / n), peak,
                      muted: t.muted, state: t.readyState, rate: ctx.sampleRate, settings: t.getSettings() });
      s.getTracks().forEach((x) => x.stop());
      await ctx.close();
    } catch (e) { out.mics.push({ id: d.deviceId.slice(0, 8), label: d.label, error: `${e.name}: ${e.message}` }); }
  }

  for (const d of devices.filter((x) => x.kind === "videoinput")) {
    try {
      const s = await navigator.mediaDevices.getUserMedia({ video: { deviceId: { exact: d.deviceId } } });
      const v = document.createElement("video");
      v.muted = true; v.playsInline = true; v.srcObject = s;
      await v.play();
      await new Promise((r) => setTimeout(r, 1500));
      const c = document.createElement("canvas");
      c.width = v.videoWidth; c.height = v.videoHeight;
      const g = c.getContext("2d");
      g.drawImage(v, 0, 0);
      const px = g.getImageData(0, 0, c.width, c.height).data;
      let lum = 0;
      for (let i = 0; i < px.length; i += 4) lum += 0.2126 * px[i] + 0.7152 * px[i + 1] + 0.0722 * px[i + 2];
      const t = s.getVideoTracks()[0];
      out.cameras.push({ label: d.label, size: `${v.videoWidth}x${v.videoHeight}`, brightness: lum / (px.length / 4),
                         muted: t.muted, state: t.readyState, settings: t.getSettings() });
      s.getTracks().forEach((x) => x.stop());
    } catch (e) { out.cameras.push({ label: d.label, error: `${e.name}: ${e.message}` }); }
  }
  return out;
});
console.log(JSON.stringify(result, null, 2));
await browser.close();
