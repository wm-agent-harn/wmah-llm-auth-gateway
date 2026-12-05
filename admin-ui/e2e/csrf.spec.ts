import type { BrowserContext } from "@playwright/test"

import type { AccountWithPassword, IssuedKey } from "../src/lib/api-types.ts"
import {
  ACCOUNTS_PATH,
  CSRF_HEADER_NAME,
  JSON_MEDIA_TYPE,
  KEYS_PATH,
  LOGIN_PATH,
  SESSION_PATH,
} from "../src/lib/constants.ts"
import { SESSION_COOKIE_NAME, type LaneState } from "./lane.ts"
import {
  apiPost,
  apiSignIn,
  consoleName,
  expect,
  expectAdminEvent,
  settle,
  signIn,
  test,
  uniqueName,
} from "./fixtures.ts"

/** Another tab of this browser signs in again: the session cookie is replaced, and the
 * page under test still holds the CSRF token of the old session. */
async function signInAgainInAnotherTab(
  context: BrowserContext,
  lane: LaneState
) {
  const sessionCookie = async () =>
    (await context.cookies()).find(
      (cookie) => cookie.name === SESSION_COOKIE_NAME
    )?.value
  const before = await sessionCookie()
  const other = await context.newPage()
  await other.goto(`${lane.url}/`)
  const status = await other.evaluate(
    async ({ path, media, password }) =>
      (
        await fetch(path, {
          method: "POST",
          headers: { "content-type": media },
          body: JSON.stringify({ username: "alice", password }),
        })
      ).status,
    { path: LOGIN_PATH, media: JSON_MEDIA_TYPE, password: lane.passwords.alice }
  )
  expect(status).toBe(200)
  await other.close()
  expect(await sessionCookie()).not.toBe(before)
}

test("a stale CSRF token is refused on screen, the session is re-read, and the retry goes through", async ({
  page,
  context,
  lane,
  ledger,
  traffic,
}) => {
  await signIn(page, lane, "alice", "#/keys")
  await page.getByRole("button", { name: "키 발급" }).click()
  const dialog = page.getByRole("dialog", { name: "키 발급" })
  await dialog.getByLabel("owner").fill(uniqueName("csrf"))
  await dialog.getByLabel("team").fill("e2e-team")
  await signInAgainInAnotherTab(context, lane)

  const mark = await ledger.mark()
  const since = Date.now()
  const refused = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === KEYS_PATH &&
      response.request().method() === "POST"
  )
  await dialog.getByRole("button", { name: "발급" }).click()
  expect((await refused).status()).toBe(403)
  await expect(
    dialog.locator('[data-error-code="csrf_token_invalid"]')
  ).toContainText("다시 시도")
  await expect(dialog.getByTestId("one-time-value")).toHaveCount(0)

  // The refusal made the page re-read its session, and nothing was issued.
  const sent = traffic.apiRequests(since)
  const refusedAt = sent.findIndex(
    (request) =>
      request.method === "POST" && new URL(request.url).pathname === KEYS_PATH
  )
  expect(
    sent
      .slice(refusedAt + 1)
      .some(
        (request) =>
          request.method === "GET" &&
          new URL(request.url).pathname === SESSION_PATH
      )
  ).toBe(true)
  await settle(page)
  expect(await ledger.since(mark)).toEqual([])

  // The retry carries the fresh token and goes through.
  const retried = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === KEYS_PATH &&
      response.request().method() === "POST"
  )
  await dialog.getByRole("button", { name: "발급" }).click()
  const retry = await retried
  expect(retry.status()).toBe(201)
  expect(retry.request().headers()[CSRF_HEADER_NAME]).not.toBe(
    sent[refusedAt].headers[CSRF_HEADER_NAME]
  )
  await expect(dialog.getByTestId("one-time-value")).toHaveText(/^lag_sk_/)
  const events = await ledger.since(mark)
  expect(events.map((event) => event.fields.action)).toEqual(["issue"])
  expectAdminEvent(events[0], {
    operator: "alice",
    route: KEYS_PATH,
    action: "issue",
  })
})

