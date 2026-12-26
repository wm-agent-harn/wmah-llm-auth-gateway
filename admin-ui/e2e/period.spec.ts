// What the period buttons do on the two screens that have them: a preset reads at once and the
// charts are drawn anew, and 새로고침 on one reads up to now, but a typed period waits for its
// button. Where "now" matters the page's clock is held, so it moves only when a test moves it.

import type { Page } from "@playwright/test"

import {
  AUDIT_HISTOGRAM_PATH,
  AUDIT_PATH,
  USAGE_SUMMARY_PATH,
  USAGE_TIMESERIES_PATH,
} from "../src/lib/constants.ts"
import { expect, settle, signIn, test, type Traffic } from "./fixtures.ts"

const MS_PER_MINUTE = 60_000
const MS_PER_HOUR = 60 * MS_PER_MINUTE
const MINUTES_LATER = 2
// Every period the screens ask for is whole: to the minute, both ends moved alike.
const PRESETS = [
  { name: "최근 1일", hours: 24, bucket: "hour" },
  { name: "최근 30일", hours: 720, bucket: "day" },
  { name: "최근 7일", hours: 168, bucket: "day" },
] as const

/** The periods sent to one path, in order. */
function periodsSentTo(traffic: Traffic, path: string) {
  return traffic
    .apiRequests()
    .map((request) => new URL(request.url))
    .filter((url) => url.pathname === path)
    .map(({ searchParams }) => ({
      since: Date.parse(searchParams.get("since")!),
      until: Date.parse(searchParams.get("until")!),
    }))
}

const requestsLine = (page: Page) =>
  page.locator('[data-plot="requests"] path[fill="none"]')

test("a usage preset reads the summary and both trends as soon as it is pressed, and the charts change with it", async ({
  page,
  lane,
}) => {
  await signIn(page, lane, "alice", "#/usage")
  await expect(page.getByTestId("key-trend-legend")).toBeVisible()
  for (const { name, hours, bucket } of PRESETS) {
    const before = await requestsLine(page).getAttribute("d")
    // One summary, one trend and one trend per key, each over the preset's length.
    const reads = Promise.all(
      [
        (url: URL) => url.pathname === USAGE_SUMMARY_PATH,
        (url: URL) =>
          url.pathname === USAGE_TIMESERIES_PATH &&
          !url.searchParams.has("group_by"),
        (url: URL) =>
          url.pathname === USAGE_TIMESERIES_PATH &&
          url.searchParams.has("group_by"),
      ].map((asked) =>
        page.waitForResponse((response) => {
          const url = new URL(response.url())
          const { searchParams } = url
          return (
            asked(url) &&
            Date.parse(searchParams.get("until")!) -
              Date.parse(searchParams.get("since")!) ===
              hours * MS_PER_HOUR
          )
        })
      )
    )
    const preset = page.getByRole("button", { name, exact: true })
    await preset.click()
    await expect(preset).toHaveAttribute("aria-pressed", "true")
    const [, trend] = await reads
    expect(new URL(trend.url()).searchParams.get("bucket"), name).toBe(bucket)
    await expect(
      requestsLine(page),
      `${name}: the same line`
    ).not.toHaveAttribute("d", before!)
  }
})

