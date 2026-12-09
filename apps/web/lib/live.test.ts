import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { applyPartial, bestVoice, captionTail, EMPTY_CAPTION, liveUrl, pickVoices, SentenceSpeaker, START_TIMEOUT_MS, takeSentences } from "./live";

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

describe("live captions", () => {
  it("shows stable words solid and replaces the tentative ones each time", () => {
    let c = applyPartial(EMPTY_CAPTION, { stable: "", tentative: "I built" });
    expect(c).toEqual({ stable: "", tentative: "I built" });
    c = applyPartial(c, { stable: "I built", tentative: "a rest" });
    expect(c).toEqual({ stable: "I built", tentative: "a rest" });
    c = applyPartial(c, { stable: "I built a REST API", tentative: "in fast" });
    expect(c).toEqual({ stable: "I built a REST API", tentative: "in fast" });
  });

  it("never takes back stable words when an older event arrives late", () => {
    const shown = { stable: "I built a REST API", tentative: "in" };
    expect(applyPartial(shown, { stable: "I built", tentative: "a rest" })).toBe(shown);
    expect(applyPartial(shown, { stable: "I built a REST API in FastAPI", tentative: "" }).stable)
      .toBe("I built a REST API in FastAPI");
  });

  it("starts again for a new answer", () => {
    expect(applyPartial({ stable: "Yes", tentative: "" }, { stable: "No", tentative: "really" }))
      .toEqual({ stable: "No", tentative: "really" });
  });

  it("keeps the end of a long caption, cut at a word", () => {
    const stable = "one two three four five six seven eight nine ten";
    expect(captionTail({ stable, tentative: "eleven" }, 100)).toEqual({ stable, tentative: "eleven", cut: false });
    expect(captionTail({ stable, tentative: "eleven twelve" }, 24).stable).toBe("nine ten");   // "e nine…": cut at a word
    const tail = captionTail({ stable, tentative: "eleven twelve" }, 22);
    expect(tail.cut).toBe(true);
    expect(`${tail.stable} ${tail.tentative}`).toBe("nine ten eleven twelve");
    expect(tail.tentative).toBe("eleven twelve");                  // tentative words stay tentative
    const onlyTentative = captionTail({ stable: "a", tentative: "b c d e f g h i j k l m n o p" }, 10);
    expect(onlyTentative.stable).toBe("");
    expect(onlyTentative.tentative.split(" ").pop()).toBe("p");
  });
});

describe("bestVoice", () => {
  const v = (name: string, lang: string, localService: boolean) => ({ name, lang, localService });
  it("prefers a built-in voice over a network Google voice", () => {
    const picked = bestVoice([v("Google UK English Female", "en-GB", false), v("Microsoft Zira", "en-US", true)]);
    expect(picked?.name).toBe("Microsoft Zira");
  });
  it("falls back to a network voice when it is the only English one, and to null with none", () => {
    expect(bestVoice([v("Google US English", "en-US", false)])?.name).toBe("Google US English");
    expect(bestVoice([v("Voz", "es-ES", true)])).toBeNull();
  });
});

describe("SentenceSpeaker problems are visible, not silent", () => {
  type U = { text: string; voice?: unknown; onstart?: () => void; onend?: () => void; onerror?: (e: { error: string }) => void };
  let spoken: U[];
  beforeEach(() => {
    spoken = [];
    vi.useFakeTimers();
    vi.stubGlobal("SpeechSynthesisUtterance", class { constructor(public text: string) {} });
    vi.stubGlobal("window", {
      speechSynthesis: { paused: false, getVoices: () => [], cancel: vi.fn(), resume: vi.fn(), speak: (u: U) => spoken.push(u) },
    });
  });
  afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

  it("reports an engine error and retries once with the default voice", () => {
    const problems: (string | null)[] = [];
    const voice = { name: "Google US English", lang: "en-US", localService: false } as unknown as SpeechSynthesisVoice;
    const s = new SentenceSpeaker({ enabled: () => true, voice: () => voice, onProblem: (m) => problems.push(m) });
    s.say("Tell me about yourself.");
    expect(spoken).toHaveLength(1);
    spoken[0].onerror?.({ error: "network" });
    expect(problems.at(-1)).toMatch(/network voice/i);
    expect(spoken).toHaveLength(2);            // retried
    expect(spoken[1].voice).toBeUndefined();   // with the default voice
    spoken[1].onstart?.();
    expect(problems.at(-1)).toBeNull();        // cleared once speech starts
  });

  it("reports a voice that never starts", () => {
    const problems: (string | null)[] = [];
    const s = new SentenceSpeaker({ enabled: () => true, onProblem: (m) => problems.push(m) });
    s.say("Tell me about yourself.");
    vi.advanceTimersByTime(START_TIMEOUT_MS + 10);
    expect(problems.at(-1)).toMatch(/did not start/i);
  });

  it("does not report our own cancel (barge-in) as a problem", () => {
    const problems: (string | null)[] = [];
    const s = new SentenceSpeaker({ enabled: () => true, onProblem: (m) => problems.push(m) });
    s.say("Tell me about yourself.");
    spoken[0].onerror?.({ error: "interrupted" });
    expect(problems).toEqual([]);
    expect(s.speaking).toBe(false);
  });

  it("says plainly when the browser has no speech at all", () => {
    vi.stubGlobal("window", {});
    const problems: (string | null)[] = [];
    new SentenceSpeaker({ enabled: () => true, onProblem: (m) => problems.push(m) }).say("Hello there.");
    expect(problems[0]).toMatch(/cannot speak/i);
  });
});
