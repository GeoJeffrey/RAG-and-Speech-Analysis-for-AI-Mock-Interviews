import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { consentSections } from "./consent";

describe("consentSections", () => {
  it("splits the real consent text into sections and numbered statements", () => {
    const md = readFileSync(path.resolve(__dirname, "../../../data/consent.md"), "utf-8");
    const { title, sections, statements } = consentSections(md);
    expect(title).toMatch(/study/i);
    expect(sections.map((s) => s.heading)).toContain("What is recorded");
    expect(sections.some((s) => s.heading === "Consent")).toBe(false);   // shown as checkboxes instead
    expect(statements.length).toBe(5);
    expect(statements[2]).toMatch(/recordings are deleted after 30 days\.$/);   // wrapped lines joined
    expect(JSON.stringify(sections)).not.toContain("**");                       // bold markers removed
    expect(JSON.stringify(sections)).not.toMatch(/Version:/);
  });

  it("handles paragraphs, bullets and continuation lines", () => {
    const parts = consentSections("# T\n\n## A\nOne\ntwo.\n\n- x\n  more\n- y\n\n## Consent\n1. first\n   line\n2. second\n");
    expect(parts).toEqual({ title: "T", sections: [{ heading: "A", paragraphs: ["One two."], bullets: ["x more", "y"] }],
                            statements: ["first line", "second"] });
  });
});
