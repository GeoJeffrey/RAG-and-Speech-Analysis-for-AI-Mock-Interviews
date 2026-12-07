/**
 * The study's consent text (data/consent.md, served by GET /study) split into
 * what the consent page shows: a title, information sections (paragraphs and
 * bullet lists) and the numbered consent statements, one checkbox each.
 */
export interface ConsentSection { heading: string; paragraphs: string[]; bullets: string[] }
export interface ConsentParts { title: string; sections: ConsentSection[]; statements: string[] }

const plain = (s: string) => s.replace(/\*\*(.+?)\*\*/g, "$1").replace(/\s+/g, " ").trim();

export function consentSections(markdown: string): ConsentParts {
  let title = "";
  const sections: ConsentSection[] = [];
  const statements: string[] = [];
  let current: ConsentSection | null = null;
  let inConsent = false;
  let para: string[] = [];
  let item: string[] | null = null;
  let itemKind: "bullet" | "statement" | null = null;

  const flushPara = () => {
    if (para.length && current && !inConsent) current.paragraphs.push(plain(para.join(" ")));
    para = [];
  };
  const flushItem = () => {
    if (item && itemKind === "statement") statements.push(plain(item.join(" ")));
    else if (item && itemKind === "bullet" && current) current.bullets.push(plain(item.join(" ")));
    item = null;
    itemKind = null;
  };

  for (const raw of markdown.split(/\r?\n/)) {
    const line = raw.trimEnd();
    if (line.startsWith("# ")) { title = plain(line.slice(2)); continue; }
    if (/^version:/i.test(line.trim())) continue;
    if (line.startsWith("## ")) {
      flushPara(); flushItem();
      inConsent = /^consent$/i.test(line.slice(3).trim());
      current = { heading: plain(line.slice(3)), paragraphs: [], bullets: [] };
      if (!inConsent) sections.push(current);
      continue;
    }
    const numbered = /^\d+\.\s+(.*)$/.exec(line);
    const bullet = /^-\s+(.*)$/.exec(line);
    if (numbered && inConsent) { flushPara(); flushItem(); item = [numbered[1]]; itemKind = "statement"; continue; }
    if (bullet) { flushPara(); flushItem(); item = [bullet[1]]; itemKind = "bullet"; continue; }
    if (!line.trim()) { flushPara(); flushItem(); continue; }
    if (item && /^\s+/.test(raw)) { item.push(line.trim()); continue; }   // continuation of a list item
    flushItem();
    para.push(line.trim());
  }
  flushPara(); flushItem();
  return { title, sections: sections.filter((s) => s.paragraphs.length || s.bullets.length), statements };
}
