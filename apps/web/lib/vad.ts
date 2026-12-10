/**
 * Voice-activity detection for barge-in: the candidate starts talking while
 * the interviewer is still speaking.
 *
 * Pure logic, fed with microphone RMS levels (0..1) every few milliseconds:
 * - the noise floor is learned while nobody is talking (calibrate),
 * - levels are averaged over a short window (~150 ms) to ignore clicks,
 * - speech must stay above the threshold for ~600 ms to trigger (a laugh, a
 *   chair or someone talking nearby is usually shorter),
 * - nothing triggers in the first ~1.5 s after the interviewer starts speaking.
 * Echo from laptop speakers can also cross the threshold, which is why the
 * room recommends headphones and lets you switch barge-in off.
 */
export interface VadOptions {
  windowMs?: number;        // smoothing window
  triggerMs?: number;       // sustained speech needed to trigger
  factor?: number;          // threshold = noise floor x factor ...
  minThreshold?: number;    // ... but never below this
  maxThreshold?: number;    // ... or above this
  calibrationMs?: number;   // background heard before barge-in can trigger
  graceMs?: number;         // ignored at the start of each interviewer turn (after reset)
}

export class VoiceActivity {
  readonly windowMs: number;
  readonly triggerMs: number;
  private readonly factor: number;
  private readonly minThreshold: number;
  private readonly maxThreshold: number;
  private readonly calibrationMs: number;
  private readonly graceMs: number;
  private sinceResetMs = 0;
  private noise = 0;
  private heardMs = 0;
  private samples: { rms: number; dt: number }[] = [];
  private aboveMs = 0;
  private echo = 0;                 // loudest level heard in the grace period: the interviewer's own voice
  private readonly echoFactor = 1.8;

  constructor(opts: VadOptions = {}) {
    this.windowMs = opts.windowMs ?? 150;
    this.triggerMs = opts.triggerMs ?? 600;
    this.factor = opts.factor ?? 3;
    this.minThreshold = opts.minThreshold ?? 0.02;
    this.maxThreshold = opts.maxThreshold ?? 0.25;
    this.calibrationMs = opts.calibrationMs ?? 1000;
    this.graceMs = opts.graceMs ?? 1500;
  }

  /** Learn the background level (call while neither side is speaking). */
  calibrate(rms: number, dtMs = 50) {
    this.noise = this.heardMs === 0 ? rms : 0.95 * this.noise + 0.05 * rms;
    this.heardMs += dtMs;
  }

  /** True once enough background has been heard to trust the threshold. */
  get ready(): boolean {
    return this.heardMs >= this.calibrationMs;
  }

  get threshold(): number {
    return Math.min(this.maxThreshold, Math.max(this.minThreshold, this.noise * this.factor));
  }

  /** Feed one level reading taken dtMs after the previous one. Returns true
   * once speech has been sustained for triggerMs (then resets). */
  step(rms: number, dtMs: number): boolean {
    if (!this.ready) return false;
    this.sinceResetMs += dtMs;
    this.samples.push({ rms, dt: dtMs });
    let span = this.samples.reduce((t, s) => t + s.dt, 0);
    while (this.samples.length > 1 && span - this.samples[0].dt >= this.windowMs) {
      span -= this.samples[0].dt;
      this.samples.shift();
    }
    const level = this.samples.reduce((t, s) => t + s.rms * s.dt, 0) / Math.max(span, 1e-9);
    if (this.sinceResetMs <= this.graceMs) {   // the interviewer has only just started: learn how loud their voice
      this.echo = Math.max(this.echo, level);  // comes back through the microphone (laptop speakers)
      return false;
    }
    // While the interviewer speaks, only a voice clearly louder than their echo is the candidate.
    this.aboveMs = level > Math.max(this.threshold, this.echo * this.echoFactor) ? this.aboveMs + dtMs : 0;
    if (this.aboveMs >= this.triggerMs) {
      this.reset();
      return true;
    }
    return false;
  }

  reset() {
    this.samples = [];
    this.aboveMs = 0;
    this.sinceResetMs = 0;
    this.echo = 0;
  }
}

/** Root mean square of one block of samples (-1..1). */
export function rms(samples: ArrayLike<number>): number {
  let sum = 0;
  for (let i = 0; i < samples.length; i++) sum += samples[i] * samples[i];
  return samples.length ? Math.sqrt(sum / samples.length) : 0;
}
