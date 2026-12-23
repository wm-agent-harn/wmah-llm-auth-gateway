// Enter in a field submits its form (#107): signing in, issuing and changing the password each
// finish from the keyboard, with exactly one request and no navigation. The page's CSP keeps
// form-action 'none', so a submission the script failed to stop would be refused and reported
// -- the csp fixture fails any spec whose page reports a refusal.

import type { Page } from "@playwright/test"

import {
  countRequests,
  expect,
  isCall,
  newPassword,
  openConsole,
  openPasswordPanel,
  signIn,
  staysEqual,
  test,
} from "./fixtures.ts"
import {
  CONSOLE_KEYS_PATH,
  CONSOLE_PASSWORD_PATH,
  CONSOLE_PATH,
} from "./lane.ts"

const LOGIN_PATH = `${CONSOLE_PATH}/login`
const ISSUED_PROJECT = "entered"
const HELD_PRESSES = 5
const PASSWORD_CHANGED =
  "비밀번호를 바꿨습니다. 이 탭을 포함한 모든 session에서 로그아웃되었습니다. 새 비밀번호로 다시 로그인하세요."
// The page's own answer to a 422 for a short password (page.py), not the browser's bubble.
const TOO_SHORT_PREFIX = "새 비밀번호는 "
const TOO_SHORT_SUFFIX = "자 이상 "

/** Counts main-frame navigations from now on: a submission nothing stopped would be one. */
function countNavigations(page: Page): { count: number } {
  const counter = { count: 0 }
  page.on("framenavigated", (frame) => {
    if (frame === page.mainFrame()) counter.count += 1
  })
  return counter
}

test("Enter in a sign-in field signs in once, and the page does not navigate", async ({
  page,
  lane,
  account,
  seen,
}) => {
  await openConsole(page, lane)
  const navigations = countNavigations(page)
  const logins = countRequests(page, LOGIN_PATH, "POST")
  await page.fill("#username", account.username)
  await page.fill("#password", account.password)
  const listed = page.waitForResponse((r) =>
    isCall(r, CONSOLE_KEYS_PATH, "GET")
  )
  await page.press("#password", "Enter")
  await listed
  await expect(page.locator("#app")).toBeVisible()
  await expect(page.locator("#login-panel")).toBeHidden()
  await seen.cookiesOf(page.context())
  await staysEqual(async () => logins.count, 1, "not exactly one sign-in")
  expect(navigations.count, "the page navigated").toBe(0)
  expect(page.url()).toBe(`${lane.origin}${CONSOLE_PATH}`)
})

test("a held Enter signs in once: its repeats submit nothing", async ({
  page,
  lane,
  account,
  seen,
}) => {
  await openConsole(page, lane)
  const logins = countRequests(page, LOGIN_PATH, "POST")
  await page.fill("#username", account.username)
  await page.fill("#password", account.password)
  await page.focus("#password")
  // After the first press, each keyboard.down is a repeat (KeyboardEvent.repeat), as a key held
  // down sends them. Measured on this Chromium with the page's guard held back: 5 presses, 5
  // sign-ins.
  for (let press = 0; press < HELD_PRESSES; press += 1)
    await page.keyboard.down("Enter")
  await page.keyboard.up("Enter")
  await expect(page.locator("#app")).toBeVisible()
  await seen.cookiesOf(page.context())
  await staysEqual(async () => logins.count, 1, "a held Enter signed in again")
})

test("Enter in an issue field issues one key, and the secret panel takes focus", async ({
  page,
  lane,
  account,
  seen,
}) => {
  await openConsole(page, lane)
  await signIn(page, account, seen)
  const navigations = countNavigations(page)
  const issues = countRequests(page, CONSOLE_KEYS_PATH, "POST")
  await page.fill("#project", ISSUED_PROJECT)
  const posted = page.waitForResponse((r) =>
    isCall(r, CONSOLE_KEYS_PATH, "POST")
  )
  await page.press("#label", "Enter")
  const answer = await posted
  expect(answer.status()).toBe(201)
  const { secret } = (await answer.json()) as { secret: string }
  seen.add(secret)
  await expect(page.locator("#secret-box")).toBeVisible()
  await expect(page.locator("#issue-button")).toBeDisabled()
  await expect(page.locator("#copy-button")).toBeFocused()
  await staysEqual(async () => issues.count, 1, "not exactly one issue")
  expect(navigations.count, "the page navigated").toBe(0)
})

test("Enter in a password field changes the password, and a short one gets the page's own answer", async ({
  page,
  lane,
  account,
  seen,
}) => {
  await openConsole(page, lane)
  await signIn(page, account, seen)
  await openPasswordPanel(page)
  const navigations = countNavigations(page)

  // novalidate: a new password under minlength still goes to the server, whose refusal the
  // page explains in #password-error -- the browser's validation bubble does not stop it.
  const short = "short"
  await page.fill("#current-password", account.password)
  await page.fill("#new-password", short)
  await page.fill("#new-password-confirm", short)
  const refused = page.waitForResponse((r) =>
    isCall(r, CONSOLE_PASSWORD_PATH, "POST")
  )
  await page.press("#new-password-confirm", "Enter")
  expect((await refused).status()).toBe(422)
  await expect(page.locator("#password-error")).toContainText(TOO_SHORT_PREFIX)
  await expect(page.locator("#password-error")).toContainText(TOO_SHORT_SUFFIX)

  const next = newPassword(seen)
  await page.fill("#new-password", next)
  await page.fill("#new-password-confirm", next)
  const changed = page.waitForResponse((r) =>
    isCall(r, CONSOLE_PASSWORD_PATH, "POST")
  )
  await page.press("#new-password-confirm", "Enter")
  expect((await changed).status()).toBe(204)
  await expect(page.locator("#login-panel")).toBeVisible()
  await expect(page.locator("#page-status")).toHaveText(PASSWORD_CHANGED)
  expect(navigations.count, "the page navigated").toBe(0)

  // And the sign-in form, back on screen, takes the new password the same way.
  await signIn(page, { ...account, password: next }, seen)
})
