import { describe, expect, it } from "vitest";
import { liveUrl, pickVoices, takeSentences } from "./live";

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

describe("pickVoices", () => {
  const priya = { id: "priya", name: "Priya", title: "Technical Lead",
                  voice_hint: { lang: "en-IN", names: ["Neerja", "Female"] } };
  const arjun = { id: "arjun", name: "Arjun", title: "HR Manager",
                  voice_hint: { lang: "en-IN", names: ["Prabhat", "Male"] } };
  const v = (name: string, lang: string) => ({ name, lang });

  it("matches hinted voice names and gives each persona its own voice", () => {
    const voices = [v("Microsoft David - English (US)", "en-US"), v("Microsoft Neerja Online - English (India)", "en-IN"),
                    v("Microsoft Prabhat Online - English (India)", "en-IN"), v("Hindi", "hi-IN")];
    const picked = pickVoices([priya, arjun], voices);
    expect(picked.priya?.name).toContain("Neerja");
    expect(picked.arjun?.name).toContain("Prabhat");
  });

  it("falls back to any other English voice, then shares one if that is all there is", () => {
    const two = pickVoices([priya, arjun], [v("Google US English", "en-US"), v("Google UK English Male", "en-GB")]);
    expect(two.priya?.name).not.toBe(two.arjun?.name);
    expect(two.arjun?.name).toBe("Google UK English Male");
    const one = pickVoices([priya, arjun], [v("Only voice", "en-US")]);
    expect(one.priya?.name).toBe("Only voice");
    expect(one.arjun?.name).toBe("Only voice");
    expect(pickVoices([priya], [])).toEqual({ priya: null });
  });
});

describe("takeSentences with a cut-off acknowledgement", () => {
  it("ends a sentence at an ellipsis", () => {
    expect(takeSentences("You profiled the endpoint and… How would you")).toEqual(
      { sentences: ["You profiled the endpoint and…"], rest: "How would you" });
  });
});
