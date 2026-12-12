// Builds the UI, starts Redis, PostgreSQL and the backend serving that build, and hands the
// lane to the workers through LANE_STATE_ENV; on the way out stops them and deletes the run's
// Playwright output directory. Refuses to start on any missing piece — the skip, when there is
// one, is `npm run e2e`'s decision (run-lane.ts), never this one's.

import { execFileSync } from "node:child_process"
import { mkdtempSync } from "node:fs"
import { tmpdir } from "node:os"
import { join, resolve } from "node:path"

import {
  issueOperators,
  psql,
  removeContainer,
  startBackend,
  startPostgres,
  startRedis,
  stopBackend,
  type Backend,
} from "./infra.ts"
import {
  LANE_STATE_ENV,
  laneProblems,
  migrationFile,
  OUTPUT_DIR_ENV,
  PG_APP_ROLE,
  removeLaneOutput,
  UI_ROOT,
  type LaneState,
} from "./lane.ts"
import { seedSql } from "./seed.ts"

export default async function globalSetup(): Promise<() => Promise<void>> {
  const problems = await laneProblems()
  if (problems.length > 0)
    throw new Error(`the admin-ui e2e lane cannot run: ${problems.join("; ")}`)

  // The lane tests the build the backend serves, so it is rebuilt from the sources first.
  execFileSync("npm", ["run", "build"], { cwd: UI_ROOT, stdio: "inherit" })

  const workDir = mkdtempSync(join(resolve(tmpdir()), "lag-admin-ui-e2e-"))
  console.log(`admin-ui e2e: work dir (backend log) ${workDir}`)
  const containers: string[] = []
  let backend: Backend | null = null
  // The log stays for diagnosis. The run's failure artifacts do not: they can hold its raw keys
  // and temporary passwords (playwright.config.ts), and what a failure said is in the list
  // reporter's output already.
  const teardown = async () => {
    if (backend !== null) await stopBackend(backend)
    for (const container of containers) removeContainer(container)
    removeLaneOutput(OUTPUT_DIR_ENV)
  }
  try {
    const operators = issueOperators()
    const redis = await startRedis()
    containers.push(redis.container)
    const postgres = await startPostgres(migrationFile())
    containers.push(postgres.container)
    psql(postgres.container, seedSql(), PG_APP_ROLE)
    backend = await startBackend({
      workDir,
      redisUrl: redis.url,
      dsn: postgres.dsn,
      operators: operators.line,
      // Test-only, this lane only: it signs the keys the specs issue.
      pepper: `e2e-pepper-${crypto.randomUUID()}`,
    })
    const state: LaneState = {
      url: backend.url,
      redisUrl: redis.url,
      pgContainer: postgres.container,
      passwords: operators.passwords,
    }
    process.env[LANE_STATE_ENV] = JSON.stringify(state)
  } catch (error) {
    await teardown()
    throw error
  }
  return teardown
}
