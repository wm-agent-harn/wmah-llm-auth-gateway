// The usage screen's three cards and its ranking (#98): what each card says and draws, over a
// period of this file's own — older than any another spec reads (seed.ts).

import type { Page } from "@playwright/test"

import {
  KEYS_PATH,
  USAGE_SUMMARY_PATH,
  USAGE_TIMESERIES_PATH,
} from "../src/lib/constants.ts"
import type { IssuedKey, UsageTimeseries } from "../src/lib/api-types.ts"
import {
  apiPost,
  apiSignIn,
  expect,
  settle,
  signIn,
  test,
  uniqueName,
} from "./fixtures.ts"
import { psql } from "./infra.ts"
import { PG_APP_ROLE } from "./lane.ts"
import { proxyOutcomesSql } from "./seed.ts"

const HOURS_PER_DAY = 24
const MINUTES_PER_HOUR = 60
const MS_PER_HOUR = 3_600_000
// The seeded period: one outcome an hour over 31 days, ending 40 days ago.
const PERIOD_END_HOURS_AGO = 40 * HOURS_PER_DAY
const SEEDED_HOURS = 31 * HOURS_PER_DAY
// Every eighth call failed: 12.5%, a high error rate.
const FAILS_EVERY = 8
const TOKENS = 98_765
// The preset lengths, drawn as bars: 1 day by the hour, 7 and 30 days by the day.
const BAR_PERIODS_DAYS = [1, 7, 30] as const
const WIDTHS = [1280, 1440] as const
// Longer than a bar per day fits: drawn as a line.
const LINE_PERIOD_DAYS = 200
// Sub-pixel layout: boxes closer than this are not touching.
const EPSILON_PX = 0.5

const CARDS = "요청 수, 오류율, 토큰의 추이"

/** A Date as an `<input type="datetime-local">` value, in local time — the browser and this
 * runner share the host's zone. */
function localInput(instant: Date): string {
  const pad = (value: number) => String(value).padStart(2, "0")
  return (
    `${instant.getFullYear()}-${pad(instant.getMonth() + 1)}-${pad(instant.getDate())}` +
    `T${pad(instant.getHours())}:${pad(instant.getMinutes())}`
  )
}

/** Runs the screen over the `days` that end with the seeded period; its trend, as read. */
async function readPeriod(page: Page, days: number): Promise<UsageTimeseries> {
  const until = new Date(Date.now() - PERIOD_END_HOURS_AGO * MS_PER_HOUR)
  const since = new Date(until.getTime() - days * HOURS_PER_DAY * MS_PER_HOUR)
  await page.getByRole("button", { name: "직접 지정" }).click()
  await page.getByLabel("since (이후, 포함)").fill(localInput(since))
  await page.getByLabel("until (이전, 제외)").fill(localInput(until))
  const read = page.waitForResponse((response) => {
    const url = new URL(response.url())
    return (
      url.pathname === USAGE_TIMESERIES_PATH &&
      !url.searchParams.has("group_by")
    )
  })
  await page.getByRole("button", { name: "집계" }).click()
  const trend = (await (await read).json()) as UsageTimeseries
  const requests = trend.points.reduce((sum, point) => sum + point.requests, 0)
  await expect(page.getByTestId("trend-requests-total")).toHaveText(
    requests.toLocaleString("ko-KR")
  )
  return trend
}

type Box = { left: number; right: number; top: number; bottom: number }

/** The marks and the texts of one card's plot, with the plot itself, as drawn. */
async function drawn(page: Page, measure: string) {
  return page.locator(`[data-plot="${measure}"] svg`).evaluate((svg) => {
    const box = (element: Element) => {
      const { left, right, top, bottom } = element.getBoundingClientRect()
      return { left, right, top, bottom }
    }
    const all = (selector: string) =>
      [...svg.querySelectorAll(selector)].map(box)
    return {
      plot: box(svg),
      bars: all("[data-bar]"),
      values: all("[data-bar-label]"),
      // The x axis: the texts along the bottom edge.
      labels: all("text").filter(
        (text) => text.top > svg.getBoundingClientRect().bottom - 24
      ),
    }
  })
}

function expectApart(boxes: readonly Box[], plot: Box, what: string) {
  boxes.forEach((box, index) => {
    expect(box.left, `${what} ${index} cut at the left`).toBeGreaterThan(
      plot.left - EPSILON_PX
    )
    expect(box.right, `${what} ${index} cut at the right`).toBeLessThan(
      plot.right + EPSILON_PX
    )
    expect(box.top, `${what} ${index} cut at the top`).toBeGreaterThan(
      plot.top - EPSILON_PX
    )
    if (index > 0)
      expect(
        box.left,
        `${what} ${index} touches the one before`
      ).toBeGreaterThan(boxes[index - 1].right)
  })
}

