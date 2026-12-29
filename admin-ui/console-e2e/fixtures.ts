// What every console spec stands on: the lane, accounts and keys made through the real admin
// API, a guard that fails any page reporting a CSP refusal, the secrets a spec has seen
// (checked against the gateway's log afterwards), and helpers to drive /console.

import { readFileSync } from "node:fs"
import { randomBytes, randomUUID } from "node:crypto"
import { setTimeout as sleep } from "node:timers/promises"

import {
  test as base,
  expect,
  type Browser,
  type BrowserContext,
  type Page,
  type Request,
  type Response,
} from "@playwright/test"

import { POLL_INTERVAL_MS, SETTLE_MS } from "../e2e-shared/lane.ts"
import {
  ADMIN_CONSOLE_USERS_PATH,
  ADMIN_MODELS_PATH,
  ADMIN_SECRETS_PATH,
  CONSOLE_KEYS_PATH,
  CONSOLE_PATH,
  CONSOLE_PROVIDER,
  consoleLaneState,
  GENERATED_SECRET_BYTES,
  JSON_MEDIA_TYPE,
  PASSWORD_SWITCHES,
  revokeButtonName,
  type ConsoleLaneState,
} from "./lane.ts"

export { expect }

// --- what a spec has seen ---------------------------------------------------------------------

/** Every secret-shaped value a spec handled: temporary and changed passwords, issued keys,
 * session cookies. None of them may appear in the gateway's log. */
export class Seen {
  readonly values = new Set<string>()

  add(...values: string[]): void {
    for (const value of values) if (value) this.values.add(value)
  }

  async cookiesOf(context: BrowserContext): Promise<void> {
    for (const cookie of await context.cookies()) this.add(cookie.value)
  }
}

// --- CSP refusals -------------------------------------------------------------------------------

// What Chromium writes, to the console or its own log, when the page's CSP refuses something.
const CSP_REPORT = /Content Security Policy|Refused to/

/** Collects every CSP refusal from every page it watches: console messages and the
 * browser's own log entries (CDP Log domain), which carry violations the page never sees. */
export class CspWatch {
  readonly reports: string[] = []

  async watch(page: Page): Promise<void> {
    page.on("console", (message) =>
      this.record(`console ${message.type()}: ${message.text()}`)
    )
    const cdp = await page.context().newCDPSession(page)
    cdp.on("Log.entryAdded", ({ entry }) =>
      this.record(`log ${entry.source} ${entry.level}: ${entry.text}`)
    )
    await cdp.send("Log.enable")
  }

  private record(line: string): void {
    if (CSP_REPORT.test(line)) this.reports.push(line)
  }
}

// --- the fixtures -------------------------------------------------------------------------------

export type Account = { username: string; team: string; password: string }

type ConsoleFixtures = {
  lane: ConsoleLaneState
  seen: Seen
  csp: CspWatch
  account: Account
}

export const test = base.extend<ConsoleFixtures>({
  lane: async ({}, use) => {
    await use(consoleLaneState())
  },
  seen: async ({ lane }, use) => {
    const seen = new Seen()
    await use(seen)
    // The gateway writes each line as it goes (PYTHONUNBUFFERED), so this spec's requests
    // are in the file by now. Counts only: the values themselves stay out of the report.
    const log = readFileSync(lane.log, "utf-8")
    const leaked = [...seen.values].filter((value) => log.includes(value))
    expect(
      leaked.length,
      `${leaked.length} of ${seen.values.size} secret values this spec saw are in ${lane.log}`
    ).toBe(0)
  },
  csp: async ({}, use) => {
    const csp = new CspWatch()
    await use(csp)
    expect(csp.reports, "a page reported a CSP refusal").toEqual([])
  },
  page: async ({ page, csp }, use) => {
    await csp.watch(page)
    await use(page)
  },
  account: async ({ lane, seen }, use) => {
    await use(await createAccount(lane, seen))
  },
})

// --- the admin API, as the lane's own client -------------------------------------------------------

