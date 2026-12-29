// What every spec stands on: the lane, the usage stream read straight from Redis, the
// browser's traffic, and helpers to sign in and to seed through the real API.

import { test as base, expect, type Page } from "@playwright/test"
import { createClient } from "redis"

import {
  ADMIN_ACTOR_KIND,
  API_PREFIX,
  AUTH_PREFIX,
  CSRF_HEADER_NAME,
  JSON_MEDIA_TYPE,
  LOGIN_PATH,
} from "../src/lib/constants.ts"
import {
  laneState,
  MODELS_KEY,
  PROVIDERS_KEY,
  SCOPE_ACTIVE_KEY_PATTERN,
  SECRET_KEY_PREFIX,
  SESSION_COOKIE_NAME,
  SESSION_KEY_PATTERN,
  SETTLE_MS,
  STREAM_KEY,
  type LaneState,
  type OperatorName,
} from "./lane.ts"

export { expect }

// --- the usage stream -------------------------------------------------------------------

export type StreamEntry = { id: string; fields: Record<string, string> }

function redisClient(url: string) {
  return createClient({ url })
}

type RedisClient = ReturnType<typeof redisClient>

/** The gateway's usage stream, where every admin operation is recorded — the judge of
 * every spec. Also the lane's hand on the admin sessions, the vault and the model table, which
 * live in the same Redis. */
export class Ledger {
  private readonly client: RedisClient
  // What the gateway published, while a spec pretends otherwise.
  private published: Record<string, string> | null = null

  constructor(client: RedisClient) {
    this.client = client
  }

  /** A position to read "everything after this" from. */
  async mark(): Promise<string> {
    const last = await this.client.xRevRange(STREAM_KEY, "+", "-", { COUNT: 1 })
    return last === null || last.length === 0 ? "0-0" : last[0].id
  }

  async since(mark: string): Promise<StreamEntry[]> {
    const entries = await this.client.xRange(STREAM_KEY, `(${mark}`, "+")
    return (entries ?? []).map((entry) => ({
      id: entry.id,
      fields: { ...entry.message } as Record<string, string>,
    }))
  }

  /** What the server does when a session's TTL runs out: the record is gone. */
  async expireAdminSessions(): Promise<number> {
    let removed = 0
    for await (const keys of this.client.scanIterator({
      MATCH: SESSION_KEY_PATTERN,
    })) {
      if (keys.length > 0) removed += await this.client.del(keys)
    }
    return removed
  }

  /** Make the real vault fail to revoke this key: its scope's active-kid string becomes a
   * list holding the same kid, so the revoke's GET of it fails with WRONGTYPE inside the
   * backend. Returns the undo, which puts the string back. */
  async jamRevokeOf(kid: string): Promise<() => Promise<void>> {
    for await (const keys of this.client.scanIterator({
      MATCH: SCOPE_ACTIVE_KEY_PATTERN,
    })) {
      for (const key of keys) {
        if ((await this.client.get(key)) !== kid) continue
        await this.client.multi().del(key).rPush(key, kid).exec()
        return async () => {
          await this.client.multi().del(key).set(key, kid).exec()
        }
      }
    }
    throw new Error(`no scope holds ${kid} as its active key`)
  }

  /** As if this key's time had come: its record ends a second ago. */
  async expireKey(kid: string): Promise<void> {
    const changed = await this.client.hSet(
      `${SECRET_KEY_PREFIX}${kid}`,
      "expires_at",
      new Date(Date.now() - 1000).toISOString()
    )
    // The field was there, so nothing is added: a wrong key would be made here instead.
    expect(changed, `${kid} has a record`).toBe(0)
  }

  /** As after Redis was lost: no model is left, readable or not. */
  async emptyModelTable(): Promise<void> {
    await this.client.del(MODELS_KEY)
  }

  /** An entry damaged by hand. */
  async damageModel(name: string): Promise<void> {
    await this.client.hSet(MODELS_KEY, name, "{}")
  }

  /** The list a gateway connected to `names` would have left at its start; none is a Redis no
   * gateway has started on. The admin app reads only this list, and the lane's gateway never
   * does. The fixture restores it, whatever becomes of the test. */
  async pretendProviders(names: string[]): Promise<void> {
    this.published ??= { ...(await this.client.hGetAll(PROVIDERS_KEY)) }
    const kind = Object.values(this.published)[0]
    await this.writeProviders(
      Object.fromEntries(names.map((name) => [name, kind]))
    )
  }

  async restoreProviders(): Promise<void> {
    if (this.published === null) return
    await this.writeProviders(this.published)
    this.published = null
  }

  private async writeProviders(providers: Record<string, string>) {
    const change = this.client.multi().del(PROVIDERS_KEY)
    if (Object.keys(providers).length > 0) change.hSet(PROVIDERS_KEY, providers)
    await change.exec()
  }
}

/** An event this UI caused: actor {kind: admin_ui, id: <operator>} and the app's own route. */
export function expectAdminEvent(
  entry: StreamEntry,
  expected: { operator: OperatorName; route: string; action: string }
) {
  expect(
    JSON.parse(entry.fields.actor ?? "null"),
    `entry ${entry.id} actor`
  ).toEqual({
    kind: ADMIN_ACTOR_KIND,
    id: expected.operator,
  })
  expect(entry.fields.route, `entry ${entry.id} route`).toBe(expected.route)
  expect(entry.fields.action, `entry ${entry.id} action`).toBe(expected.action)
}

// --- the browser's traffic --------------------------------------------------------------------

export type SentRequest = {
  method: string
  url: string
  headers: Record<string, string>
  at: number
}

export class Traffic {
  readonly requests: SentRequest[] = []

