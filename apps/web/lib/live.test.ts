import { describe, expect, it } from "vitest";
import { liveUrl, takeSentences } from "./live";

describe("takeSentences", () => {
  it("returns finished sentences and keeps the rest for later", () => {
    expect(takeSentences("Thanks, that is clear. Now tell me")).toEqual(
      { sentences: ["Thanks, that is clear."], rest: "Now tell me" });
    expect(takeSentences("Why? Because! Fine. ")).toEqual({ sentences: ["Why?", "Because!", "Fine."], rest: "" });
  });

  it("waits for more text before ending a sentence", () => {
    expect(takeSentences("It took 3.")).toEqual({ sentences: [], rest: "It took 3." });   // could be 3.5
    expect(takeSentences("It took 3.5 seconds. ")).toEqual({ sentences: ["It took 3.5 seconds."], rest: "" });
    expect(takeSentences('He said "done." Then')).toEqual({ sentences: ['He said "done."'], rest: "Then" });
  });
});

describe("liveUrl", () => {
  it("turns the API URL into a WebSocket URL", () => {
    expect(liveUrl("abc", "http://localhost:8000")).toBe("ws://localhost:8000/sessions/abc/live");
    expect(liveUrl("abc", "https://api.example.com/")).toBe("wss://api.example.com/sessions/abc/live");
  });
});