async function admin<T>(
  lane: ConsoleLaneState,
  path: string,
  body: unknown
): Promise<T> {
  const response = await fetch(`${lane.direct}${path}`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${lane.adminToken}`,
      "Content-Type": JSON_MEDIA_TYPE,
    },
    body: JSON.stringify(body),
  })
  if (!response.ok) throw new Error(`POST ${path} answered ${response.status}`)
  return (await response.json()) as T
}

// A console username matches schemas.py CONSOLE_USERNAME_PATTERN, ^[a-z0-9][a-z0-9._-]{1,31}$:
// at most 32 characters. A UUID is lowercase hex and hyphens, all allowed, so each account
// takes as much of one as fits after the prefix: 32 - "dev-".length = 28 characters. A team
// may be up to 200 characters (schemas.py, the account request's team field), so it takes a
// whole UUID.
const CONSOLE_USERNAME_MAX_LENGTH = 32
const USERNAME_PREFIX = "dev-"
const USERNAME_RANDOM_CHARS =
  CONSOLE_USERNAME_MAX_LENGTH - USERNAME_PREFIX.length
const TEAM_PREFIX = "team-"

/** A console account of its own for each spec; the admin API generates its password. */
export async function createAccount(
  lane: ConsoleLaneState,
  seen: Seen
): Promise<Account> {
  const username = `${USERNAME_PREFIX}${randomUUID().slice(0, USERNAME_RANDOM_CHARS)}`
  const team = `${TEAM_PREFIX}${randomUUID()}`
  const created = await admin<{ temporary_password: string }>(
    lane,
    ADMIN_CONSOLE_USERS_PATH,
    { username, team }
  )
  seen.add(created.temporary_password)
  return { username, team, password: created.temporary_password }
}

export type IssuedKey = { kid: string; secret: string }

/** A key issued by an admin for a console account, with a lifetime the console cannot pick. */
export async function adminIssueKey(
  lane: ConsoleLaneState,
  seen: Seen,
  account: Account,
  options: { project: string; ttlDays: number }
): Promise<IssuedKey> {
  const issued = await admin<IssuedKey>(lane, ADMIN_SECRETS_PATH, {
    owner: account.username,
    team: account.team,
    project: options.project,
    label: null,
    ttl_days: options.ttlDays,
  })
  seen.add(issued.secret)
  return issued
}

/** A model with a made-up price that has applied since long before any use a spec records. */
export async function addPricedModel(
  lane: ConsoleLaneState,
  name: string
): Promise<void> {
  await admin(lane, ADMIN_MODELS_PATH, {
    name,
    provider: CONSOLE_PROVIDER,
    provider_model: name,
    price: {
      effective_from: "2020-01-01",
      currency: "USD",
      input_per_1m: "1.00",
      cached_input_per_1m: "0.10",
      cache_write_per_1m: "1.25",
      output_per_1m: "4.00",
    },
  })
}

/** A password the console accepts: long, random, on no common list. */
export function newPassword(seen: Seen): string {
  const password = randomBytes(GENERATED_SECRET_BYTES).toString("base64url")
  seen.add(password)
  return password
}

// --- driving /console ---------------------------------------------------------------------------

export function isCall(
  message: Request | Response,
  path: string,
  method: string
): boolean {
  const request = "request" in message ? message.request() : message
  return new URL(request.url()).pathname === path && request.method() === method
}

/** A page in a context of its own, watched like the spec's own page. */
export async function watchedPage(
  browser: Browser,
  csp: CspWatch
): Promise<Page> {
  const context = await browser.newContext()
  const page = await context.newPage()
  await csp.watch(page)
  return page
}

// Each page's password inputs, by id, as openConsole found them when the page loaded: before
// anything could reveal one, since a revealed field is type=text. Read from the page rather
// than listed here, so a field added to it is in every check that covers them all.
const passwordFieldsOf = new WeakMap<Page, readonly string[]>()

/** The password inputs this page had when openConsole loaded it, by id. */
export function passwordFields(page: Page): readonly string[] {
  const fields = passwordFieldsOf.get(page)
  if (fields === undefined)
    throw new Error(
      "this page's password inputs were never read: open it with openConsole"
    )
  return fields
}

export async function openConsole(
  page: Page,
  lane: ConsoleLaneState
): Promise<Response> {
  const response = await page.goto(`${lane.origin}${CONSOLE_PATH}`)
  if (response === null) throw new Error("no response for the console page")
  await expect(page.locator("#login-panel")).toBeVisible()
  const fields = await page
    .locator("input[type=password]")
    .evaluateAll((inputs) => inputs.map((input) => input.id))
  expect(fields.length, "the console has no password input").toBeGreaterThan(0)
  expect(fields, "a password input has no id").not.toContain("")
  passwordFieldsOf.set(page, fields)
  return response
}

/** Signs in on the open console and waits for the key list to render what the server sent. */
export async function signIn(
  page: Page,
  account: Account,
  seen: Seen
): Promise<void> {
  await page.fill("#username", account.username)
  await page.fill("#password", account.password)
  const listed = page.waitForResponse((r) =>
    isCall(r, CONSOLE_KEYS_PATH, "GET")
  )
  await page.click("#login-button")
  const { keys } = (await (await listed).json()) as { keys: unknown[] }
  await expect(page.locator("#key-rows tr")).toHaveCount(keys.length)
  await seen.cookiesOf(page.context())
}

/** Issues a key from the form and waits for the list refresh that follows. */
export async function issueKey(
  page: Page,
  seen: Seen,
  project: string
): Promise<IssuedKey> {
  await page.fill("#project", project)
  const posted = page.waitForResponse((r) =>
    isCall(r, CONSOLE_KEYS_PATH, "POST")
  )
  const listed = page.waitForResponse((r) =>
    isCall(r, CONSOLE_KEYS_PATH, "GET")
  )
  await page.click("#issue-button")
  const issued = (await (await posted).json()) as IssuedKey
  seen.add(issued.secret)
  const { keys } = (await (await listed).json()) as { keys: unknown[] }
  await expect(page.locator("#key-rows tr")).toHaveCount(keys.length)
  return issued
}

export type Hold = {
  /** Resolves once the request is being held. */
  held: Promise<void>
  /** Lets the held request go on to the real gateway, unchanged. */
  release: () => void
}

/** Holds the next `method` request to `path` in the browser until released. The gateway
 * still answers it: route.continue() sends it on as the page made it. */
export async function holdNext(
  page: Page,
  path: string,
  method: string
): Promise<Hold> {
  let release!: () => void
  const gate = new Promise<void>((resolve) => (release = resolve))
  let signal!: () => void
  const held = new Promise<void>((resolve) => (signal = resolve))
  let armed = true
  await page.route(
    (url) => url.pathname === path,
    async (route) => {
      if (armed && route.request().method() === method) {
        armed = false
        signal()
        await gate
      }
      await route.continue()
    }
  )
  return { held, release }
}

/** Asserts `probe` keeps returning `expected` for SETTLE_MS: for what must NOT happen. */
export async function staysEqual<T>(
  probe: () => Promise<T>,
  expected: T,
  what: string
): Promise<void> {
  const deadline = Date.now() + SETTLE_MS
  do {
    const actual: unknown = await probe()
    expect(actual, what).toEqual(expected)
    await sleep(POLL_INTERVAL_MS)
  } while (Date.now() < deadline)
}

/** Each password field's type and each switch's state, by id. */
export async function maskState(page: Page): Promise<{
  types: Record<string, string>
  switches: Record<string, boolean>
}> {
  return page.evaluate(
    ({ fields, switches }) => ({
      types: Object.fromEntries(
        fields.map((id) => [
          id,
          (document.getElementById(id) as HTMLInputElement).type,
        ])
      ),
      switches: Object.fromEntries(
        switches.map((id) => [
          id,
          (document.getElementById(id) as HTMLInputElement).checked,
        ])
      ),
    }),
    { fields: [...passwordFields(page)], switches: [...PASSWORD_SWITCHES] }
  )
}

/** Every password input of this page masked, and both switches off. */
export const masked = (page: Page) => ({
  types: Object.fromEntries(passwordFields(page).map((id) => [id, "password"])),
  switches: Object.fromEntries(PASSWORD_SWITCHES.map((id) => [id, false])),
})

/** Every password input of this page shown as text, and both switches on. */
export const revealed = (page: Page) => ({
  types: Object.fromEntries(passwordFields(page).map((id) => [id, "text"])),
  switches: Object.fromEntries(PASSWORD_SWITCHES.map((id) => [id, true])),
})

/** Counts the page's `method` requests to `path` from now on. */
export function countRequests(
  page: Page,
  path: string,
  method: string
): { count: number } {
  const counter = { count: 0 }
  page.on("request", (request) => {
    if (isCall(request, path, method)) counter.count += 1
  })
  return counter
}

/** The text length of the element with this id after every change to it, reported to the
 * test as it happens — so a write that a reload would wipe a moment later is still seen. */
export async function recordWrites(page: Page, id: string): Promise<number[]> {
  const lengths: number[] = []
  const binding = `lagRecord${id.replace(/\W/g, "")}`
  await page.exposeBinding(binding, (_source, length: number) => {
    lengths.push(length)
  })
  await page.evaluate(
    ({ id, binding }) => {
      const target = document.getElementById(id) as HTMLElement
      const report = (window as unknown as Record<string, (n: number) => void>)[
        binding
      ]
      new MutationObserver(() =>
        report((target.textContent ?? "").length)
      ).observe(target, { childList: true, characterData: true, subtree: true })
    },
    { id, binding }
  )
  return lengths
}

/** Opens the change-password panel of the signed-in view. */
export async function openPasswordPanel(page: Page): Promise<void> {
  await page.locator("#app details.panel > summary").click()
  await expect(page.locator("#current-password")).toBeVisible()
}

/** Opens the revoke dialog from the row of this kid. */
export async function revokeDialogFor(page: Page, kid: string): Promise<void> {
  await page
    .getByRole("button", { name: revokeButtonName(kid), exact: true })
    .click()
  await expect(page.locator("#revoke-dialog")).toHaveJSProperty("open", true)
}
