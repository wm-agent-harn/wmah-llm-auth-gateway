// What every browser lane in admin-ui stands on, whichever product it tests: where the repo
// is, the Redis image, the timings, the flag that turns "cannot run" into a failure, and the
// check that docker, uv and the Playwright chromium build are there.
//
// Shared by the admin app's lane (../e2e) and the developer console's lane (../console-e2e),
// and owned by neither: nothing here knows about either product. Lane-specific settings stay in
// each lane's own lane.ts.

import { execFileSync, spawnSync } from "node:child_process"
import { existsSync } from "node:fs"
import { resolve } from "node:path"

export const UI_ROOT = resolve(import.meta.dirname, "..")
export const REPO_ROOT = resolve(UI_ROOT, "..")

export const REDIS_IMAGE = process.env.LAG_TEST_REDIS_IMAGE || "redis:7-alpine"

// --- timings ---------------------------------------------------------------------------------

export const READY_TIMEOUT_MS = 120_000
export const BACKEND_START_TIMEOUT_MS = 60_000
export const POLL_INTERVAL_MS = 250
// How long a test waits for a request it is checking did NOT happen to have landed.
export const SETTLE_MS = 1_500

// --- availability ----------------------------------------------------------------------

/** Whether `flagEnv` makes a lane that cannot run a failure: '1' does; '0' or unset lets the
 * lane's runner report it as skipped; anything else is refused, so a typo cannot quietly switch
 * the requirement off. */
export function laneRequired(flagEnv: string): boolean {
  const flag = (process.env[flagEnv] ?? "").trim()
  if (flag === "1") return true
  if (flag === "" || flag === "0") return false
  throw new Error(
    `${flagEnv} must be '1', '0' or unset (got ${JSON.stringify(flag)})`
  )
}

function commandWorks(command: string, args: string[]): boolean {
  const result = spawnSync(command, args, { stdio: "ignore" })
  return result.error === undefined && result.status === 0
}

/** What every browser lane here stands on — docker, uv and the Playwright chromium build —
 * that is missing, as sentences; empty when it can run. */
export async function runtimeProblems(): Promise<string[]> {
  const problems: string[] = []
  if (!commandWorks("docker", ["--version"])) {
    problems.push("docker is not installed")
  } else if (!commandWorks("docker", ["info"])) {
    problems.push("the docker daemon is unavailable")
  }
  if (!commandWorks("uv", ["--version"]))
    problems.push("uv is not installed (the backend runs via `uv run`)")
  const { chromium } = await import("@playwright/test")
  if (!existsSync(chromium.executablePath())) {
    problems.push(
      "the Playwright chromium build is not installed (npx playwright install chromium)"
    )
  }
  return problems
}

export function uvCacheDir(): string {
  return execFileSync("uv", ["cache", "dir"], { encoding: "utf-8" }).trim()
}
