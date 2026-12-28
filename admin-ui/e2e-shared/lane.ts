// What every browser lane in admin-ui stands on, whichever product it tests: where the repo
// is, the Redis image, the timings, the flag that turns "cannot run" into a failure, the
// check that docker, uv and the Playwright chromium build are there, and where a run's failure
// artifacts go.
//
// Shared by the admin app's lane (../e2e) and the developer console's lane (../console-e2e),
// and owned by neither: nothing here knows about either product. Lane-specific settings stay in
// each lane's own lane.ts.

import { execFileSync, spawnSync } from "node:child_process"
import { existsSync, mkdtempSync, rmSync } from "node:fs"
import { tmpdir } from "node:os"
import { join, resolve } from "node:path"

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
  // Playwright's FORCE_COLOR would otherwise put colour codes into the path.
  return execFileSync("uv", ["cache", "dir", "--color", "never"], {
    encoding: "utf-8",
  }).trim()
}

// --- failure artifacts -----------------------------------------------------------------------

/** A lane's Playwright output directory (#83, #87). A failing test's artifacts land there, and
 * its error-context.md is the failing page's text — which, in either lane, can hold the run's
 * throwaway secrets and passwords — so it is a directory of the run's own under the system temp
 * dir, never admin-ui/test-results/. The lane's runner makes it and hands it over in `env`
 * (runPlaywright); under a direct `playwright test` run the first process to load the config
 * makes one here instead, and the workers that load the config again inherit it through `env`. */
export function laneOutputDir(env: string, prefix: string): string {
  return (process.env[env] ??= mkdtempSync(join(tmpdir(), prefix)))
}

/** Global teardown's part: deletes what the run's tests wrote into its output directory. What a
 * failure said is in the list reporter's output already. Playwright writes its .last-run.json
 * there after teardown, so the directory itself is the runner's to remove. */
export function removeLaneOutput(env: string): void {
  const outputDir = process.env[env]
  if (outputDir) rmSync(outputDir, { recursive: true, force: true })
}

/** `npx playwright test <args>` in admin-ui, with an output directory of the run's own handed
 * over in `env` and removed once Playwright has exited. Returns Playwright's exit status. */
export function runPlaywright(
  args: string[],
  env: string,
  prefix: string
): number {
  const outputDir = mkdtempSync(join(tmpdir(), prefix))
  const result = spawnSync("npx", ["playwright", "test", ...args], {
    cwd: UI_ROOT,
    stdio: "inherit",
    env: { ...process.env, [env]: outputDir },
  })
  rmSync(outputDir, { recursive: true, force: true })
  if (result.error) throw result.error
  return result.status ?? 1
}
