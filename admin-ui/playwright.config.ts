import { defineConfig, devices } from "@playwright/test"

import { laneOutputDir, OUTPUT_DIR_ENV, OUTPUT_DIR_PREFIX } from "./e2e/lane.ts"

// The browser lane: real backend, real gateway, real Redis, real PostgreSQL
// (e2e/global-setup.ts).
// One worker, in order — the specs measure the shared audit stream before and after each
// action, and a second worker's reads would land inside that window.
//
// Failure artifacts go to a temp directory of the run's own, not to admin-ui/test-results/
// (#87): an error-context.md holds the failing page's text, and the admin screens show the
// run's raw keys and temporary passwords. The runner (e2e/run-lane.ts) hands it over and removes
// it once Playwright exits; a direct `playwright test` run makes one here instead, by the first
// process to load this file, and the workers that load it again inherit it. Either way global
// teardown deletes what the tests wrote into it (e2e/global-setup.ts). The console lane does the
// same, through the same functions (e2e-shared/lane.ts).
const outputDir = laneOutputDir(OUTPUT_DIR_ENV, OUTPUT_DIR_PREFIX)

export default defineConfig({
  testDir: "./e2e",
  testMatch: "*.spec.ts",
  outputDir,
  globalSetup: "./e2e/global-setup.ts",
  fullyParallel: false,
  workers: 1,
  forbidOnly: true,
  retries: 0,
  timeout: 60_000,
  reporter: [["list"]],
  use: {
    // No traces, screenshots or videos, as in the console lane: each would write those raw keys
    // and passwords to disk. A failure is read from the list reporter's output and the logs in
    // the run's work dir.
    trace: "off",
    screenshot: "off",
    video: "off",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
})
