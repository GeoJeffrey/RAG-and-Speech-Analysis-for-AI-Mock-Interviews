import type { MetadataRoute } from "next";

export default function manifest(): MetadataRoute.Manifest {
  return {
    name: "Rehearse.ai",
    short_name: "Rehearse.ai",
    description: "Multimodal AI Mock Interview Engine with RAG, Speech & Eye-Tracking Analysis",
    start_url: "/",
    display: "standalone",
    background_color: "#F3F5F8",
    theme_color: "#F3F5F8",
    icons: [
      { src: "/brand/icon.svg", sizes: "any", type: "image/svg+xml" },
      { src: "/brand/apple-touch-icon.png", sizes: "180x180", type: "image/png" },
    ],
  };
}
