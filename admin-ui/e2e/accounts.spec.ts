import { ACCOUNTS_PATH, KEYS_PATH } from "../src/lib/constants.ts"
import type {
  AccountWithPassword,
  IssuedKey,
  KeyList,
} from "../src/lib/api-types.ts"
import {
  apiPost,
  apiSignIn,
  consoleName,
  expect,
  expectAdminEvent,
  settle,
  signIn,
  test,
  traces,
} from "./fixtures.ts"

const TEAM = "e2e-team"

// Base UI's toast viewport: the one live region every action result is announced in.
const ANNOUNCEMENTS = { name: "Notifications" } as const

test("create → offboard: the temporary password shown once, the person's keys revoked with the account", async ({
  page,
  lane,
  ledger,
}) => {
  const username = consoleName("acct")
  await signIn(page, lane, "alice", "#/accounts")
  await expect(page.getByRole("heading", { name: "콘솔 계정" })).toBeVisible()

  // --- create ---
  let mark = await ledger.mark()
  await page.getByRole("button", { name: "계정 생성" }).click()
  const createDialog = page.getByRole("dialog", { name: "콘솔 계정 생성" })
  await createDialog.getByLabel("사용자명").fill(username)
  await createDialog.getByLabel("team").fill(TEAM)
  const createdResponse = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === ACCOUNTS_PATH &&
      response.request().method() === "POST"
  )
  await createDialog.getByRole("button", { name: "생성" }).click()
  const created = (await (await createdResponse).json()) as AccountWithPassword
  expect(created.temporary_password).toMatch(/^lag_tp_/)
  await expect(createDialog.getByTestId("one-time-value")).toHaveText(
    created.temporary_password
  )
  // The result is announced by username — never by the temporary password.
  const announced = page.getByRole("region", ANNOUNCEMENTS)
  await expect(announced).toContainText(`${username} 생성됨`)
  await expect(announced).not.toContainText(created.temporary_password)
  let events = await ledger.since(mark)
  expect(
    events.map((event) => [event.fields.action, event.fields.owner])
  ).toEqual([["create", username]])
  expectAdminEvent(events[0], {
    operator: "alice",
    route: ACCOUNTS_PATH,
    action: "create",
  })
  await createDialog.getByRole("button", { name: "닫기" }).click()
  await expect(page.locator(`tr[data-username="${username}"]`)).toBeVisible()
  expect(await traces(page)).not.toContain(created.temporary_password)
  await page.getByRole("button", { name: "계정 생성" }).click()
  await expect(createDialog.getByLabel("사용자명")).toHaveValue("")
  await expect(createDialog.getByTestId("one-time-value")).toHaveCount(0)
  await createDialog.getByRole("button", { name: "취소" }).click()
  await expect(createDialog).toBeHidden()

  // The person holds a key, so the offboarding has something to revoke.
  const bob = await apiSignIn(lane, "bob")
  const held = await apiPost<IssuedKey>(bob, KEYS_PATH, {
    owner: username,
    team: TEAM,
  })

  // --- offboard, only after the confirmation ---
  mark = await ledger.mark()
  await page.getByRole("button", { name: `${username} 오프보딩` }).click()
  const confirm = page.getByRole("alertdialog", { name: "오프보딩" })
  await expect(confirm).toContainText(username)
  await confirm.getByRole("button", { name: "유지", exact: true }).click()
  await settle(page)
  expect(await ledger.since(mark)).toEqual([])

  // The rare, severe action: confirmed only by typing the username exactly.
  await page.getByRole("button", { name: `${username} 오프보딩` }).click()
  const typed = confirm.getByRole("textbox")
  const confirmButton = confirm.getByRole("button", {
    name: "오프보딩",
    exact: true,
  })
  await expect(typed).toHaveValue("")
  await expect(confirmButton).toBeDisabled()
  await typed.fill(username.slice(0, -1))
  await expect(confirmButton).toBeDisabled()
  await typed.fill(username)
  await confirmButton.click()
  await expect(confirm).toBeHidden()
  const result = page.getByTestId("offboard-result")
  await expect(result).toContainText(`${username} 오프보딩 완료`)
  await expect(result.getByTestId("offboard-revoked-count")).toHaveText("1")
  await expect(result).toContainText(held.kid)
  await expect(page.locator(`tr[data-username="${username}"]`)).toHaveCount(0)
  // The row that opened the confirmation is gone: focus lands on the result.
  await expect(result).toBeFocused()
  await expect(announced).toContainText(`${username} 오프보딩 완료`)

  const route = `${ACCOUNTS_PATH}/${username}/offboard`
  events = await ledger.since(mark)
  expect(
    events.map((event) => [event.fields.action, event.fields.kid])
  ).toEqual([
    ["revoke", held.kid],
    ["offboard", ""],
  ])
  expectAdminEvent(events[0], { operator: "alice", route, action: "revoke" })
  expectAdminEvent(events[1], { operator: "alice", route, action: "offboard" })
  expect(new Set(events.map((event) => event.fields.correlation_id)).size).toBe(
    1
  )

  const keys = await page.evaluate(
    async (path) => {
      const response = await fetch(path)
      return (await response.json()) as KeyList
    },
    `${KEYS_PATH}?owner=${encodeURIComponent(username)}&status=active`
  )
  expect(keys.keys).toEqual([])
})

