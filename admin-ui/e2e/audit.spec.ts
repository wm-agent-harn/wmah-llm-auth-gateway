import { AUDIT_PATH, USAGE_SUMMARY_PATH } from "../src/lib/constants.ts"
import { SEED } from "./seed.ts"
import { expect, settle, signIn, test } from "./fixtures.ts"

// The seeded rows (seed.ts): 8 inside the last day, 9 inside the last week.
const ROWS_LAST_DAY = 8
const ROWS_LAST_WEEK = 9

test("the audit search sends nothing without a period, then searches the seeded rows by it", async ({
  page,
  lane,
  traffic,
}) => {
  await signIn(page, lane, "alice", "#/audit")
  await expect(page.getByRole("heading", { name: "감사" })).toBeVisible()
  const search = page.getByRole("button", { name: "검색" })
  await expect(search).toBeDisabled()
  await page.getByLabel("since (이후, 포함)").fill("2026-01-01T00:00")
  await expect(search).toBeDisabled()
  await settle(page)
  expect(
    traffic
      .apiRequests()
      .filter((request) => new URL(request.url).pathname === AUDIT_PATH)
  ).toEqual([])

  await page.getByRole("button", { name: "최근 1일" }).click()
  await search.click()
  await expect(page.getByTestId("audit-row-count")).toHaveText(
    String(ROWS_LAST_DAY)
  )
  const sent = traffic
    .apiRequests()
    .filter((request) => new URL(request.url).pathname === AUDIT_PATH)
  expect(sent).toHaveLength(1)
  const params = new URL(sent[0].url).searchParams
  expect(params.get("since")).toMatch(/Z$/)
  expect(params.get("until")).toMatch(/Z$/)

  await page.getByRole("button", { name: "최근 7일" }).click()
  await search.click()
  await expect(page.getByTestId("audit-row-count")).toHaveText(
    String(ROWS_LAST_WEEK)
  )
})

test("the audit search filters by actor: alice's admin_ui events only", async ({
  page,
  lane,
}) => {
  await signIn(page, lane, "alice", "#/audit")
  await page.getByRole("button", { name: "최근 1일" }).click()
  await page.getByLabel("actor kind").click()
  await page.getByRole("option", { name: "admin_ui" }).click()
  await page.getByLabel("actor id").fill("alice")
  await page.getByRole("button", { name: "검색" }).click()
  await expect(page.getByTestId("audit-row-count")).toHaveText(
    String(SEED.aliceAdminEvents24h)
  )
  await expect(page.locator("tbody")).not.toContainText(
    "bootstrap_admin_bearer"
  )
})

test("usage per owner over the period, from the seeded proxy outcomes", async ({
  page,
  lane,
  traffic,
}) => {
  await signIn(page, lane, "alice", "#/usage")
  const run = page.getByRole("button", { name: "집계" })
  await expect(run).toBeDisabled()
  await page.getByLabel("집계 기준").click()
  await page.getByRole("option", { name: "owner" }).click()
  await page.getByRole("button", { name: "최근 1일" }).click()
  await run.click()

  for (const owner of [SEED.owner, SEED.otherOwner] as const) {
    const row = page.locator(`tr[data-usage-key="${owner}"]`)
    await expect(row.locator('[data-column="requests"]')).toHaveText(
      String(SEED.requests24h[owner])
    )
    await expect(row.locator('[data-column="successes"]')).toHaveText(
      String(SEED.successes24h[owner])
    )
    await expect(row.locator('[data-column="total_tokens"]')).toHaveText(
      String(SEED.tokens24h[owner])
    )
  }
  const sent = traffic
    .apiRequests()
    .filter((request) => new URL(request.url).pathname === USAGE_SUMMARY_PATH)
  expect(new URL(sent[0].url).searchParams.get("by")).toBe("owner")
})