  apiRequests(since = 0): SentRequest[] {
    return this.requests.filter((request) => {
      const path = new URL(request.url).pathname
      return (
        request.at >= since &&
        [API_PREFIX, AUTH_PREFIX].some(
          (prefix) => path === prefix || path.startsWith(`${prefix}/`)
        )
      )
    })
  }
}

// --- seeding through the real API --------------------------------------------------------------

/** A signed-in API caller outside the browser. Node's fetch keeps no cookies, and
 * Playwright's request context drops a Secure cookie over the lane's plain-http loopback,
 * so the session cookie is carried by hand. */
export type ApiSession = { url: string; cookie: string; csrf: string }

export async function apiSignIn(
  lane: LaneState,
  operator: OperatorName
): Promise<ApiSession> {
  const response = await fetch(`${lane.url}${LOGIN_PATH}`, {
    method: "POST",
    headers: { "content-type": JSON_MEDIA_TYPE },
    body: JSON.stringify({
      username: operator,
      password: lane.passwords[operator],
    }),
  })
  expect(response.status, await response.clone().text()).toBe(200)
  const cookie = response.headers
    .getSetCookie()
    .map((header) => header.split(";", 1)[0])
    .find((pair) => pair.startsWith(`${SESSION_COOKIE_NAME}=`))
  if (cookie === undefined) throw new Error("sign-in set no session cookie")
  const body = (await response.json()) as { csrf_token: string }
  return { url: lane.url, cookie, csrf: body.csrf_token }
}

export async function apiPost<T>(
  session: ApiSession,
  path: string,
  body?: unknown
): Promise<T> {
  const response = await fetch(`${session.url}${path}`, {
    method: "POST",
    headers: {
      cookie: session.cookie,
      [CSRF_HEADER_NAME]: session.csrf,
      ...(body === undefined ? {} : { "content-type": JSON_MEDIA_TYPE }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const text = await response.text()
  expect(response.ok, `${path}: ${response.status} ${text}`).toBe(true)
  return JSON.parse(text) as T
}

/** A name no other spec (or earlier run against the same lane) uses. */
export function uniqueName(label: string): string {
  return `e2e-${label}-${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`
}

/** A console username: the backend's pattern, lower case and at most 32 characters. */
export function consoleName(label: string): string {
  return uniqueName(label).toLowerCase().slice(0, 32)
}

// --- the UI ---------------------------------------------------------------------------------

export async function signIn(
  page: Page,
  lane: LaneState,
  operator: OperatorName,
  hash = ""
) {
  await page.goto(`${lane.url}/${hash}`)
  await page.getByLabel("운영자").fill(operator)
  await page.getByLabel("비밀번호").fill(lane.passwords[operator])
  await page.getByRole("button", { name: "로그인" }).click()
  await expect(page.getByTestId("signed-in-user")).toHaveText(operator)
}

/** A console account row's menu button: the row's actions sit behind it (#94). */
export function accountMenuButton(page: Page, username: string) {
  return page.getByRole("button", {
    name: `${username} 계정 동작`,
    exact: true,
  })
}

/** Opens an account row's menu with the pointer and picks one of its actions. */
export async function accountAction(
  page: Page,
  username: string,
  action: string
) {
  await accountMenuButton(page, username).click()
  await page.getByRole("menuitem", { name: action, exact: true }).click()
}

/** Everywhere a browser could keep a value after the screen that showed it is gone. */
export async function traces(page: Page): Promise<string> {
  const stores = await page.evaluate(async () => ({
    local: { ...localStorage },
    session: { ...sessionStorage },
    indexedDb: (await indexedDB.databases()).map((database) => database.name),
    caches: await caches.keys(),
    history: history.state,
  }))
  return [await page.content(), page.url(), JSON.stringify(stores)].join("\n")
}

/** Holds every request of this method and path from now on, until it is released. */
export async function hold(page: Page, method: string, path: string) {
  let release = () => {}
  const released = new Promise<void>((resolve) => {
    release = resolve
  })
  let held = 0
  await page.route(
    (url) => url.pathname === path,
    async (route) => {
      if (route.request().method() !== method) return route.fallback()
      held += 1
      await released
      await route.continue()
    }
  )
  return { count: () => held, release }
}

/** Lets a request that should NOT have happened have the time to happen. */
export async function settle(page: Page) {
  await page.waitForTimeout(SETTLE_MS)
}

// --- the fixture -----------------------------------------------------------------------------

type Fixtures = {
  lane: LaneState
  ledger: Ledger
  traffic: Traffic
}

export const test = base.extend<Fixtures>({
  lane: async ({}, use) => {
    await use(laneState())
  },
  ledger: async ({ lane }, use) => {
    const client = redisClient(lane.redisUrl)
    await client.connect()
    const ledger = new Ledger(client)
    await use(ledger)
    await ledger.restoreProviders()
    await client.close()
  },
  // Every test records what the browser sent, and ends on the rule that holds everywhere:
  // every state change carries the CSRF token (sign-in excepted — it is how a token is
  // obtained).
  traffic: [
    async ({ page }, use) => {
      const traffic = new Traffic()
      page.on("request", (request) => {
        traffic.requests.push({
          method: request.method(),
          url: request.url(),
          headers: request.headers(),
          at: Date.now(),
        })
      })
      await use(traffic)
      const unprotected = traffic
        .apiRequests()
        .filter(
          (request) =>
            request.method !== "GET" &&
            new URL(request.url).pathname !== LOGIN_PATH
        )
        .filter((request) => !request.headers[CSRF_HEADER_NAME])
        .map((request) => `${request.method} ${new URL(request.url).pathname}`)
      expect(
        unprotected,
        "state-changing requests without the CSRF header"
      ).toEqual([])
    },
    { auto: true },
  ],
})
