import { defineConfig, devices } from "@playwright/test";

// E2E (T22): the real frontend (production build) + the real backend with offline stand-ins
// for the AI, PDF conversion and job-page fetching (backend/tests/e2e_server.py).
// `E2E_REAL_AI=1 npx playwright test rtl` runs the Arabic/Hebrew journeys on the real Gemini (T23).
const FRONTEND = "http://127.0.0.1:3100";
const BACKEND = "http://127.0.0.1:8001";

export default defineConfig({
  testDir: "./e2e",
  globalSetup: "./e2e/global-setup.ts",
  fullyParallel: false,
  workers: 1,
  timeout: 90_000,
  expect: { timeout: 20_000 },
  reporter: [["list"]],
  use: { baseURL: FRONTEND, trace: "retain-on-failure", acceptDownloads: true },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      command: "uv run python tests/e2e_server.py",
      cwd: "../backend",
      // E2E_REAL_AI=1 (Arabic/Hebrew journeys) passes through with the Gemini settings from the shell.
      env: { ...(process.env as Record<string, string>), PYTHONPATH: ".", E2E_BACKEND_PORT: "8001" },
      url: `${BACKEND}/api/v1/health/live`,
      timeout: 120_000,
      reuseExistingServer: false,
    },
    {
      command: "npm run build && npx next start -p 3100 -H 127.0.0.1",
      env: { BACKEND_URL: BACKEND },
      url: FRONTEND,
      timeout: 240_000,
      reuseExistingServer: false,
    },
  ],
});
