// The real gateway behind the console lane, started the way an operator starts it.

import { spawn } from "node:child_process"
import { closeSync, openSync, readFileSync } from "node:fs"
import { join } from "node:path"

import {
  freePort,
  ProbeFatal,
  stopBackend,
  waitUntil,
  type Backend,
} from "../e2e/infra.ts"
import { BACKEND_START_TIMEOUT_MS, REPO_ROOT, uvCacheDir } from "../e2e/lane.ts"
import {
  BROWSER_HOST,
  CONSOLE_KEY_PREFIX,
  GATEWAY_ENV_PREFIX,
  GATEWAY_LOG,
  HEALTH_PATH,
  LOOPBACK_HOST,
  UPSTREAM_TIMEOUT_SECONDS,
} from "./lane.ts"

export type Gateway = Backend & { origin: string }

export async function startGateway(options: {
  workDir: string
  redisUrl: string
  providerKey: string
  pepper: string
  adminToken: string
}): Promise<Gateway> {
  const port = await freePort()
  // A port nothing listens on: the provider is never called, and a URL that answered would
  // hide a call that should not have happened.
  const providerPort = await freePort()
  const env: NodeJS.ProcessEnv = {}
  for (const [name, value] of Object.entries(process.env)) {
    if (!name.toUpperCase().startsWith(GATEWAY_ENV_PREFIX)) env[name] = value
  }
  const origin = `http://${BROWSER_HOST}:${port}`
  Object.assign(env, {
    UV_CACHE_DIR: uvCacheDir(),
    // Each log line reaches the file as it is written, so a test reading the log after a
    // request sees that request's lines.
    PYTHONUNBUFFERED: "1",
    LAG_PROVIDER_BASE_URL: `http://${LOOPBACK_HOST}:${providerPort}`,
    LAG_PROVIDER_API_KEY: options.providerKey,
    LAG_SECRET_PEPPER: options.pepper,
    LAG_ADMIN_TOKEN: options.adminToken,
    LAG_REDIS_URL: options.redisUrl,
    LAG_REDIS_KEY_PREFIX: CONSOLE_KEY_PREFIX,
    LAG_CONSOLE_ALLOWED_ORIGINS: origin,
    LAG_UPSTREAM_TIMEOUT_SECONDS: String(UPSTREAM_TIMEOUT_SECONDS),
  })
  const log = join(options.workDir, GATEWAY_LOG)
  const logFd = openSync(log, "w")
  const child = spawn(
    "uv",
    [
      "run",
      "uvicorn",
      "--factory",
      "llm_auth_gateway.app:create_app",
      "--host",
      LOOPBACK_HOST,
      "--port",
      String(port),
    ],
    {
      cwd: REPO_ROOT,
      env,
      // Its own process group, so teardown stops uv and the python it started together.
      detached: true,
      stdio: ["ignore", logFd, logFd],
    }
  )
  closeSync(logFd)
  const url = `http://${LOOPBACK_HOST}:${port}`
  const gateway: Gateway = { url, origin, process: child, log }
  try {
    await waitUntil("the gateway", BACKEND_START_TIMEOUT_MS, async () => {
      if (child.exitCode !== null) {
        throw new ProbeFatal(
          `the gateway exited (${child.exitCode}):\n${readFileSync(log, "utf-8")}`
        )
      }
      return (await fetch(`${url}${HEALTH_PATH}`)).ok
    })
  } catch (error) {
    await stopBackend(gateway)
    throw error
  }
  return gateway
}
