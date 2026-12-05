import type { NextConfig } from "next";

// The browser always calls the API on the same origin (/api/v1, /health). In the cloud, Caddy routes those paths to
// the API before they reach Next; in development and on the shop's local server, Next forwards them here.
// Standalone builds freeze this value at build time: pass API_INTERNAL_URL as a build argument.
const api = process.env.API_INTERNAL_URL ?? "http://localhost:8000";

const config: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  reactStrictMode: true,
  async rewrites() {
    return [
      { source: "/api/:path*", destination: `${api}/api/:path*` },
      { source: "/health/:path*", destination: `${api}/health/:path*` },
    ];
  },
  async headers() {
    return [
      {
        source: "/sw.js",
        headers: [
          { key: "Cache-Control", value: "no-cache" },
          { key: "Service-Worker-Allowed", value: "/" },
        ],
      },
    ];
  },
};

export default config;
