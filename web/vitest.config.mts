import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

const here = (p: string) => fileURLToPath(new URL(p, import.meta.url));

const shared = {
  resolve: {
    alias: {
      "@": here("./"),
      "server-only": here("./test/server-only-stub.ts"),
    },
  },
};

export default defineConfig({
  test: {
    projects: [
      {
        ...shared,
        test: { name: "node", environment: "node", include: ["**/*.test.ts"], exclude: ["node_modules/**", "e2e/**", ".next/**"] },
      },
      {
        ...shared,
        test: { name: "dom", environment: "jsdom", include: ["**/*.test.tsx"], exclude: ["node_modules/**", "e2e/**", ".next/**"] },
      },
    ],
  },
});
