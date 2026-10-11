import { KEYS_PATH } from "../src/lib/constants.ts"
import type { IssuedKey } from "../src/lib/api-types.ts"
import {
  apiPost,
  apiSignIn,
  expect,
  expectAdminEvent,
  settle,
  signIn,
  test,
  traces,
  uniqueName,
} from "./fixtures.ts"

test.use({ permissions: ["clipboard-read", "clipboard-write"] })

test("issue → reissue → revoke: each raw key shown once, each event admin_ui on the app's route", async ({
  page,
  lane,
  ledger,
}) => {
  const owner = uniqueName("owner")
  await signIn(page, lane, "alice", "#/keys")
  await expect(page.getByRole("heading", { name: "키" })).toBeVisible()

  // --- issue ---
  let mark = await ledger.mark()
  await page.getByRole("button", { name: "키 발급" }).click()
  const issueDialog = page.getByRole("dialog", { name: "키 발급" })
  await issueDialog.getByLabel("owner").fill(owner)
  await issueDialog.getByLabel("team").fill("e2e-team")
  await issueDialog.getByLabel("ttl_days (선택)").fill("90")
  const issuedResponse = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === KEYS_PATH &&
      response.request().method() === "POST"
  )
  await issueDialog.getByRole("button", { name: "발급" }).click()
  const issued = (await (await issuedResponse).json()) as IssuedKey
  expect(issued.secret).toMatch(/^lag_sk_/)
  await expect(issueDialog.getByTestId("one-time-value")).toHaveText(
    issued.secret
  )
  await issueDialog.getByRole("button", { name: "복사" }).click()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
    issued.secret
  )
  let events = await ledger.since(mark)
  expect(
    events.map((event) => [event.fields.action, event.fields.kid])
  ).toEqual([["issue", issued.kid]])
  expectAdminEvent(events[0], {
    operator: "alice",
    route: KEYS_PATH,
    action: "issue",
  })

  await issueDialog.getByRole("button", { name: "닫기" }).click()
  await expect(issueDialog).toBeHidden()
  await expect(page.locator("body")).not.toContainText(issued.secret)
  // Reopened, the dialog is an empty form again, not the key it showed.
  await page.getByRole("button", { name: "키 발급" }).click()
  await expect(issueDialog.getByLabel("owner")).toHaveValue("")
  await expect(issueDialog.getByTestId("one-time-value")).toHaveCount(0)
  await issueDialog.getByRole("button", { name: "취소" }).click()
  await expect(issueDialog).toBeHidden()
  const firstRow = page.locator(`tr[data-kid="${issued.kid}"]`)
  await expect(firstRow).toHaveAttribute("data-status", "active")
  await expect(firstRow).toContainText("90일")

  // --- reissue, the lifetime carried over ---
  mark = await ledger.mark()
  await page.getByRole("button", { name: `${issued.kid} 재발급` }).click()
  const reissueDialog = page.getByRole("dialog", { name: "키 재발급" })
  const reissuedResponse = page.waitForResponse((response) =>
    response.url().endsWith(`/${issued.kid}/reissue`)
  )
  await reissueDialog.getByRole("button", { name: "재발급" }).click()
  const reissued = (await (await reissuedResponse).json()) as IssuedKey
  expect(reissued.kid).not.toBe(issued.kid)
  expect(reissued.secret).not.toBe(issued.secret)
  await expect(reissueDialog.getByTestId("one-time-value")).toHaveText(
    reissued.secret
  )
  const reissueRoute = `${KEYS_PATH}/${issued.kid}/reissue`
  events = await ledger.since(mark)
  expect(
    events.map((event) => [event.fields.action, event.fields.kid])
  ).toEqual([
    ["supersede", issued.kid],
    ["issue", reissued.kid],
  ])
  expectAdminEvent(events[0], {
    operator: "alice",
    route: reissueRoute,
    action: "supersede",
  })
  expectAdminEvent(events[1], {
    operator: "alice",
    route: reissueRoute,
    action: "issue",
  })

  await reissueDialog.getByRole("button", { name: "닫기" }).click()
  await expect(firstRow).toHaveAttribute("data-status", "superseded")
  const secondRow = page.locator(`tr[data-kid="${reissued.kid}"]`)
  await expect(secondRow).toHaveAttribute("data-status", "active")
  await expect(secondRow).toContainText("90일")

  // --- revoke, only after the confirmation ---
  mark = await ledger.mark()
  await page.getByRole("button", { name: `${reissued.kid} 폐기` }).click()
  const confirm = page.getByRole("alertdialog", { name: "키 폐기" })
  await expect(confirm).toContainText(reissued.kid)
  await confirm.getByRole("button", { name: "취소" }).click()
  await settle(page)
  expect(await ledger.since(mark)).toEqual([])

  await page.getByRole("button", { name: `${reissued.kid} 폐기` }).click()
  await confirm.getByRole("button", { name: "폐기 확인" }).click()
  await expect(confirm).toBeHidden()
  await expect(secondRow).toHaveAttribute("data-status", "revoked")
  events = await ledger.since(mark)
  expect(
    events.map((event) => [event.fields.action, event.fields.kid])
  ).toEqual([["revoke", reissued.kid]])
  expectAdminEvent(events[0], {
    operator: "alice",
    route: `${KEYS_PATH}/${reissued.kid}/revoke`,
    action: "revoke",
  })

  // Neither raw key survives a reload, anywhere the browser could keep one.
  await page.reload()
  await expect(secondRow).toHaveAttribute("data-status", "revoked")
  const left = await traces(page)
  expect(left).not.toContain(issued.secret)
  expect(left).not.toContain(reissued.secret)
})

