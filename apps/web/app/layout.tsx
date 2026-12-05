import type { Metadata, Viewport } from "next";
import "@fontsource-variable/manrope";
import "@fontsource/source-serif-4/400.css";
import "@fontsource/source-serif-4/600.css";
import Nav from "@/components/Nav";
import "./globals.css";
import "./call.css";
import "./pages.css";

export const metadata: Metadata = {
  title: "Interview practice",
  description: "Practise job interviews on your own laptop: questions from your resume and the job, spoken like a real "
    + "video call, with feedback that quotes what you said.",
};

export const viewport: Viewport = { width: "device-width", initialScale: 1, themeColor: "#EEF1F4" };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <Nav />
        {children}
      </body>
    </html>
  );
}
