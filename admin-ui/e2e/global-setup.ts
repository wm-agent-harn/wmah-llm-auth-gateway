// Builds the UI, starts Redis, PostgreSQL, the backend serving that build, and the gateway with
// its two fake providers, and hands the lane to the workers through LANE_STATE_ENV; on the way
// out stops them and deletes the run's Playwright output directory. Refuses to start on any
// missing piece — the skip, when there is one, is `npm run e2e`'s decision (run-lane.ts), never
// this one's.

import { execFileSync } from "node:child_process"
import { mkdtempSync, readFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join, resolve } from "node:path"

import {
  generatedSecret,
  startGateway,
  type Gateway,
} from "../e2e-shared/gateway.ts"
import {
  startProvider,
  stopProvider,
  type FakeProvider,
} from "../e2e-shared/provider.ts"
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
  KEY_PREFIX,
  LANE_STATE_ENV,
  laneProblems,
  migrationFile,
  OUTPUT_DIR_ENV,
  PG_APP_ROLE,
  PROVIDER_NAMES,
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
  console.log(`admin-ui e2e: work dir (backend and gateway logs) ${workDir}`)
  const containers: string[] = []
  const providers: FakeProvider[] = []
  let backend: Backend | null = null
  let gateway: Gateway | null = null
  // The run's own, by name, so that a leak is reported without its value.
  const secrets: Record<string, string> = {
    pepper: generatedSecret(),
    "admin token": generatedSecret(),
  }
  // The logs stay for diagnosis. The run's failure artifacts do not: they can hold its raw keys
  // and temporary passwords (playwright.config.ts), and what a failure said is in the list
  // reporter's output already.
  const teardown = async () => {
    if (gateway !== null) await stopBackend(gateway)
    if (backend !== null) await stopBackend(backend)
    for (const provider of providers) stopProvider(provider)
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
    // It signs the keys the specs issue, and the gateway checks them with the same one.
    const { pepper } = secrets
    backend = await startBackend({
      workDir,
      redisUrl: redis.url,
      dsn: postgres.dsn,
      operators: operators.line,
      pepper,
    })
    for (const name of PROVIDER_NAMES) {
      const provider = await startProvider(name)
      providers.push(provider)
      secrets[`key of provider ${name}`] = provider.key
    }
    gateway = await startGateway({
      workDir,
      redisUrl: redis.url,
      keyPrefix: KEY_PREFIX,
      providers,
      pepper,
      adminToken: secrets["admin token"],
    })
    const [alpha, beta] = providers.map(({ name, url, key }) => ({
      name,
      url,
      key,
    }))
    const state: LaneState = {
      url: backend.url,
      gatewayUrl: gateway.url,
      providers: { alpha, beta },
      redisUrl: redis.url,
      pgContainer: postgres.container,
      passwords: operators.passwords,
    }
    process.env[LANE_STATE_ENV] = JSON.stringify(state)
  } catch (error) {
    await teardown()
    throw error
  }
  const logs = [backend.log, gateway.log]
  // Read once both have stopped and flushed, as the console lane does.
  return async () => {
    await teardown()
    for (const log of logs) {
      const text = readFileSync(log, "utf-8")
      const carried = Object.keys(secrets).filter((name) =>
        text.includes(secrets[name])
      )
      if (carried.length > 0)
        throw new Error(`${log} carries the run's ${carried.join(", ")}`)
    }
  }
}
