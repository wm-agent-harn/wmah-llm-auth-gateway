// Docker PostgreSQL and the backend process behind the admin lane, over the plumbing both lanes
// share (../e2e-shared/infra.ts).

import { spawn, spawnSync } from "node:child_process"
import { closeSync, openSync, readFileSync } from "node:fs"
import { join } from "node:path"

import {
  docker,
  ended,
  freePort,
  ProbeFatal,
  publishedPort,
  startRedis as startLabelledRedis,
  stopBackend,
  waitUntil,
  type Backend,
  type RedisLane,
} from "../e2e-shared/infra.ts"
import { SESSION_PATH } from "../src/lib/constants.ts"
import {
  BACKEND_START_TIMEOUT_MS,
  KEY_PREFIX,
  OPERATOR_NAMES,
  PG_APP_PASSWORD,
  PG_APP_ROLE,
  PG_DATABASE,
  PG_SUPERUSER_PASSWORD,
  POSTGRES_IMAGE,
  READY_TIMEOUT_MS,
  REPO_ROOT,
  UI_DIST,
  uvCacheDir,
  type OperatorName,
} from "./lane.ts"

// What both lanes share, under the names this lane's files use.
export {
  docker,
  freePort,
  ProbeFatal,
  removeContainer,
  stopBackend,
  waitUntil,
  type Backend,
  type RedisLane,
} from "../e2e-shared/infra.ts"

// Every container this lane starts carries it; the console lane's carry their own
// (admin-ui/README.md lists both).
const CONTAINER_LABEL = "lag-admin-ui-e2e=1"

/** The lane's Redis, under this lane's label. */
export async function startRedis(): Promise<RedisLane> {
  return startLabelledRedis(CONTAINER_LABEL)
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
  // By signal as well as by exit code, on both sides of the probe: see console-e2e/gateway.ts.
  const alive = () => {
    const end = ended(child)
    if (end !== null)
      throw new ProbeFatal(`the backend ${end}:\n${readFileSync(log, "utf-8")}`)
  }
  try {
    await waitUntil("the backend", BACKEND_START_TIMEOUT_MS, async () => {
      alive()
      const ready = (await fetch(`${url}${SESSION_PATH}`)).status === 401
      alive()
      return ready
    })
  } catch (error) {
    await stopBackend({ url, process: child, log })
    throw error
  }
  return { url, process: child, log }
}
