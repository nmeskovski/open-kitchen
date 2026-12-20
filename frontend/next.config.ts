import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // A static site in out/, served by the FastAPI server on :8000 next to /api and /ws.
  output: "export",
  // GitHub Pages serves the static preview under /<repo>; unset everywhere else.
  basePath: process.env.NEXT_PUBLIC_BASE_PATH || undefined,
  trailingSlash: true,
  images: { unoptimized: true },
  // No Next.js dev badge: it overlaps the sidebar's profile button.
  devIndicators: false,
  // Teammates open the dev server through its LAN address.
  allowedDevOrigins: ["127.0.0.1", "*.local", "10.*.*.*", "172.*.*.*", "192.168.*.*"],
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
