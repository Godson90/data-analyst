import { defineConfig } from "@playwright/test";

const BASE_URL = "http://127.0.0.1:3765";

/**
 * Local end-to-end suite (not part of CI). global-setup builds throwaway data, starts the
 * dev API on 8765 and the web app on 3765, and tears both down afterwards.
 * Tests change case state and share one stack, so they run one at a time.
 */
export default defineConfig({
  testDir: "./e2e",
  globalSetup: "./e2e/global-setup.ts",
  workers: 1,
  fullyParallel: false,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: [["list"]],
  use: { baseURL: BASE_URL, trace: "retain-on-failure" },
  projects: [
    { name: "desktop", testIgnore: /mobile\.spec\.ts/, use: { viewport: { width: 1280, height: 900 } } },
    { name: "mobile", testMatch: /mobile\.spec\.ts/, use: { viewport: { width: 390, height: 844 }, hasTouch: true } },
  ],
});