test("a stale CSRF token on a confirmed revoke keeps the confirmation open with the refusal", async ({
  page,
  context,
  lane,
  ledger,
}) => {
  const bob = await apiSignIn(lane, "bob")
  const key = await apiPost<IssuedKey>(bob, KEYS_PATH, {
    owner: uniqueName("csrf-revoke"),
    team: "e2e-team",
  })
  await signIn(page, lane, "alice", "#/keys")
  const row = page.locator(`tr[data-kid="${key.kid}"]`)
  await expect(row).toHaveAttribute("data-status", "active")
  await signInAgainInAnotherTab(context, lane)

  const mark = await ledger.mark()
  await page.getByRole("button", { name: `${key.kid} 상세` }).click()
  await page
    .getByTestId("key-drawer")
    .getByRole("button", { name: `${key.kid} 폐기` })
    .click()
  const confirm = page.getByRole("alertdialog", { name: "키 폐기" })
  await confirm.getByRole("button", { name: "키 폐기", exact: true }).click()
  await expect(
    confirm.locator('[data-error-code="csrf_token_invalid"]')
  ).toContainText("다시 시도")
  await settle(page)
  await expect(confirm).toBeVisible()
  expect(await ledger.since(mark)).toEqual([])

  await confirm.getByRole("button", { name: "키 폐기", exact: true }).click()
  await expect(confirm).toBeHidden()
  await expect(row).toHaveAttribute("data-status", "revoked")
  const events = await ledger.since(mark)
  expect(events.map((event) => event.fields.action)).toEqual(["revoke"])
  expectAdminEvent(events[0], {
    operator: "alice",
    route: `${KEYS_PATH}/${key.kid}/revoke`,
    action: "revoke",
  })
})

test("a stale CSRF token on a confirmed account delete keeps the confirmation open with the refusal", async ({
  page,
  context,
  lane,
  ledger,
}) => {
  const username = consoleName("csrf-delete")
  const bob = await apiSignIn(lane, "bob")
  await apiPost<AccountWithPassword>(bob, ACCOUNTS_PATH, {
    username,
    team: "e2e-team",
  })
  await signIn(page, lane, "alice", "#/accounts")
  const row = page.locator(`tr[data-username="${username}"]`)
  await expect(row).toHaveCount(1)
  await signInAgainInAnotherTab(context, lane)

  const mark = await ledger.mark()
  await page.getByRole("button", { name: `${username} 삭제` }).click()
  const confirm = page.getByRole("alertdialog", { name: "계정 삭제" })
  await confirm.getByRole("button", { name: "계정 삭제", exact: true }).click()
  await expect(
    confirm.locator('[data-error-code="csrf_token_invalid"]')
  ).toContainText("다시 시도")
  await settle(page)
  await expect(confirm).toBeVisible()
  expect(await ledger.since(mark)).toEqual([])

  await confirm.getByRole("button", { name: "계정 삭제", exact: true }).click()
  await expect(confirm).toBeHidden()
  await expect(row).toHaveCount(0)
  const events = await ledger.since(mark)
  expect(events.map((event) => event.fields.action)).toEqual(["delete"])
  expectAdminEvent(events[0], {
    operator: "alice",
    route: `${ACCOUNTS_PATH}/${username}`,
    action: "delete",
  })
})

test("a stale CSRF token on a confirmed offboarding keeps the confirmation open with the refusal", async ({
  page,
  context,
  lane,
  ledger,
}) => {
  const username = consoleName("csrf-offboard")
  const bob = await apiSignIn(lane, "bob")
  await apiPost<AccountWithPassword>(bob, ACCOUNTS_PATH, {
    username,
    team: "e2e-team",
  })
  await signIn(page, lane, "alice", "#/accounts")
  const row = page.locator(`tr[data-username="${username}"]`)
  await expect(row).toHaveCount(1)
  await signInAgainInAnotherTab(context, lane)

  const mark = await ledger.mark()
  await page.getByRole("button", { name: `${username} 오프보딩` }).click()
  const confirm = page.getByRole("alertdialog", { name: "오프보딩" })
  await confirm.getByRole("textbox").fill(username)
  await confirm.getByRole("button", { name: "오프보딩", exact: true }).click()
  await expect(
    confirm.locator('[data-error-code="csrf_token_invalid"]')
  ).toContainText("다시 시도")
  await settle(page)
  await expect(confirm).toBeVisible()
  await expect(page.getByTestId("offboard-result")).toHaveCount(0)
  expect(await ledger.since(mark)).toEqual([])

  await confirm.getByRole("button", { name: "오프보딩", exact: true }).click()
  await expect(confirm).toBeHidden()
  await expect(page.getByTestId("offboard-result")).toContainText(
    `${username} 오프보딩 완료`
  )
  await expect(row).toHaveCount(0)
  const events = await ledger.since(mark)
  expect(events.map((event) => event.fields.action)).toEqual(["offboard"])
  expectAdminEvent(events[0], {
    operator: "alice",
    route: `${ACCOUNTS_PATH}/${username}/offboard`,
    action: "offboard",
  })
})
