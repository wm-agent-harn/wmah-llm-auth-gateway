// Docker, Redis and process plumbing every browser lane in admin-ui uses (see ./lane.ts for
// why this lives outside both lanes). A lane names its own containers: each passes the label
// its containers carry, and removes them by that label.

import { execFileSync, type ChildProcess } from "node:child_process"
import { createServer } from "node:net"
import { setTimeout as sleep } from "node:timers/promises"
import { createClient } from "redis"

import { POLL_INTERVAL_MS, READY_TIMEOUT_MS, REDIS_IMAGE } from "./lane.ts"

const REDIS_PORT = 6379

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

export function publishedPort(container: string, port: number): string {
  return docker(["port", container, `${port}/tcp`])
    .split("\n")[0]
    .split(":")
    .pop() as string
}

// --- containers -----------------------------------------------------------------------------

export function removeContainer(container: string): void {
  docker(["rm", "-f", container])
}

/** Removes every container carrying `label` (key=value), whether or not its id ever reached
 * the lane — a `docker run` that created a container and then failed still labelled it. */
export function removeLabelled(label: string): void {
  const containers = docker(["ps", "-aq", "--filter", `label=${label}`])
    .split("\n")
    .filter(Boolean)
  if (containers.length > 0) docker(["rm", "-f", ...containers])
}

// --- Redis --------------------------------------------------------------------------------

export type RedisLane = { container: string; url: string }

/** The gateway tests' shape (tests/conftest.py): one node, no account of its own. */
export async function startRedis(label: string): Promise<RedisLane> {
  const container = docker([
    "run",
    "--rm",
    "-d",
    "--label",
    label,
    "-p",
    `127.0.0.1::${REDIS_PORT}`,
    REDIS_IMAGE,
  ])
  const url = `redis://127.0.0.1:${publishedPort(container, REDIS_PORT)}/0`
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

// --- processes ------------------------------------------------------------------------------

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

/** A backend a lane started: its own process group, led by `process`. */
export type Backend = { url: string; process: ChildProcess; log: string }

/** How a child process ended, or null while it still runs. Node leaves exitCode null for a
 * child a signal killed — an OOM kill, a SIGKILL — and puts the signal in signalCode, so a
 * check of exitCode alone takes a dead child for a live one. */
export function ended(child: ChildProcess): string | null {
  if (child.exitCode !== null) return `exited with code ${child.exitCode}`
  if (child.signalCode !== null) return `was killed by ${child.signalCode}`
  return null
}

function signalGroup(pid: number, signal: NodeJS.Signals): void {
  try {
    process.kill(-pid, signal)
  } catch (error) {
    // Nothing left in the group to signal.
    if ((error as NodeJS.ErrnoException).code !== "ESRCH") throw error
  }
}

export async function stopBackend(backend: Backend): Promise<void> {
  const child = backend.process
  if (child.pid === undefined) return
  if (ended(child) !== null) {
    // The leader is gone, but what it started can outlive it in its group: `uv run` killed on
    // its own leaves the python it started serving. There is no exit left to wait for.
    signalGroup(child.pid, "SIGTERM")
    return
  }
  const exited = new Promise<void>((resolveExit) =>
    child.once("exit", () => resolveExit())
  )
  signalGroup(child.pid, "SIGTERM")
  await exited
}
