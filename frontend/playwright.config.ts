import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end tests against a running stack (API + worker data + Next.js):
 *   make db-up && make run   (API on :8000)  and  npm run build && npm run start (:3000)
 * They act on real tickets (approve / edit), so they need tickets awaiting review.
 */
export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3000",
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
