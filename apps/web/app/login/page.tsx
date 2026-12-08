"use client";
import { Suspense, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import GoogleButton from "@/components/GoogleButton";
import { api } from "@/lib/api";

function LoginForm() {
  const router = useRouter();
  const params = useSearchParams();
  const [mode, setMode] = useState<"login" | "register">(params.get("mode") === "register" ? "register" : "login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // Google sign-in is offered only when the server has a client id (GOOGLE_CLIENT_ID).
  const [googleId, setGoogleId] = useState<string | null>(null);

  useEffect(() => {
    api.authConfig().then((c) => setGoogleId(c.google_client_id)).catch(() => setGoogleId(null));
  }, []);

  async function withGoogle(credential: string) {
    setBusy(true);
    setError("");
    try {
      await api.google(credential, mode === "register" && consent);
      router.push(mode === "register" ? "/sessions/new" : "/dashboard");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Google sign-in failed.");
    } finally {
      setBusy(false);
    }
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      if (mode === "register") await api.register(email, password, name, consent);
      else await api.login(email, password);
      router.push(mode === "register" ? "/sessions/new" : "/dashboard");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="page-narrow auth">
      <h1>{mode === "register" ? "Create your account" : "Sign in"}</h1>
      <p className="sub">
        {mode === "register" ? "Already have one? " : "New here? "}
        <a href="#" onClick={(e) => { e.preventDefault(); setMode(mode === "register" ? "login" : "register"); setError(""); }}>
          {mode === "register" ? "Sign in" : "Create an account"}
        </a>
      </p>
      <form onSubmit={submit}>
        {mode === "register" && (
          <>
            <label htmlFor="name">Name</label>
            <input id="name" value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" />
          </>
        )}
        <label htmlFor="email">Email</label>
        <input id="email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" />
        <label htmlFor="password">Password</label>
        <input id="password" type="password" required minLength={8} value={password}
               onChange={(e) => setPassword(e.target.value)} aria-describedby={mode === "register" ? "pw-help" : undefined}
               autoComplete={mode === "register" ? "new-password" : "current-password"} />
        {mode === "register" && <p className="help" id="pw-help">At least 8 characters.</p>}
        {mode === "register" && (
          <label className="check" htmlFor="consent" style={{ marginTop: 20 }}>
            <input id="consent" type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
            <span>
              I understand my resume, answers and recordings are stored to score my interviews and track progress.
              Camera video is analysed in my browser and never uploaded. I can export or delete everything in Settings.
            </span>
          </label>
        )}
        {error && <p className="error">{error}</p>}
        <div className="actions">
          <button className="btn btn-primary" disabled={busy || (mode === "register" && !consent)}>
            {busy ? "Please wait…" : mode === "register" ? "Create account" : "Sign in"}
          </button>
        </div>
      </form>
      {googleId && (
        <div className="auth-alt">
          <p className="or"><span>or</span></p>
          {mode === "register" && !consent ? (
            <p className="help">Tick the data notice above to continue with Google.</p>
          ) : (
            <GoogleButton clientId={googleId} text={mode === "register" ? "signup_with" : "signin_with"}
                          onCredential={withGoogle} onError={setError} />
          )}
        </div>
      )}
    </main>
  );
}

export default function LoginPage() {
  return <Suspense><LoginForm /></Suspense>;
}