for (const { route, paths } of [
  { route: "#/usage", paths: [USAGE_SUMMARY_PATH, USAGE_TIMESERIES_PATH] },
  { route: "#/audit", paths: [AUDIT_PATH, AUDIT_HISTOGRAM_PATH] },
]) {
  test(`새로고침 on a preset reads up to now, the same length: ${route}`, async ({
    page,
    lane,
    traffic,
  }) => {
    const opened = new Date()
    await page.clock.setFixedTime(opened)
    await signIn(page, lane, "alice", route)
    const refresh = page.getByRole("button", { name: "새로고침" })
    await expect(refresh).toBeEnabled()
    await settle(page)
    const first = paths.map((path) => periodsSentTo(traffic, path))
    for (const sent of first) expect(sent.length).toBeGreaterThan(0)

    // Inside the same minute the period is the same one, read again.
    await refresh.click()
    for (const [index, path] of paths.entries()) {
      const { length } = first[index]
      await expect
        .poll(() => periodsSentTo(traffic, path).length)
        .toBe(2 * length)
      for (const period of periodsSentTo(traffic, path))
        expect(period).toEqual(first[index][0])
    }

    // Two minutes on, both of its ends are two minutes on.
    await expect(refresh).toBeEnabled()
    await page.clock.setFixedTime(
      new Date(opened.getTime() + MINUTES_LATER * MS_PER_MINUTE)
    )
    await refresh.click()
    for (const [index, path] of paths.entries()) {
      const { length } = first[index]
      await expect
        .poll(() => periodsSentTo(traffic, path).length)
        .toBe(3 * length)
      const { since, until } = first[index][0]
      for (const period of periodsSentTo(traffic, path).slice(2 * length))
        expect(period).toEqual({
          since: since + MINUTES_LATER * MS_PER_MINUTE,
          until: until + MINUTES_LATER * MS_PER_MINUTE,
        })
    }
  })

  test(`새로고침 while a typed period waits for its button reads the one on screen again: ${route}`, async ({
    page,
    lane,
    traffic,
  }) => {
    await signIn(page, lane, "alice", route)
    const refresh = page.getByRole("button", { name: "새로고침" })
    await expect(refresh).toBeEnabled()
    await settle(page)
    const first = paths.map((path) => periodsSentTo(traffic, path))

    await page.getByRole("button", { name: "직접 지정" }).click()
    await page.getByLabel("시작").fill("2026-01-02T03:04")
    await refresh.click()
    for (const [index, path] of paths.entries()) {
      await expect
        .poll(() => periodsSentTo(traffic, path).length)
        .toBe(2 * first[index].length)
      for (const period of periodsSentTo(traffic, path))
        expect(period).toEqual(first[index][0])
    }
  })
}

test("a new audit search keeps the last rows on screen, dimmed, until its own arrive", async ({
  page,
  lane,
}) => {
  const opened = new Date()
  await page.clock.setFixedTime(opened)
  await signIn(page, lane, "alice", "#/audit")
  const count = page.getByTestId("audit-row-count")
  await expect(count).toBeVisible()
  const lastDay = (await count.textContent())!
  await page.getByRole("button", { name: "최근 7일" }).click()
  await expect(count).not.toHaveText(lastDay)
  const rows = page.locator("tr[data-entry-id]")
  const lastWeek = await rows.count()

  // The next search, over the last day as it is two minutes on, is held on its way back.
  await page.clock.setFixedTime(
    new Date(opened.getTime() + MINUTES_LATER * MS_PER_MINUTE)
  )
  let release = () => {}
  const held = new Promise<void>((resolve) => (release = resolve))
  await page.route(
    (url) => url.pathname === AUDIT_PATH,
    async (route) => {
      await held
      await route.continue()
    }
  )
  await page.getByRole("button", { name: "최근 1일" }).click()
  const results = page.getByRole("status").filter({ hasText: "검색 중…" })
  await expect(results).toBeVisible()
  await expect(rows).toHaveCount(lastWeek)
  await expect(
    page
      .locator(".card-surface")
      .filter({ has: page.getByRole("region", { name: "감사 이벤트 표" }) })
  ).toHaveCSS("opacity", "0.5")

  // The oldest row, opened meanwhile, is not among the new ones: closing its drawer puts
  // focus on the results line instead of losing it.
  await rows.last().locator("[data-row-trigger]").click()
  const drawer = page.getByRole("dialog")
  await expect(drawer).toBeVisible()
  release()
  await expect(count).toHaveText(lastDay)
  await page.keyboard.press("Escape")
  await expect(drawer).toBeHidden()
  await expect(page.getByRole("status").filter({ has: count })).toBeFocused()
})
