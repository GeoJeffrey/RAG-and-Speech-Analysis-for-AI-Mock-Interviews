import type { Metadata, Viewport } from "next";
import "@fontsource-variable/atkinson-hyperlegible-next";
import "@fontsource/courier-prime/400.css";
import "@fontsource/courier-prime/700.css";
import Nav from "@/components/Nav";
import "./globals.css";
import "./call.css";
import "./pages.css";

export const metadata: Metadata = {
  title: "Interview practice",
  description: "Practise job interviews on your own laptop: questions from your resume and the job, spoken like a real "
    + "video call, then notes that quote what you said.",
};

export const viewport: Viewport = { width: "device-width", initialScale: 1, themeColor: "#F3F5F8" };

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
