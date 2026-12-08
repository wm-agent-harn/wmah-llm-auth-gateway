// Starts Redis and the real gateway, hands the lane to the workers through
// CONSOLE_LANE_STATE_ENV, and on the way out stops both and reads the gateway's log for any
// secret-shaped value. Refuses to start on any missing piece — the skip, when there is one,
// is `npm run e2e:console`'s decision (run-lane.ts), never this one's.

import { randomBytes } from "node:crypto"
import { mkdtempSync, readFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join, resolve } from "node:path"

import { removeContainer, startRedis, stopBackend } from "../e2e/infra.ts"
import { runtimeProblems } from "../e2e/lane.ts"
import { startGateway, type Gateway } from "./gateway.ts"
import {
  CONSOLE_LANE_STATE_ENV,
  GENERATED_SECRET_BYTES,
  SECRET_PREFIXES,
  SECRET_VALUE_CHARS,
  type ConsoleLaneState,
} from "./lane.ts"

// Generated for this run, held in this process tree's environment, never written to disk.
const generatedSecret = () =>
  randomBytes(GENERATED_SECRET_BYTES).toString("base64url")

export default async function globalSetup(): Promise<() => Promise<void>> {
  const problems = await runtimeProblems()
  if (problems.length > 0)
    throw new Error(`the console e2e lane cannot run: ${problems.join("; ")}`)

  const workDir = mkdtempSync(join(resolve(tmpdir()), "lag-console-e2e-"))
  console.log(`console e2e: work dir (gateway log) ${workDir}`)
  const containers: string[] = []
  let gateway: Gateway | null = null
  const stop = async () => {
    if (gateway !== null) await stopBackend(gateway)
    for (const container of containers) removeContainer(container)
  }
  try {
    const redis = await startRedis()
    containers.push(redis.container)
    const adminToken = generatedSecret()
    gateway = await startGateway({
      workDir,
      redisUrl: redis.url,
      providerKey: generatedSecret(),
      pepper: generatedSecret(),
      adminToken,
    })
    const state: ConsoleLaneState = {
      origin: gateway.origin,
      direct: gateway.url,
      adminToken,
      log: gateway.log,
    }
    process.env[CONSOLE_LANE_STATE_ENV] = JSON.stringify(state)
  } catch (error) {
    await stop()
    throw error
  }
  const log = gateway.log
  // The log stays for diagnosis. Each spec checks it for the exact values it saw; this reads
  // it once more after the gateway has stopped and flushed, for any value of the three
  // secret shapes at all.
  return async () => {
    await stop()
    const text = readFileSync(log, "utf-8")
    // A value, not the prefix alone: logging.py leaves "lag_sk_[REDACTED]" where it redacted.
    const found = SECRET_PREFIXES.filter((prefix) =>
      new RegExp(`${prefix}${SECRET_VALUE_CHARS}`).test(text)
    )
    if (found.length > 0)
      throw new Error(
        `the gateway log ${log} carries ${found.join(", ")} values`
      )
  }
}
