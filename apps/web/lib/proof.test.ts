import { describe, expect, it } from "vitest";
import { evidenceSpans, proof, wordSpans } from "./proof";

const flat = (runs: ReturnType<typeof proof>) => runs.map((r) => r.pieces.map((p) => p.text).join("")).join("");

describe("proof", () => {
  const answer = "Um, so I ran EXPLAIN ANALYZE and it was doing a sequential scan, um, on orders.";

  it("keeps every character of the answer, in order", () => {
    const runs = proof(answer, { evidence: ["it was doing a sequential scan"], fillers: { um: 2, so: 1 } });
    expect(flat(runs)).toBe(answer);
  });

  it("highlights the evidence quote and says which criterion it belongs to", () => {
    const runs = proof(answer, { evidence: [null, "It was doing a sequential scan"] });
    const ev = runs.filter((r) => r.evidence !== undefined);
    expect(ev).toHaveLength(1);
    expect(ev[0].evidence).toBe(1);
    expect(ev[0].pieces.map((p) => p.text).join("")).toBe("it was doing a sequential scan");
  });

  it("marks only as many fillers as were counted, as whole words", () => {
    const marked = proof("Um, summer um umbrella um", { fillers: { um: 2 } })
      .flatMap((r) => r.pieces).filter((p) => p.mark === "filler").map((p) => p.text);
    expect(marked).toEqual(["Um", "um"]);
  });

  it("marks multi-word hedges", () => {
    const spans = wordSpans("It is kind of slow, I guess.", { "kind of": 1, "i guess": 1 }, "hedge");
    expect(spans.map((s) => [s.start, s.end])).toEqual([[6, 13], [20, 27]]);
  });

  it("marks a filler inside an evidence quote", () => {
    const runs = proof("I said um the index helped", { evidence: ["said um the index"], fillers: { um: 1 } });
    const ev = runs.find((r) => r.evidence === 0)!;
    expect(ev.pieces.find((p) => p.mark === "filler")?.text).toBe("um");
  });

  it("ignores quotes that are not in the answer, too short, or overlapping", () => {
    expect(evidenceSpans("abc def", ["xyz", "ab", "abc d", "c def"]).map((s) => s.i)).toEqual([2]);
  });

  it("strips quotation marks around a quote", () => {
    expect(evidenceSpans("we used a composite index", ["“a composite index.”"])).toHaveLength(1);
  });

  it("returns nothing for an empty answer", () => {
    expect(proof("", { fillers: { um: 1 } })).toEqual([]);
  });
});
