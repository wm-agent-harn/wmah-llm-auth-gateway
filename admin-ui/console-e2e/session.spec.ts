// Signing in, the show-password switches, and the teardown that signs a person out.

import {
  adminIssueKey,
  expect,
  isCall,
  masked,
  maskState,
  newPassword,
  openConsole,
  openPasswordPanel,
  passwordFields,
  revealed,
  signIn,
  test,
  watchedPage,
  type Account,
  type Seen,
} from "./fixtures.ts"
import {
  CONSOLE_KEYS_PATH,
  CONSOLE_PASSWORD_PATH,
  SESSION_ENDED,
} from "./lane.ts"
import type { Page } from "@playwright/test"

// A key made by an admin for the account, so the list has a row to render.
const LISTED_PROJECT = "listed"
const LISTED_TTL_DAYS = 30
const PASSWORD_CHANGED = "비밀번호를 바꿨습니다."

/** Changes the password from the open form and waits for the teardown it causes. */
async function changePassword(
  page: Page,
  account: Account,
  seen: Seen
): Promise<string> {
  const next = newPassword(seen)
  await page.fill("#current-password", account.password)
  await page.fill("#new-password", next)
  await page.fill("#new-password-confirm", next)
  const changed = page.waitForResponse((r) =>
    isCall(r, CONSOLE_PASSWORD_PATH, "POST")
  )
  await page.click("#password-button")
  expect((await changed).status()).toBe(204)
  await expect(page.locator("#login-panel")).toBeVisible()
  return next
}

async function fieldValues(page: Page): Promise<string[]> {
  return page.evaluate(
    (fields) =>
      fields.map(
        (id) => (document.getElementById(id) as HTMLInputElement).value
      ),
    [...passwordFields(page)]
  )
}

test("signing in shows the account in the session bar and lists its keys", async ({
  page,
  lane,
  account,
  seen,
}) => {
  const listed = await adminIssueKey(lane, seen, account, {
    project: LISTED_PROJECT,
    ttlDays: LISTED_TTL_DAYS,
  })
  await openConsole(page, lane)
  await expect(page.locator("#session-bar")).toBeHidden()

  await signIn(page, account, seen)

  await expect(page.locator("#session-bar")).toBeVisible()
  await expect(page.locator("#who")).toHaveText(
    `${account.username} (${account.team})`
  )
  await expect(page.locator("#login-panel")).toBeHidden()
  await expect(page.locator("#key-rows tr")).toHaveCount(1)
  const row = page.locator("#key-rows tr").first()
  await expect(row.locator("td").first()).toHaveText(listed.kid)
  await expect(row.locator("td").nth(1)).toHaveText(LISTED_PROJECT)
  await expect(page.locator("#keys-empty")).toBeHidden()
})

test("both show-password switches reveal their fields, and the teardown masks them again", async ({
  page,
  lane,
  account,
  seen,
}) => {
  await openConsole(page, lane)
  await page.check("#login-show-password")
  await expect(page.locator("#password")).toHaveJSProperty("type", "text")
  await signIn(page, account, seen)
  await openPasswordPanel(page)
  await page.check("#change-show-passwords")
  expect(await maskState(page)).toEqual(revealed(page))

  // The teardown this form reaches itself: a changed password ends every session.
  await changePassword(page, account, seen)

  await expect(page.locator("#page-status")).toContainText(PASSWORD_CHANGED)
  expect(await maskState(page)).toEqual(masked(page))
  expect(await fieldValues(page)).toEqual(passwordFields(page).map(() => ""))
})

test("a session ended in another context sends the next action back to sign-in, torn down", async ({
  page,
  browser,
  lane,
  account,
  seen,
  csp,
}) => {
  await openConsole(page, lane)
  await page.check("#login-show-password")
  await signIn(page, account, seen)
  await openPasswordPanel(page)
  await page.check("#change-show-passwords")
  expect(await maskState(page)).toEqual(revealed(page))

  const other = await watchedPage(browser, csp)
  await openConsole(other, lane)
  await signIn(other, account, seen)
  await openPasswordPanel(other)
  await changePassword(other, account, seen)
  await other.context().close()

  // The next action here is refused for the session the other context ended.
  const refused = page.waitForResponse((r) =>
    isCall(r, CONSOLE_KEYS_PATH, "POST")
  )
  await page.click("#issue-button")
  expect((await refused).status()).toBe(401)

  await expect(page.locator("#login-panel")).toBeVisible()
  await expect(page.locator("#page-status")).toHaveText(SESSION_ENDED)
  await expect(page.locator("#page-status")).toBeFocused()
  await expect(page.locator("#app")).toBeHidden()
  await expect(page.locator("#session-bar")).toBeHidden()
  await expect(page.locator("#key-rows tr")).toHaveCount(0)
  expect(await maskState(page)).toEqual(masked(page))
  expect(await fieldValues(page)).toEqual(passwordFields(page).map(() => ""))
})
