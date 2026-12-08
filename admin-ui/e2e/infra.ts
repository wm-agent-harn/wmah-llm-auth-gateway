// Docker Redis, docker PostgreSQL and the backend process behind the lane.

import {
  execFileSync,
  spawn,
  spawnSync,
  type ChildProcess,
} from "node:child_process"
import { closeSync, openSync, readFileSync } from "node:fs"
import { createServer } from "node:net"
import { join } from "node:path"
import { setTimeout as sleep } from "node:timers/promises"
import { createClient } from "redis"

import { SESSION_PATH } from "../src/lib/constants.ts"
import {
  BACKEND_START_TIMEOUT_MS,
  KEY_PREFIX,
  OPERATOR_NAMES,
  PG_APP_PASSWORD,
  PG_APP_ROLE,
  PG_DATABASE,
  PG_SUPERUSER_PASSWORD,
  POLL_INTERVAL_MS,
  POSTGRES_IMAGE,
  READY_TIMEOUT_MS,
  REDIS_IMAGE,
  REPO_ROOT,
  UI_DIST,
  uvCacheDir,
  type OperatorName,
} from "./lane.ts"

const CONTAINER_LABEL = "lag-admin-ui-e2e=1"

export function docker(
  args: string[],
  options: { input?: string; timeout?: number } = {}
): string {
  return execFileSync("docker", args, {
    encoding: "utf-8",
    input: options.input,
    timeout: options.timeout,
    stdio: ["pipe", "pipe", "pipe"],
  }).trim()
}

/** Thrown from a readiness probe when waiting longer cannot help (the process died). */
export class ProbeFatal extends Error {}

/** Poll until `probe` is true. A probe that throws is "not ready yet" — the service is
 * still starting — and the last such error is reported if the deadline passes. */
export async function waitUntil(
  what: string,
  timeoutMs: number,
  probe: () => Promise<boolean>
): Promise<void> {
  const deadline = Date.now() + timeoutMs
  let lastError: unknown = null
  for (;;) {
    try {
      if (await probe()) return
    } catch (error) {
      if (error instanceof ProbeFatal) throw error
      lastError = error
    }
    if (Date.now() > deadline) {
      const cause = lastError instanceof Error ? `: ${lastError.message}` : ""
      throw new Error(`${what} did not become ready in ${timeoutMs} ms${cause}`)
    }
    await sleep(POLL_INTERVAL_MS)
  }
}

function publishedPort(container: string, port: number): string {
  return docker(["port", container, `${port}/tcp`])
    .split("\n")[0]
    .split(":")
    .pop() as string
}

// --- Redis --------------------------------------------------------------------------------

export type RedisLane = { container: string; url: string }

/** The gateway tests' shape (tests/conftest.py): one node, no account of its own. */
export async function startRedis(): Promise<RedisLane> {
  const container = docker([
    "run",
    "--rm",
    "-d",
    "--label",
    CONTAINER_LABEL,
    "-p",
    "127.0.0.1::6379",
    REDIS_IMAGE,
  ])
  const url = `redis://127.0.0.1:${publishedPort(container, 6379)}/0`
  await waitUntil("Redis", READY_TIMEOUT_MS, async () => {
    const client = createClient({ url })
    // node-redis also emits each connection failure as an event; connect() rejects with the
    // same failure, which waitUntil records — the listener only keeps it from being fatal.
    client.on("error", () => undefined)
    try {
      await client.connect()
      return (await client.ping()) === "PONG"
    } finally {
      if (client.isOpen) await client.close()
    }
  })
  return { container, url }
}

// --- PostgreSQL ---------------------------------------------------------------------------

export type PostgresLane = { container: string; dsn: string }

export function psql(
  container: string,
  sql: string,
  user = "postgres"
): string {
  return docker(
    [
      "exec",
      "-i",
      container,
      "psql",
      "-U",
      user,
      "-d",
      PG_DATABASE,
      "-v",
      "ON_ERROR_STOP=1",
      "-tA",
    ],
    { input: sql }
  )
}

/** wmah-data's V003 applied as the app's role, so that role owns lag_audit — as in
 * production, where the app's reads are read-only by its own transactions, not by a
 * missing privilege. */
export async function startPostgres(migration: string): Promise<PostgresLane> {
  const container = docker([
    "run",
    "--rm",
    "-d",
    "--label",
    CONTAINER_LABEL,
    "-e",
    `POSTGRES_PASSWORD=${PG_SUPERUSER_PASSWORD}`,
    "-e",
    `POSTGRES_DB=${PG_DATABASE}`,
    "-p",
    "127.0.0.1::5432",
    POSTGRES_IMAGE,
  ])
  await waitUntil(
    "PostgreSQL",
    READY_TIMEOUT_MS,
    async () => psql(container, "select 1") === "1"
  )
  psql(
    container,
    `create role ${PG_APP_ROLE} login password '${PG_APP_PASSWORD}';
     grant create on database ${PG_DATABASE} to ${PG_APP_ROLE};`
  )
  psql(container, readFileSync(migration, "utf-8"), PG_APP_ROLE)
  const port = publishedPort(container, 5432)
  return {
    container,
    dsn: `postgresql://${PG_APP_ROLE}:${PG_APP_PASSWORD}@127.0.0.1:${port}/${PG_DATABASE}`,
  }
}

