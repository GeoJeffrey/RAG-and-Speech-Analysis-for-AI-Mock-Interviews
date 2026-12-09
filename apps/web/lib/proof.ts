/**
 * Marks for the report's "marked-up script": where in an answer the judge's evidence quotes,
 * the counted filler words and the counted hedges are. Display only: the counts come from the
 * API (speech analysis), the quotes from the judge; this only finds them in the text.
 *
 * A filler counted n times is marked at its first n whole-word occurrences. The API counts some
 * fillers by context ("so" at the start of a clause, not "so fast"), so a marked "so" can be a
 * neighbour of the one that was counted; the count itself is always the API's.
 */

export type Mark = "filler" | "hedge";
export interface Piece { text: string; mark?: Mark }
/** A stretch of the answer: plain, or the evidence quoted for criterion number `evidence`. */
export interface Run { evidence?: number; pieces: Piece[] }

interface Span { start: number; end: number }

const escape = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const overlaps = (a: Span, b: Span) => a.start < b.end && b.start < a.end;

/** Where each evidence quote appears (case-insensitive), first match only, no overlaps. */
export function evidenceSpans(text: string, quotes: (string | null | undefined)[]): (Span & { i: number })[] {
  const lower = text.toLowerCase();
  const found: (Span & { i: number })[] = [];
  quotes.forEach((q, i) => {
    const needle = (q ?? "").trim().replace(/^["“”']+|["“”'.]+$/g, "").toLowerCase();
    if (needle.length < 3) return;
    const start = lower.indexOf(needle);
    if (start < 0) return;
    const span = { start, end: start + needle.length, i };
    if (!found.some((f) => overlaps(f, span))) found.push(span);
  });
  return found.sort((a, b) => a.start - b.start);
}

/** The first `count` whole-word occurrences of each counted word or phrase. */
export function wordSpans(text: string, counts: Record<string, number> | null | undefined, mark: Mark): (Span & { mark: Mark })[] {
  const spans: (Span & { mark: Mark })[] = [];
  for (const [word, count] of Object.entries(counts ?? {})) {
    if (!word.trim() || count <= 0) continue;
    const re = new RegExp(`(?<![\\w'])${escape(word.trim())}(?![\\w'])`, "gi");
    let m: RegExpExecArray | null;
    let n = 0;
    while (n < count && (m = re.exec(text)) !== null) {
      const span = { start: m.index, end: m.index + m[0].length, mark };
      if (!spans.some((s) => overlaps(s, span))) { spans.push(span); n++; }
    }
  }
  return spans.sort((a, b) => a.start - b.start);
}

/** Split an answer into runs (plain or evidence), each split into pieces (plain, filler or hedge). */
export function proof(text: string, opts: {
  evidence?: (string | null | undefined)[];
  fillers?: Record<string, number> | null;
  hedges?: Record<string, number> | null;
}): Run[] {
  if (!text) return [];
  const ev = evidenceSpans(text, opts.evidence ?? []);
  const words = [...wordSpans(text, opts.fillers, "filler"), ...wordSpans(text, opts.hedges, "hedge")]
    .sort((a, b) => a.start - b.start)
    .filter((w, i, all) => !all.slice(0, i).some((x) => overlaps(x, w)))
    // a mark that crosses the edge of an evidence quote is dropped rather than split
    .filter((w) => !ev.some((e) => overlaps(e, w) && (w.start < e.start || w.end > e.end)));

  const pieces = (from: number, to: number): Piece[] => {
    const out: Piece[] = [];
    let at = from;
    for (const w of words) {
      if (w.start < from || w.end > to) continue;
      if (w.start > at) out.push({ text: text.slice(at, w.start) });
      out.push({ text: text.slice(w.start, w.end), mark: w.mark });
      at = w.end;
    }
    if (at < to) out.push({ text: text.slice(at, to) });
    return out;
  };

  const runs: Run[] = [];
  let at = 0;
  for (const e of ev) {
    if (e.start > at) runs.push({ pieces: pieces(at, e.start) });
    runs.push({ evidence: e.i, pieces: pieces(e.start, e.end) });
    at = e.end;
  }
  if (at < text.length) runs.push({ pieces: pieces(at, text.length) });
  return runs;
}