test.describe("over a period of its own", () => {
  test.beforeAll(({ lane }) => {
    const run = uniqueName("trend")
    psql(
      lane.pgContainer,
      proxyOutcomesSql(
        Array.from({ length: SEEDED_HOURS }, (_, hour) => ({
          id: `${run}-${hour}`,
          kid: run,
          owner: "trend-owner",
          result: hour % FAILS_EVERY === 0 ? "provider_error" : "success",
          agoMinutes:
            (PERIOD_END_HOURS_AGO + hour) * MINUTES_PER_HOUR +
            MINUTES_PER_HOUR / 2,
          tokens: TOKENS,
        }))
      ),
      PG_APP_ROLE
    )
  })

  test("each card gives the period's total; the keyboard reads every bucket as 표로 보기 has it", async ({
    page,
    lane,
  }) => {
    await signIn(page, lane, "alice", "#/usage")
    const { points } = await readPeriod(page, 7)
    const sum = (field: "requests" | "successes" | "total_tokens") =>
      points.reduce((total, point) => total + point[field], 0)
    const failures = sum("requests") - sum("successes")
    expect(failures).toBeGreaterThan(0)
    // Failures over requests for the whole period.
    const rate = (100 * failures) / sum("requests")
    await expect(page.getByTestId("trend-error-rate-total")).toHaveText(
      `${rate.toLocaleString("ko-KR", { maximumFractionDigits: 1 })}%`
    )
    await expect(page.getByTestId("trend-tokens-total")).toHaveText(
      `${Math.round(sum("total_tokens") / 10_000).toLocaleString("ko-KR")}만`
    )

    const trends = page.getByTestId("usage-trends")
    await trends.getByText("표로 보기").click()
    const rows = await trends
      .getByRole("region", { name: "추이 표" })
      .locator("tbody tr")
      .evaluateAll((elements) =>
        elements.map((row) =>
          [...row.querySelectorAll("td")].map((cell) => cell.textContent)
        )
      )
    expect(rows).toHaveLength(points.length)

    // One stop for the three cards; from its first bucket to its last, key by key.
    await trends.getByRole("group", { name: CARDS }).focus()
    await page.keyboard.press("Home")
    const reading = trends.locator('[aria-live="polite"]')
    for (const [range, requests, , errorRate, tokens] of rows) {
      await expect(reading).toHaveText(
        `${range}, 요청 ${requests}건, 오류율 ${errorRate === "—" ? "없음(요청 없음)" : errorRate}, 토큰 ${tokens}`
      )
      await page.keyboard.press("ArrowRight")
    }
  })

  for (const width of WIDTHS) {
    test(`bars and their labels stay apart and inside the plot at ${width}px`, async ({
      page,
      lane,
    }) => {
      await page.setViewportSize({ width, height: 900 })
      await signIn(page, lane, "alice", "#/usage")
      for (const days of BAR_PERIODS_DAYS) {
        const { points } = await readPeriod(page, days)
        const used = points.filter((point) => point.requests > 0).length
        for (const measure of ["requests", "error-rate", "tokens"]) {
          const what = `${days}d ${measure}`
          const { plot, bars, values, labels } = await drawn(page, measure)
          if (measure !== "error-rate") expect(bars, what).toHaveLength(used)
          expectApart(bars, plot, `${what} bar`)
          expectApart(values, plot, `${what} value`)
          expect(labels.length, `${what} x labels`).toBeGreaterThan(1)
          expectApart(labels, plot, `${what} x label`)
        }
      }
      // So long that a bar would be thinner than its gap: no bars, a line.
      await readPeriod(page, LINE_PERIOD_DAYS)
      for (const measure of ["requests", "error-rate", "tokens"]) {
        const { plot, bars, labels } = await drawn(page, measure)
        expect(bars, measure).toHaveLength(0)
        expectApart(labels, plot, `${measure} x label`)
        await expect(
          page.locator(`[data-plot="${measure}"] path[fill="none"]`)
        ).toHaveCount(1)
      }
    })
  }
})

test("the ranking names whose key a kid is from the list the menu already read", async ({
  page,
  lane,
  traffic,
}) => {
  const api = await apiSignIn(lane, "bob")
  const listed = await apiPost<IssuedKey>(api, KEYS_PATH, {
    owner: uniqueName("holder"),
    team: "e2e-team",
  })
  const unlisted = uniqueName("gone")
  const agoMinutes = (PERIOD_END_HOURS_AGO + 1) * MINUTES_PER_HOUR
  psql(
    lane.pgContainer,
    proxyOutcomesSql(
      [listed.kid, unlisted].map((kid) => ({
        id: `holder-${kid}`,
        kid,
        owner: listed.owner,
        result: "success",
        agoMinutes,
      }))
    ),
    PG_APP_ROLE
  )

  await signIn(page, lane, "alice", "#/keys")
  await expect(page.locator(`tr[data-kid="${listed.kid}"]`)).toBeVisible()
  await settle(page)
  const opened = Date.now()
  await page
    .getByRole("navigation", { name: "주 메뉴" })
    .getByRole("link", { name: "사용량" })
    .click()
  await expect(page.getByTestId("key-trend-legend")).toBeVisible()
  await settle(page)
  // Opening the screen sends its own three reads and nothing for the names.
  expect(
    traffic
      .apiRequests(opened)
      .map((request) => new URL(request.url).pathname)
      .sort()
  ).toEqual([USAGE_SUMMARY_PATH, USAGE_TIMESERIES_PATH, USAGE_TIMESERIES_PATH])

  await readPeriod(page, 1)
  const row = (key: string) => page.locator(`tr[data-usage-key="${key}"]`)
  await expect(row(listed.kid).locator('[data-column="holder"]')).toHaveText(
    `${listed.owner} · e2e-team`
  )
  await expect(row(unlisted)).toBeVisible()
  await expect(row(unlisted).locator('[data-column="holder"]')).toHaveCount(0)

  // By owner, the row is the owner already.
  await page.getByRole("radio", { name: "소유자별" }).check()
  await page.getByRole("button", { name: "집계" }).click()
  await expect(row(listed.owner)).toBeVisible()
  await expect(page.locator('[data-column="holder"]')).toHaveCount(0)
})
