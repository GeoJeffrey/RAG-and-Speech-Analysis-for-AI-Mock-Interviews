"use client";
import { ReactNode } from "react";
import { MediaProvider } from "@/lib/media/MediaProvider";

/** The join screen and the call share one microphone/camera stream: opened on
 * the join screen, kept across the move into the call, stopped when leaving. */
export default function SessionLayout({ children }: { children: ReactNode }) {
  return <MediaProvider>{children}</MediaProvider>;
}
