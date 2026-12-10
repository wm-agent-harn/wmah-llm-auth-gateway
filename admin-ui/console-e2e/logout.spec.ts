// Logging out (#83): the screen is cleared the moment the button is pressed, and the page
// reloads only once the server has signed the session out. A logout the server refuses keeps
// the signed-in view, says the session may still be live, and can be tried again.
//
// The refusal is real, not intercepted: the lane's own Redis is demoted to a replica of a
// master nobody runs, so it refuses every write the way a failed-over master does, and the
// real gateway answers the logout -- whose one write is deleting the session -- with its
// failover 503. Redis is promoted back before the retry.

import { createClient } from "redis"

import { freePort } from "../e2e-shared/infra.ts"
import {
  countRequests,
  expect,
  holdNext,
  isCall,
  issueKey,
  openConsole,
  signIn,
  test,
} from "./fixtures.ts"
import {
  CONSOLE_KEYS_PATH,
  CONSOLE_LOGOUT_PATH,
  CONSOLE_PATH,
  CONSOLE_SESSION_PATH,
  LOGOUT_FAILED,
  LOGOUT_PENDING,
  LOOPBACK_HOST,
} from "./lane.ts"
import type { Page } from "@playwright/test"

const SHOWN_PROJECT = "logout-shown"
const REFUSED_PROJECT = "logout-refused"
const OK = 200
const NO_CONTENT = 204
const UNAUTHORIZED = 401
const SERVICE_UNAVAILABLE = 503

// What the page shows of a secret and of the logout, lengths and booleans only, so a failure
// report never carries the secret itself.
async function screen(page: Page, secret: string) {
  return page.evaluate((secret) => {
    const byId = (id: string) => document.getElementById(id) as HTMLElement
    return {
      secretLength: (byId("secret-value").textContent ?? "").length,
      secretInPage: (document.body.textContent ?? "").includes(secret),
      panelHidden: byId("secret-box").classList.contains("hidden"),
      pageStatus: byId("page-status").textContent,
      focused: document.activeElement?.id ?? null,
      logoutDisabled: (byId("logout-button") as HTMLButtonElement).disabled,
    }
  }, secret)
}

/** Runs `body` with the lane's Redis refusing every write, and promotes it back after. */
async function withRedisRefusingWrites(
  redisUrl: string,
  body: () => Promise<void>
): Promise<void> {
  const client = createClient({ url: redisUrl })
  await client.connect()
  // A port free a moment ago: nothing answers there, so the replica never syncs and keeps
  // its data, refusing writes until it is promoted again.
  const nobody = await freePort()
  try {
    await client.sendCommand(["REPLICAOF", LOOPBACK_HOST, String(nobody)])
    await body()
  } finally {
    await client.sendCommand(["REPLICAOF", "NO", "ONE"])
    await client.close()
  }
}

test("logging out with a secret on screen takes it away at once, then reloads to sign-in", async ({
  page,
  lane,
  account,
  seen,
}) => {
  await openConsole(page, lane)
  await signIn(page, account, seen)
  const issued = await issueKey(page, seen, SHOWN_PROJECT)
  await expect(page.locator("#secret-box")).toBeVisible()
  const logout = await holdNext(page, CONSOLE_LOGOUT_PATH, "POST")

  await page.click("#logout-button")
  await logout.held

  // Before the server has answered: the secret is gone and the page says what is happening.
  expect(await screen(page, issued.secret)).toEqual({
    secretLength: 0,
    secretInPage: false,
    panelHidden: true,
    pageStatus: LOGOUT_PENDING,
    focused: "page-status",
    logoutDisabled: true,
  })

  const answered = page.waitForResponse((r) =>
    isCall(r, CONSOLE_LOGOUT_PATH, "POST")
  )
  const reloaded = page.waitForResponse((r) => isCall(r, CONSOLE_PATH, "GET"))
  logout.release()
  expect((await answered).status()).toBe(NO_CONTENT)
  await reloaded
  await expect(page.locator("#login-panel")).toBeVisible()
  await expect(page.locator("#app")).toBeHidden()
  expect((await screen(page, issued.secret)).secretInPage).toBe(false)
})

test("a logout the server refuses keeps the view signed in, says so, and a retry signs out", async ({
  page,
  lane,
  account,
  seen,
}) => {
  await openConsole(page, lane)
  await signIn(page, account, seen)
  const issued = await issueKey(page, seen, REFUSED_PROJECT)
  await page.click("#secret-close")
  const rows = await page.locator("#key-rows tr").count()

  await withRedisRefusingWrites(lane.redisUrl, async () => {
    const lists = countRequests(page, CONSOLE_KEYS_PATH, "GET")
    const answered = page.waitForResponse((r) =>
      isCall(r, CONSOLE_LOGOUT_PATH, "POST")
    )
    const listed = page.waitForResponse((r) =>
      isCall(r, CONSOLE_KEYS_PATH, "GET")
    )
    await page.click("#logout-button")
    expect((await answered).status()).toBe(SERVICE_UNAVAILABLE)

    // Still signed in: no reload, the button back, the sentence asking to try again, and the
    // list read again under the new sign-in generation -- by a session that is still live.
    await expect(page.locator("#page-status")).toHaveText(LOGOUT_FAILED)
    await expect(page.locator("#logout-button")).toBeEnabled()
    await expect(page.locator("#page-status")).toBeFocused()
    expect((await listed).status()).toBe(OK)
    expect(lists.count).toBe(1)
    await expect(page.locator("#app")).toBeVisible()
    await expect(page.locator("#session-bar")).toBeVisible()
    await expect(page.locator("#login-panel")).toBeHidden()
    await expect(page.locator("#key-rows tr")).toHaveCount(rows)
    await expect(
      page.locator("#key-rows tr", { hasText: issued.kid })
    ).toHaveCount(1)
  })

  // Redis is the master again: the same button signs out, and the reloaded page finds the
  // session gone on the server.
  const answered = page.waitForResponse((r) =>
    isCall(r, CONSOLE_LOGOUT_PATH, "POST")
  )
  const checked = page.waitForResponse((r) =>
    isCall(r, CONSOLE_SESSION_PATH, "GET")
  )
  await page.click("#logout-button")
  expect((await answered).status()).toBe(NO_CONTENT)
  expect((await checked).status()).toBe(UNAUTHORIZED)
  await expect(page.locator("#login-panel")).toBeVisible()
  await expect(page.locator("#app")).toBeHidden()
})