// --- the backend ----------------------------------------------------------------------------

// Every variable the admin app reads (settings.py, prefix LAG_ADMIN_): cleared from the
// inherited environment so a developer's own settings cannot leak into the lane.
const BACKEND_ENV_PREFIX = "LAG_ADMIN_"

function uvRun(args: string[]): { stdout: string; stderr: string } {
  const result = spawnSync("uv", ["run", "--extra", "admin", ...args], {
    cwd: REPO_ROOT,
    encoding: "utf-8",
  })
  if (result.error) throw result.error
  if (result.status !== 0)
    throw new Error(
      `uv run ${args[0]} exited ${result.status}: ${result.stderr}`
    )
  return { stdout: result.stdout.trim(), stderr: result.stderr }
}

const ISSUED_PASSWORD_RE = /password for (\S+) \(shown once\): (\S+)/

export type Operators = {
  line: string
  passwords: Record<OperatorName, string>
}

/** LAG_ADMIN_OPERATORS for the lane's operators, issued by the backend's own credential
 * tool: the entry on stdout, the generated password on stderr. */
export function issueOperators(): Operators {
  const entries: string[] = []
  const passwords = {} as Record<OperatorName, string>
  for (const name of OPERATOR_NAMES) {
    const { stdout, stderr } = uvRun(["wmah-lag-admin-credential", name])
    const match = ISSUED_PASSWORD_RE.exec(stderr)
    if (match === null || match[1] !== name)
      throw new Error(
        `wmah-lag-admin-credential printed no password for ${name}`
      )
    entries.push(stdout)
    passwords[name] = match[2]
  }
  return { line: entries.join(";"), passwords }
}

export async function freePort(): Promise<number> {
  return await new Promise((resolvePort, reject) => {
    const server = createServer()
    server.unref()
    server.on("error", reject)
    server.listen(0, "127.0.0.1", () => {
      const address = server.address()
      server.close(() => {
        if (address && typeof address === "object") resolvePort(address.port)
        else reject(new Error("no ephemeral port"))
      })
    })
  })
}

export type Backend = { url: string; process: ChildProcess; log: string }

export async function startBackend(options: {
  workDir: string
  redisUrl: string
  dsn: string
  operators: string
  pepper: string
}): Promise<Backend> {
  const port = await freePort()
  const env: NodeJS.ProcessEnv = {}
  for (const [name, value] of Object.entries(process.env)) {
    if (!name.toUpperCase().startsWith(BACKEND_ENV_PREFIX)) env[name] = value
  }
  Object.assign(env, {
    UV_CACHE_DIR: uvCacheDir(),
    LAG_ADMIN_PORT: String(port),
    LAG_ADMIN_REDIS_URL: options.redisUrl,
    LAG_ADMIN_REDIS_KEY_PREFIX: KEY_PREFIX,
    LAG_ADMIN_OPERATORS: options.operators,
    LAG_ADMIN_SECRET_PEPPER: options.pepper,
    LAG_ADMIN_DATABASE_URL: options.dsn,
    LAG_ADMIN_UI_DIST: UI_DIST,
  })
  const log = join(options.workDir, "backend.log")
  const logFd = openSync(log, "w")
  const child = spawn("uv", ["run", "--extra", "admin", "wmah-lag-admin"], {
    cwd: REPO_ROOT,
    env,
    // Its own process group, so teardown stops uv and the python it started together.
    detached: true,
    stdio: ["ignore", logFd, logFd],
  })
  closeSync(logFd)
  const url = `http://127.0.0.1:${port}`
  try {
    await waitUntil("the backend", BACKEND_START_TIMEOUT_MS, async () => {
      if (child.exitCode !== null) {
        throw new ProbeFatal(
          `the backend exited (${child.exitCode}):\n${readFileSync(log, "utf-8")}`
        )
      }
      return (await fetch(`${url}${SESSION_PATH}`)).status === 401
    })
  } catch (error) {
    await stopBackend({ url, process: child, log })
    throw error
  }
  return { url, process: child, log }
}

export async function stopBackend(backend: Backend): Promise<void> {
  const child = backend.process
  if (child.exitCode !== null || child.pid === undefined) return
  const exited = new Promise<void>((resolveExit) =>
    child.once("exit", () => resolveExit())
  )
  process.kill(-child.pid, "SIGTERM")
  await exited
}

export function removeContainer(container: string): void {
  docker(["rm", "-f", container])
}