test("a raw key on screen is gone after a reload, and the backend cannot show it again", async ({
  page,
  lane,
}) => {
  await signIn(page, lane, "bob", "#/keys")
  await page.getByRole("button", { name: "키 발급" }).click()
  const dialog = page.getByRole("dialog", { name: "키 발급" })
  await dialog.getByLabel("owner").fill(uniqueName("reload"))
  await dialog.getByLabel("team").fill("e2e-team")
  await dialog.getByRole("button", { name: "발급" }).click()
  const shown = dialog.getByTestId("one-time-value")
  await expect(shown).toHaveText(/^lag_sk_/)
  const secret = (await shown.textContent()) ?? ""

  await page.reload()
  await expect(page.getByTestId("signed-in-user")).toHaveText("bob")
  await expect(page.getByRole("dialog")).toHaveCount(0)
  expect(await traces(page)).not.toContain(secret)
  // The list the screen re-read carries no raw value either.
  const listed = await page.evaluate(async (path) => {
    const response = await fetch(path)
    return await response.text()
  }, KEYS_PATH)
  expect(listed).not.toContain(secret)
})

test("an active key with seven days or fewer left is highlighted; a longer one is not", async ({
  page,
  lane,
}) => {
  const api = await apiSignIn(lane, "bob")
  const soon = await apiPost<IssuedKey>(api, KEYS_PATH, {
    owner: uniqueName("soon"),
    team: "e2e-team",
    ttl_days: 3,
  })
  const later = await apiPost<IssuedKey>(api, KEYS_PATH, {
    owner: uniqueName("later"),
    team: "e2e-team",
    ttl_days: 30,
  })

  await signIn(page, lane, "alice", "#/keys")
  const soonRow = page.locator(`tr[data-kid="${soon.kid}"]`)
  const laterRow = page.locator(`tr[data-kid="${later.kid}"]`)
  await expect(soonRow).toHaveAttribute("data-expiring", "true")
  await expect(soonRow.getByTestId("expiring-badge")).toHaveText(
    "3일 · 만료 임박"
  )
  await expect(laterRow).toHaveAttribute("data-status", "active")
  await expect(laterRow).not.toHaveAttribute("data-expiring", /.*/)
  await expect(laterRow.getByTestId("expiring-badge")).toHaveCount(0)
})
