// `npm run e2e:console [-- <playwright args>]`: run the console's browser lane, or report why
// it cannot run.
//
// The same gate as e2e/run-lane.ts, under its own flag: without LAG_CONSOLE_REQUIRE_E2E=1 a
// lane that cannot run (no docker, browser or uv) is reported as SKIPPED and exits 0; with
// the flag it exits 1. Invoking `playwright test --config playwright.console.config.ts`
// directly skips this gate: global setup then refuses to start on the same problems, always.

import { spawnSync } from "node:child_process"
import { mkdtempSync, rmSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

import { laneRequired, runtimeProblems, UI_ROOT } from "../e2e-shared/lane.ts"
import {
  CONSOLE_CONFIG,
  CONSOLE_OUTPUT_DIR_ENV,
  CONSOLE_OUTPUT_DIR_PREFIX,
  CONSOLE_REQUIRE_E2E_ENV,
} from "./lane.ts"

const required = laneRequired(CONSOLE_REQUIRE_E2E_ENV)
const problems = await runtimeProblems()
if (problems.length > 0) {
  const reason = problems.join("; ")
  if (required) {
    console.error(`console e2e: ${CONSOLE_REQUIRE_E2E_ENV}=1, but ${reason}`)
    process.exit(1)
  }
  console.log(
    `console e2e: SKIPPED — ${reason} (set ${CONSOLE_REQUIRE_E2E_ENV}=1 to fail instead)`
  )
  process.exit(0)
}

// The run's Playwright output directory (playwright.console.config.ts): global teardown deletes
// the failure artifacts in it, and Playwright writes its .last-run.json there after that, so
// the directory itself goes once Playwright has exited.
const outputDir = mkdtempSync(join(tmpdir(), CONSOLE_OUTPUT_DIR_PREFIX))
const result = spawnSync(
  "npx",
  ["playwright", "test", "--config", CONSOLE_CONFIG, ...process.argv.slice(2)],
  {
    cwd: UI_ROOT,
    stdio: "inherit",
    env: { ...process.env, [CONSOLE_OUTPUT_DIR_ENV]: outputDir },
  }
)
rmSync(outputDir, { recursive: true, force: true })
if (result.error) throw result.error
process.exit(result.status ?? 1)
