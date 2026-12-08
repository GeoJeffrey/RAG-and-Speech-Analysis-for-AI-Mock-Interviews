"use client";
/** A CodeMirror 6 editor (lighter than Monaco), loaded only on the coding page. */
import { useEffect, useRef } from "react";
import type { Language } from "@/lib/coding";

export default function CodeEditor({ value, language, onChange, label }: {
  value: string; language: Language; onChange: (code: string) => void; label: string;
}) {
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<import("@codemirror/view").EditorView | null>(null);
  const latest = useRef(onChange);
  latest.current = onChange;

  // (Re)create the editor when the language changes; the text comes from `value` at that moment.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      const [{ basicSetup, EditorView }, { python }, { javascript }, { indentUnit }] = await Promise.all([
        import("codemirror"), import("@codemirror/lang-python"), import("@codemirror/lang-javascript"),
        import("@codemirror/language"),
      ]);
      if (cancelled || !host.current) return;
      view.current?.destroy();
      view.current = new EditorView({
        doc: value,
        parent: host.current,
        extensions: [
          basicSetup,
          language === "python" ? python() : javascript(),
          indentUnit.of(language === "python" ? "    " : "  "),
          EditorView.updateListener.of((u) => { if (u.docChanged) latest.current(u.state.doc.toString()); }),
          EditorView.contentAttributes.of({ "aria-label": label }),
          EditorView.theme({ "&": { minHeight: "360px", fontSize: "14px" }, ".cm-scroller": { fontFamily: "ui-monospace, Consolas, monospace" } }),
        ],
      });
    })();
    return () => { cancelled = true; view.current?.destroy(); view.current = null; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [language]);

  // Replace the text when it changes from outside (e.g. "Reset to starter code").
  useEffect(() => {
    const v = view.current;
    if (v && v.state.doc.toString() !== value) v.dispatch({ changes: { from: 0, to: v.state.doc.length, insert: value } });
  }, [value]);

  return <div ref={host} className="code-editor" data-testid="code-editor" />;
}