test("reset shows a new temporary password once; delete needs the confirmation and sends DELETE", async ({
  page,
  lane,
  ledger,
  traffic,
}) => {
  const username = consoleName("reset")
  const bob = await apiSignIn(lane, "bob")
  const created = await apiPost<AccountWithPassword>(bob, ACCOUNTS_PATH, {
    username,
    team: TEAM,
  })
  await signIn(page, lane, "alice", "#/accounts")

  // --- reset ---
  let mark = await ledger.mark()
  await page.getByRole("button", { name: `${username} 비밀번호 리셋` }).click()
  const resetDialog = page.getByRole("dialog", { name: "비밀번호 리셋" })
  await resetDialog.getByRole("button", { name: "리셋" }).click()
  const shown = resetDialog.getByTestId("one-time-value")
  await expect(shown).toHaveText(/^lag_tp_/)
  const temporary = (await shown.textContent()) ?? ""
  expect(temporary).not.toBe(created.temporary_password)
  let events = await ledger.since(mark)
  expect(events.map((event) => event.fields.action)).toEqual(["reset"])
  expectAdminEvent(events[0], {
    operator: "alice",
    route: `${ACCOUNTS_PATH}/${username}/reset`,
    action: "reset",
  })
  await resetDialog.getByRole("button", { name: "닫기" }).click()
  expect(await traces(page)).not.toContain(temporary)

  // --- delete ---
  mark = await ledger.mark()
  const since = Date.now()
  await page.getByRole("button", { name: `${username} 삭제` }).click()
  const confirm = page.getByRole("alertdialog", { name: "계정 삭제" })
  await confirm.getByRole("button", { name: "계정 삭제", exact: true }).click()
  await expect(confirm).toBeHidden()
  await expect(page.locator(`tr[data-username="${username}"]`)).toHaveCount(0)
  // The row that opened the confirmation is gone: focus lands on the account count.
  await expect(page.getByTestId("account-count").locator("..")).toBeFocused()
  expect(
    traffic
      .apiRequests(since)
      .filter((request) => request.method !== "GET")
      .map((request) => `${request.method} ${new URL(request.url).pathname}`)
  ).toEqual([`DELETE ${ACCOUNTS_PATH}/${username}`])
  events = await ledger.since(mark)
  expect(events.map((event) => event.fields.action)).toEqual(["delete"])
  expectAdminEvent(events[0], {
    operator: "alice",
    route: `${ACCOUNTS_PATH}/${username}`,
    action: "delete",
  })
})

test("an offboarding the vault cannot finish keeps the confirmation open, names the key left, and the retry finishes it", async ({
  page,
  lane,
  ledger,
}) => {
  const username = consoleName("incomplete")
  const bob = await apiSignIn(lane, "bob")
  await apiPost<AccountWithPassword>(bob, ACCOUNTS_PATH, {
    username,
    team: TEAM,
  })
  const held = await apiPost<IssuedKey>(bob, KEYS_PATH, {
    owner: username,
    team: TEAM,
  })
  await signIn(page, lane, "alice", "#/accounts")
  const row = page.locator(`tr[data-username="${username}"]`)
  await expect(row).toHaveCount(1)

  const mark = await ledger.mark()
  const confirm = page.getByRole("alertdialog", { name: "오프보딩" })
  const unjam = await ledger.jamRevokeOf(held.kid)
  try {
    await page.getByRole("button", { name: `${username} 오프보딩` }).click()
    await confirm.getByRole("textbox").fill(username)
    await confirm.getByRole("button", { name: "오프보딩", exact: true }).click()
    const refusal = confirm.locator('[data-error-code="offboard_incomplete"]')
    await expect(refusal).toContainText("오프보딩이 끝나지 않았습니다")
    await expect(refusal).toContainText(`남음: ${held.kid}`)
    await expect(refusal).toContainText("계정은 남아 있습니다")
    await settle(page)
    await expect(confirm).toBeVisible()
    await expect(page.getByTestId("offboard-result")).toHaveCount(0)
    expect(await ledger.since(mark)).toEqual([])
  } finally {
    await unjam()
  }

  await confirm.getByRole("button", { name: "오프보딩", exact: true }).click()
  await expect(confirm).toBeHidden()
  const result = page.getByTestId("offboard-result")
  await expect(result).toContainText(`${username} 오프보딩 완료`)
  await expect(result).toContainText(held.kid)
  await expect(row).toHaveCount(0)
  const events = await ledger.since(mark)
  expect(
    events.map((event) => [event.fields.action, event.fields.kid])
  ).toEqual([
    ["revoke", held.kid],
    ["offboard", ""],
  ])
})
