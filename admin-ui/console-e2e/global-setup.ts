// Starts Redis and the real gateway, hands the lane to the workers through
// CONSOLE_LANE_STATE_ENV, and on the way out stops both, deletes the run's Playwright output
// directory, and reads the gateway's log for the run's own secrets and for any secret-shaped
// value. Refuses to start on more than one worker, and on any missing piece — the skip, when
// there is one, is `npm run e2e:console`'s decision (run-lane.ts), never this one's.

import { randomUUID } from "node:crypto"
import { mkdtempSync, readFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join, resolve } from "node:path"

import type { FullConfig } from "@playwright/test"
import { createClient } from "redis"

import {
  generatedSecret,
  LOOPBACK_HOST,
  startGateway,
  type Gateway,
} from "../e2e-shared/gateway.ts"
import {
  freePort,
  removeLabelled,
  startRedis,
  stopBackend,
} from "../e2e-shared/infra.ts"
import { removeLaneOutput, runtimeProblems } from "../e2e-shared/lane.ts"
import { expiringSoonDays } from "./gateway.ts"
import {
  CONSOLE_CONTAINER_LABEL,
  CONSOLE_KEY_PREFIX,
  CONSOLE_LANE_STATE_ENV,
  CONSOLE_OUTPUT_DIR_ENV,
  CONSOLE_PROVIDER,
  CONSOLE_STREAM_KEY,
  MS_PER_DAY,
  SECRET_PREFIXES,
  SECRET_VALUE_CHARS,
  type ConsoleLaneState,
} from "./lane.ts"

/** Begins the usage stream longer ago than the console shows. On a new one the usage starts with
 * the first event, and the past uses usage.spec.ts records would be from before it. */
async function beginUsageStream(redisUrl: string): Promise<void> {
  const client = createClient({ url: redisUrl })
  await client.connect()
  try {
    const at = Date.now() - 40 * MS_PER_DAY
    await client.xAdd(CONSOLE_STREAM_KEY, `${at}-0`, { event_kind: "e2e" })
  } finally {
    await client.close()
  }
}

export default async function globalSetup(
  config: FullConfig
): Promise<() => Promise<void>> {
  // Before anything starts. logout.spec.ts demotes the one Redis every spec here stands on
  // (REPLICAOF), so it is safe only while no other test runs beside it; the config holds the
  // lane to one worker (playwright.console.config.ts), and a --workers flag or an edit there
  // would otherwise turn that into other specs failing for no reason of their own.
  if (config.workers > 1)
    throw new Error(
      `the console e2e lane runs on one worker, not ${config.workers}: logout.spec.ts demotes the Redis the whole lane shares (REPLICAOF), and a test running beside it would fail for no reason of its own`
    )
  const problems = await runtimeProblems()
  if (problems.length > 0)
    throw new Error(`the console e2e lane cannot run: ${problems.join("; ")}`)

  const workDir = mkdtempSync(join(resolve(tmpdir()), "lag-console-e2e-"))
  console.log(`console e2e: work dir (gateway log) ${workDir}`)
  // The run's own secrets, the ones app.py hands configure_logging to redact. Kept here by
  // name so teardown can look for each in the log and report a leak by name, never by value.
  const secrets = {
    providerKey: generatedSecret(),
    pepper: generatedSecret(),
    adminToken: generatedSecret(),
  }
  // This run's containers, and only this run's: removed by this label on the way out.
  const label = `${CONSOLE_CONTAINER_LABEL}=${randomUUID()}`
  let gateway: Gateway | null = null
  const stop = async () => {
    if (gateway !== null) await stopBackend(gateway)
    removeLabelled(label)
  }
  try {
    const redis = await startRedis(label)
    await beginUsageStream(redis.url)
    gateway = await startGateway({
      workDir,
      redisUrl: redis.url,
      keyPrefix: CONSOLE_KEY_PREFIX,
      // A port nothing listens on: the provider is never called, and a URL that answered would
      // hide a call that should not have happened.
      providers: [
        {
          name: CONSOLE_PROVIDER,
          url: `http://${LOOPBACK_HOST}:${await freePort()}`,
          key: secrets.providerKey,
        },
      ],
      pepper: secrets.pepper,
      adminToken: secrets.adminToken,
    })
    const state: ConsoleLaneState = {
      origin: gateway.origin,
      direct: gateway.url,
      adminToken: secrets.adminToken,
      log: gateway.log,
      redisUrl: redis.url,
      expiringSoonDays: expiringSoonDays(),
    }
    process.env[CONSOLE_LANE_STATE_ENV] = JSON.stringify(state)
  } catch (error) {
    await stop()
    throw error
  }
  const log = gateway.log
  // The log stays for diagnosis. Each spec checks it for the exact values it saw; this reads
  // it once more after the gateway has stopped and flushed, for the run's own secrets -- which
  // no spec holds as a value it saw -- and for any value of the three secret shapes at all.
  return async () => {
    await stop()
    // The run's failure artifacts can hold its secrets (playwright.console.config.ts); what a
    // failure said is in the list reporter's output already.
    removeLaneOutput(CONSOLE_OUTPUT_DIR_ENV)
    const text = readFileSync(log, "utf-8")
    const named = Object.entries(secrets)
      .filter(([, value]) => text.includes(value))
      .map(([name]) => name)
    // A value, not the prefix alone: logging.py leaves "lag_sk_[REDACTED]" where it redacted.
    const found = SECRET_PREFIXES.filter((prefix) =>
      new RegExp(`${prefix}${SECRET_VALUE_CHARS}`).test(text)
    )
    const carried = [
      ...named.map((name) => `the run's ${name}`),
      ...found.map((prefix) => `${prefix} values`),
    ]
    if (carried.length > 0)
      throw new Error(`the gateway log ${log} carries ${carried.join(", ")}`)
  }
}
