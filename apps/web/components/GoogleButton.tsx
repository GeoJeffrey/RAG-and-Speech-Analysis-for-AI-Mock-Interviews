"use client";
import { useEffect, useRef, useState } from "react";

/** The parts of Google Identity Services (accounts.google.com/gsi/client) used here. */
type GoogleId = {
  initialize: (o: { client_id: string; callback: (r: { credential: string }) => void; ux_mode?: "popup" }) => void;
  renderButton: (el: HTMLElement, o: Record<string, unknown>) => void;
};
declare global {
  interface Window { google?: { accounts: { id: GoogleId } } }
}

const SCRIPT = "https://accounts.google.com/gsi/client";

function loadScript(): Promise<void> {
  if (window.google?.accounts?.id) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const existing = document.querySelector<HTMLScriptElement>(`script[src="${SCRIPT}"]`);
    const s = existing ?? document.createElement("script");
    s.addEventListener("load", () => resolve());
    s.addEventListener("error", () => reject(new Error("Could not load Google sign-in.")));
    if (!existing) {
      s.src = SCRIPT;
      s.async = true;
      document.head.appendChild(s);
    }
  });
}

/** Google's own "Continue with Google" button; calls onCredential with the ID token. */
export default function GoogleButton({ clientId, text, onCredential, onError }: {
  clientId: string;
  text: "signin_with" | "signup_with" | "continue_with";
  onCredential: (credential: string) => void;
  onError: (message: string) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const handler = useRef(onCredential);
  handler.current = onCredential;
  const [ready, setReady] = useState(false);

  useEffect(() => {
    let cancelled = false;
    loadScript()
      .then(() => {
        if (cancelled || !box.current || !window.google) return;
        window.google.accounts.id.initialize({ client_id: clientId, callback: (r) => handler.current(r.credential), ux_mode: "popup" });
        window.google.accounts.id.renderButton(box.current, { theme: "outline", size: "large", text, shape: "rectangular", width: 320 });
        setReady(true);
      })
      .catch((e: Error) => onError(e.message));
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [clientId, text]);

  return <div ref={box} className="google-button" data-testid="google-button" aria-busy={!ready} />;
}
