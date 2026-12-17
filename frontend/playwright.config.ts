// Playwright settings for the E2E journey tests (Story 8.4).
// The tests drive the REAL stack (Caddy -> frontend/backend/worker, FakeAI) at https://localhost.
// Start it first: see "E2E tests" in the README. There is no webServer here on purpose.
import { defineConfig, devices } from "@playwright/test";
import { BASE_URL } from "./e2e/support/api";

const CI = !!process.env.CI;

// Two widths (NFR-6): a cheap Android phone, and a laptop. Viewport only: Firefox has no "isMobile".
const WIDTHS = {
  phone: { width: 360, height: 740 },
  desktop: { width: 1280, height: 800 },
};
// Three engines (UX-DR35): Chrome on Android, Safari on iOS, and Firefox.
const BROWSERS = {
  chromium: devices["Desktop Chrome"],
  webkit: devices["Desktop Safari"],
  firefox: devices["Desktop Firefox"],
};

export default defineConfig({
  testDir: "./e2e",
  // ".e2e.ts", not ".test.ts": Vitest's default pattern must not pick these up.
  testMatch: "**/*.e2e.ts",
  // A journey waits for real worker replies, and the Chat Page polls every 5 s. UJ-2 (three people,
  // ten steps) took 72 s on WebKit desktop under Windows, so 120 s leaves a safe margin.
  timeout: 120_000,
  expect: { timeout: 15_000 },
  retries: CI ? 2 : 0,
  // The Docker stack and the browsers share one machine. Measured (Story 8.4): with 6 tests at once
  // the laptop hit 100% CPU (sign-up password hashing + Postgres) and journeys timed out; with 3,
  // WebKit desktop still starved (one click took 15 s). 2 everywhere: a CI runner has 4 vCPUs.
  workers: 2,
  // CI: "list" shows each test in the job log, "html" is the report (with traces) kept on failure,
  // "github" marks the failed line in the PR.
  reporter: CI ? [["list"], ["html", { open: "never" }], ["github"]] : "list",
  // These options also apply to extra contexts made with browser.newContext() in a test.
  use: {
    baseURL: BASE_URL,
    // Caddy's own local certificate (tls internal) is not trusted by the browsers.
    ignoreHTTPSErrors: true,
    // A failed test keeps a trace: every step, screenshot and network call (open with show-report).
    trace: "retain-on-failure",
  },
  projects: Object.entries(BROWSERS).flatMap(([browser, device]) =>
    Object.entries(WIDTHS).map(([width, viewport]) => ({
      name: `${browser}-${width}`,
      use: { ...device, viewport },
    })),
  ),
});
