// Answers that land after logout (#81). Logout moves the sign-in generation at once, so an
// answer still in flight is stale and writes nothing — not a secret, not a conflict, not a
// revoke sentence — in the moment before the reload.
//
// Each test holds a real request in the browser, clicks logout, and holds the logout POST as
// well, so the page that receives the late answer is certainly still the one on screen: the
// late answer is released first, given SETTLE_MS to do anything at all, and only then is the
// logout let through to reload the page.

import {
  countRequests,
  expect,
  holdNext,
  isCall,
  issueKey,
  openConsole,
  recordWrites,
  revokeDialogFor,
  signIn,
  staysEqual,
  test,
  type Hold,
} from "./fixtures.ts"
import {
  CONSOLE_KEYS_PATH,
  CONSOLE_LOGOUT_PATH,
  CONSOLE_PATH,
  LOGOUT_PENDING,
} from "./lane.ts"
import type { Page } from "@playwright/test"

const LATE_PROJECT = "late"
const TAKEN_PROJECT = "taken"
const REVOKED_PROJECT = "revoked-late"

// What the page shows while a stale answer is being ignored. Lengths and booleans only, so a
// failure report never carries the secret itself.
async function screen(page: Page, secret: string) {
  return page.evaluate((secret) => {
    const byId = (id: string) => document.getElementById(id) as HTMLElement
    return {
      secretLength: (byId("secret-value").textContent ?? "").length,
      secretInPage: (document.body.textContent ?? "").includes(secret),
      panelHidden: byId("secret-box").classList.contains("hidden"),
      issueError: byId("issue-error").textContent,
      pageStatus: byId("page-status").textContent,
      focused: document.activeElement?.id ?? null,
      logoutDisabled: (byId("logout-button") as HTMLButtonElement).disabled,
    }
  }, secret)
}

// What clicking logout leaves while its request is out (#83): the button disabled, and focus
// on #page-status, which says the logout is pending. A stale arm that wrote there, moved focus
// or gave the button back would show here.
const UNTOUCHED = {
  secretLength: 0,
  secretInPage: false,
  panelHidden: true,
  issueError: "",
  pageStatus: LOGOUT_PENDING,
  focused: "page-status",
  logoutDisabled: true,
}

/** Clicks logout and holds its POST, so the page stays up until `release`. */
async function logoutHeld(page: Page): Promise<Hold> {
  const logout = await holdNext(page, CONSOLE_LOGOUT_PATH, "POST")
  await page.click("#logout-button")
  await logout.held
  return logout
}

/** Lets the logout through and waits for the reload to land at the sign-in form. */
async function reloadAfter(page: Page, logout: Hold): Promise<void> {
  const reloaded = page.waitForResponse((r) => isCall(r, CONSOLE_PATH, "GET"))
  logout.release()
  await reloaded
  await expect(page.locator("#login-panel")).toBeVisible()
}

test("an issue answer landing after logout never puts its secret into the page", async ({
  page,
  lane,
  account,
  seen,
}) => {
  await openConsole(page, lane)
  await signIn(page, account, seen)
  const writes = await recordWrites(page, "secret-value")
  const issue = await holdNext(page, CONSOLE_KEYS_PATH, "POST")
  await page.fill("#project", LATE_PROJECT)
  await page.click("#issue-button")
  await issue.held
  const logout = await logoutHeld(page)
  const lists = countRequests(page, CONSOLE_KEYS_PATH, "GET")

  const answered = page.waitForResponse((r) =>
    isCall(r, CONSOLE_KEYS_PATH, "POST")
  )
  issue.release()
  const response = await answered
  expect(response.status()).toBe(201)
  const { secret } = (await response.json()) as { secret: string }
  seen.add(secret)
  await response.finished()

  await staysEqual(
    () => screen(page, secret),
    UNTOUCHED,
    "the late issue answer wrote"
  )
  expect(lists.count, "the late issue answer refreshed the list").toBe(0)
  await reloadAfter(page, logout)
  expect(
    writes.filter((length) => length > 0),
    "#secret-value was written at some point before the reload"
  ).toEqual([])
  expect((await screen(page, secret)).secretInPage).toBe(false)
})

test("a 409 landing after logout writes no conflict and refreshes nothing", async ({
  page,
  lane,
  account,
  seen,
}) => {
  await openConsole(page, lane)
  await signIn(page, account, seen)
  const taken = await issueKey(page, seen, TAKEN_PROJECT)
  await page.click("#secret-close")
  const issue = await holdNext(page, CONSOLE_KEYS_PATH, "POST")
  await page.fill("#project", TAKEN_PROJECT)
  await page.click("#issue-button")
  await issue.held
  const logout = await logoutHeld(page)
  const lists = countRequests(page, CONSOLE_KEYS_PATH, "GET")

  const answered = page.waitForResponse((r) =>
    isCall(r, CONSOLE_KEYS_PATH, "POST")
  )
  issue.release()
  const response = await answered
  expect(response.status()).toBe(409)
  await response.finished()

  await staysEqual(
    () => screen(page, taken.secret),
    UNTOUCHED,
    "the late 409 wrote"
  )
  expect(lists.count, "the late 409 refreshed the list").toBe(0)
  await reloadAfter(page, logout)
})

test("a revoke succeeding after logout announces nothing, refreshes nothing, moves no focus", async ({
  page,
  lane,
  account,
  seen,
}) => {
  await openConsole(page, lane)
  await signIn(page, account, seen)
  const issued = await issueKey(page, seen, REVOKED_PROJECT)
  await page.click("#secret-close")
  const revokePath = `${CONSOLE_KEYS_PATH}/${issued.kid}/revoke`
  const revoke = await holdNext(page, revokePath, "POST")
  await revokeDialogFor(page, issued.kid)
  await page.click("#revoke-confirm")
  await revoke.held
  const logout = await logoutHeld(page)
  const lists = countRequests(page, CONSOLE_KEYS_PATH, "GET")

  const answered = page.waitForResponse((r) => isCall(r, revokePath, "POST"))
  revoke.release()
  const response = await answered
  expect(response.ok(), "the real gateway revoked the key").toBe(true)
  // Not response.finished(): the page acts on a revoke answer when its headers arrive and
  // never reads the body, and the answer is no-store (#83), so Chromium does not buffer the
  // unread body and never reports it finished (measured). The arm has run once the response
  // is here; what it may not do is watched for SETTLE_MS below.

  await staysEqual(
    () => screen(page, issued.secret),
    UNTOUCHED,
    "the late revoke answer wrote"
  )
  expect(lists.count, "the late revoke answer refreshed the list").toBe(0)
  await reloadAfter(page, logout)
})
