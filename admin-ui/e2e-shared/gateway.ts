// The real gateway, started the way an operator starts it: what the console lane tests, and
// what the admin lane calls to see whether a model an operator added is served (#127).

import { spawn } from "node:child_process"
import { randomBytes } from "node:crypto"
import { closeSync, openSync } from "node:fs"
import { join } from "node:path"

import { freePort, waitForBackend, type Backend } from "./infra.ts"
import { REPO_ROOT, uvCacheDir } from "./lane.ts"

// Every variable the gateway reads (config.py, env_prefix LAG_): cleared from the inherited
// environment so a developer's own settings cannot leak into a lane.
const GATEWAY_ENV_PREFIX = "LAG_"
// The gateway listens on the loopback address; the browser reaches it as localhost, which is
// a secure context over plain http, so the Secure session cookie is kept and
// navigator.clipboard exists.
export const LOOPBACK_HOST = "127.0.0.1"
const BROWSER_HOST = "localhost"
// The fake providers answer at once; the gateway only needs a timeout to start.
const UPSTREAM_TIMEOUT_SECONDS = 5
const GATEWAY_LOG = "gateway.log"
export const HEALTH_PATH = "/healthz"
// Byte length of each generated secret (provider key, pepper, admin token) before encoding.
export const GENERATED_SECRET_BYTES = 32

export type Gateway = Backend & { origin: string }

/** A secret generated for one run, held in its process tree and never written to disk. */
export function generatedSecret(): string {
  return randomBytes(GENERATED_SECRET_BYTES).toString("base64url")
}

/** One connected provider: its name in lower case, its URL and the key it is called with. */
export type ProviderConnection = { name: string; url: string; key: string }

export async function startGateway(options: {
  workDir: string
  redisUrl: string
  keyPrefix: string
  providers: ProviderConnection[]
  pepper: string
  adminToken: string
}): Promise<Gateway> {
  const port = await freePort()
  const env: NodeJS.ProcessEnv = {}
  for (const [name, value] of Object.entries(process.env)) {
    if (!name.toUpperCase().startsWith(GATEWAY_ENV_PREFIX)) env[name] = value
  }
  for (const { name, url, key } of options.providers) {
    env[`LAG_PROVIDERS__${name.toUpperCase()}__BASE_URL`] = url
    env[`LAG_PROVIDERS__${name.toUpperCase()}__API_KEY`] = key
  }
  const origin = `http://${BROWSER_HOST}:${port}`
  Object.assign(env, {
    UV_CACHE_DIR: uvCacheDir(),
    // Each log line reaches the file as it is written, so a test reading the log after a
    // request sees that request's lines.
    PYTHONUNBUFFERED: "1",
    LAG_SECRET_PEPPER: options.pepper,
    LAG_ADMIN_TOKEN: options.adminToken,
    LAG_REDIS_URL: options.redisUrl,
    LAG_REDIS_KEY_PREFIX: options.keyPrefix,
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
  await waitForBackend(
    "the gateway",
    gateway,
    async () => (await fetch(`${url}${HEALTH_PATH}`)).ok
  )
  return gateway
}
