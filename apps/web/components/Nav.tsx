"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { isSignedIn, signOut } from "@/lib/api";

const LINKS = [
  { href: "/dashboard", label: "Progress" },
  { href: "/sessions/new", label: "New interview" },
  { href: "/settings", label: "Settings" },
];

/** The join screen and the call are full screen, without the app's navigation. */
const FULL_SCREEN = /^\/sessions\/[^/]+\/(join|live)$/;

export default function Nav() {
  const path = usePathname();
  const router = useRouter();
  const [signedIn, setSignedIn] = useState(false);
  useEffect(() => setSignedIn(isSignedIn()), [path]);
  if (path && FULL_SCREEN.test(path)) return null;

  return (
    <nav className="nav" aria-label="Main">
      <Link href="/" className="brand"><span className="brand-mark" aria-hidden /><span className="brand-name">Interview practice</span></Link>
      {signedIn ? (
        <>
          {LINKS.map((l) => (
            <Link key={l.href} href={l.href} className={path?.startsWith(l.href) ? "active" : ""}
                  aria-current={path?.startsWith(l.href) ? "page" : undefined}>{l.label}</Link>
          ))}
          <a href="#" onClick={(e) => { e.preventDefault(); signOut(); router.push("/login"); }}>Sign out</a>
        </>
      ) : (
        <Link href="/login">Sign in</Link>
      )}
    </nav>
  );
}

/** Redirects to /login when there is no token; use at the top of private pages. */
export function useRequireAuth() {
  const router = useRouter();
  const [ready, setReady] = useState(false);
  useEffect(() => {
    if (!isSignedIn()) router.replace("/login");
    else setReady(true);
  }, [router]);
  return ready;
}
