import type { NextConfig } from "next";

const nextConfig: NextConfig = {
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
