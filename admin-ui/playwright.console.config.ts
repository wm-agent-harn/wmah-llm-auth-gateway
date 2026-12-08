import { defineConfig, devices } from "@playwright/test"

// The developer console's browser lane (#81): the real gateway over a throwaway Redis
// (console-e2e/global-setup.ts), driven at /console. Kept apart from playwright.config.ts,
// whose testDir is ./e2e, so neither lane collects the other's specs. One worker, in order:
// the specs share one gateway and read its one log.
const BFCACHE_SPEC = "bfcache.spec.ts"

export default defineConfig({
  testDir: "./console-e2e",
  testMatch: "*.spec.ts",
  globalSetup: "./console-e2e/global-setup.ts",
  fullyParallel: false,
  workers: 1,
  forbidOnly: true,
  retries: 0,
  timeout: 60_000,
  reporter: [["list"]],
  use: {
    // No traces: these pages hold one-time secrets and passwords, and a trace would write
    // them into test-results/.
    trace: "off",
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
