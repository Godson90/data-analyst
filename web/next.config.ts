import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Self-contained server for the container image (.next/standalone).
  output: "standalone",
  poweredByHeader: false,
  // Dev server accepts 127.0.0.1 as well as localhost (otherwise client JS and HMR are blocked).
  allowedDevOrigins: ["127.0.0.1"],
  // Pages are request-time only (auditor data + bearer token): nothing is fetched at build.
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
