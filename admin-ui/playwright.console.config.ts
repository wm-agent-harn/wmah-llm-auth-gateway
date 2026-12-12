import { defineConfig, devices } from "@playwright/test"

import { laneOutputDir } from "./e2e-shared/lane.ts"
import {
  CONSOLE_OUTPUT_DIR_ENV,
  CONSOLE_OUTPUT_DIR_PREFIX,
} from "./console-e2e/lane.ts"

// The developer console's browser lane (#81): the real gateway over a throwaway Redis
// (console-e2e/global-setup.ts), driven at /console. Kept apart from playwright.config.ts,
// whose testDir is ./e2e, so neither lane collects the other's specs. One worker, in order:
// the specs share one gateway and read its one log, and logout.spec.ts demotes their one Redis
// -- global setup refuses to start on more than one worker (console-e2e/global-setup.ts).
const BFCACHE_SPEC = "bfcache.spec.ts"
// Failure artifacts go here, not to admin-ui/test-results/: an error-context.md holds the
// failing page's text, the run's throwaway secrets among it. The runner (console-e2e/run-lane.ts)
// hands over a temp directory and removes it once Playwright exits; a direct
// `playwright test --config` run makes one here instead, by the first process to load this
// file, and the workers that load it again inherit it. Either way global teardown deletes what
// the tests wrote into it (console-e2e/global-setup.ts). The admin lane does the same, through
// the same functions (e2e-shared/lane.ts).
const outputDir = laneOutputDir(
  CONSOLE_OUTPUT_DIR_ENV,
  CONSOLE_OUTPUT_DIR_PREFIX
)

export default defineConfig({
  testDir: "./console-e2e",
  testMatch: "*.spec.ts",
  outputDir,
  globalSetup: "./console-e2e/global-setup.ts",
  fullyParallel: false,
  workers: 1,
  forbidOnly: true,
  retries: 0,
  timeout: 60_000,
  reporter: [["list"]],
  use: {
    // No traces, screenshots or videos: these pages hold one-time secrets and passwords, and
    // each would write them to disk.
    trace: "off",
    screenshot: "off",
    video: "off",
  },
  projects: [
    {
      name: "chromium",
      testIgnore: BFCACHE_SPEC,
      use: { ...devices["Desktop Chrome"] },
    },
    {
      // Playwright passes --disable-back-forward-cache, and its headless shell keeps the cache
      // off regardless (measured: BackForwardCacheDisabledForDelegate). The full Chromium
      // build in new headless mode, without that flag, restores from it.
      name: "chromium-bfcache",
      testMatch: BFCACHE_SPEC,
      use: {
        ...devices["Desktop Chrome"],
        channel: "chromium",
        launchOptions: { ignoreDefaultArgs: ["--disable-back-forward-cache"] },
      },
    },
  ],
})
