// The usage screen's three cards and its ranking (#98): what each card says and draws, over a
// period of this file's own — older than any another spec reads (seed.ts).

import type { Page } from "@playwright/test"

import {
  KEYS_PATH,
  USAGE_LATENCY_PATH,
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
// The preset lengths — 1 day by the hour, 7 and 30 days by the day — and one with far more days
// than labels fit.
const PERIODS_DAYS = [1, 7, 30, 200] as const
const WIDTHS = [1280, 1440] as const
// Sub-pixel layout: boxes closer than this are not touching.
const EPSILON_PX = 0.5

// Another period, for the groupings: a day further back than any the trends are read over.
const GROUPS_END_HOURS_AGO = 300 * HOURS_PER_DAY
// audit_pg.py SUMMARY_MAX_ROWS: the named groups a summary gives a row each.
const NAMED_ROWS = 200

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

/** Runs the screen over the `days` that end with the seeded period, or `endHoursAgo`; its
 * trend, as read. */
async function readPeriod(
  page: Page,
  days: number,
  endHoursAgo = PERIOD_END_HOURS_AGO
): Promise<UsageTimeseries> {
  const until = new Date(Date.now() - endHoursAgo * MS_PER_HOUR)
  const since = new Date(until.getTime() - days * HOURS_PER_DAY * MS_PER_HOUR)
  await page.getByRole("button", { name: "직접 지정" }).click()
  await page.getByLabel("시작").fill(localInput(since))
  await page.getByLabel("종료").fill(localInput(until))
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
      lines: all('path[fill="none"]'),
      paths: svg.querySelectorAll("path").length,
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
    test(`every period is drawn as a line inside its plot, its x labels apart, at ${width}px`, async ({
      page,
      lane,
    }) => {
      await page.setViewportSize({ width, height: 900 })
      await signIn(page, lane, "alice", "#/usage")
      for (const days of PERIODS_DAYS) {
        await readPeriod(page, days)
        for (const measure of ["requests", "error-rate", "tokens"]) {
          const what = `${days}d ${measure}`
          const { plot, lines, paths, labels } = await drawn(page, measure)
          expect(lines, `${what} line`).toHaveLength(1)
          expectApart(lines, plot, `${what} line`)
          // An amount has a light area under its line; a rate has none.
          expect(paths, `${what} paths`).toBe(measure === "error-rate" ? 1 : 2)
          expect(labels.length, `${what} x labels`).toBeGreaterThan(1)
          expectApart(labels, plot, `${what} x label`)
        }
      }
    })
  }
})

test.describe("by each grouping", () => {
  // 206 requests: two of demo-small, one refused before it named anything, and 203 of
  // demo-large, each of a project of its own.
  const PROJECTS = 203
  const run = uniqueName("group")
  const project = (index: number) => `${run}-${String(index).padStart(3, "0")}`

  test.beforeAll(({ lane }) => {
    const common = {
      kid: run,
      owner: `${run}-owner`,
      result: "success",
      agoMinutes: (GROUPS_END_HOURS_AGO + 1) * MINUTES_PER_HOUR,
    }
    // Every row of the period is counted, so what an earlier run left there goes first.
    psql(
      lane.pgContainer,
      "delete from lag_audit.usage_events where occurred_at < " +
        `now() - interval '${GROUPS_END_HOURS_AGO} hours';`
    )
    psql(
      lane.pgContainer,
      proxyOutcomesSql([
        ...[2, 4].map((tookSeconds) => ({
          ...common,
          id: `${run}-${tookSeconds}s`,
          team: `${run}-team-a`,
          project: `${run}-top`,
          model: "demo-small",
          tokens: 100,
          tookSeconds,
        })),
        {
          ...common,
          id: `${run}-refused`,
          team: null,
          result: "auth_failure",
          tookSeconds: 1,
        },
        ...Array.from({ length: PROJECTS }, (_, index) => ({
          ...common,
          id: project(index),
          team: `${run}-team-b`,
          project: project(index),
          model: "demo-large",
          tokens: 1,
        })),
      ]),
      PG_APP_ROLE
    )
  })

  const table = (page: Page) =>
    page.getByRole("region", { name: "사용량 순위 표" })
  /** A row's name, counts and, by model, its times, as the table shows them. */
  const shown = (page: Page, row: string) =>
    table(page).locator(`tr${row}`).locator("td").allInnerTexts()
  const cells = (name: string, requests: number, tokens: number, of: string) =>
    [name, String(requests), String(tokens), of] as const

  test("the rows add up to one total, with a row for no name and one for the rest", async ({
    page,
    lane,
    traffic,
  }) => {
    await signIn(page, lane, "alice", "#/usage")
    await readPeriod(page, 1, GROUPS_END_HOURS_AGO)
    const total = cells("합계", 206, 403, "99.5%\n성공 205건")
    const none = cells("(없음)", 1, 0, "0.0%\n낮음\n성공 0건")
    const count = page.getByTestId("usage-row-count")

    await expect(count).toHaveText("1")
    expect(await shown(page, '[data-usage-row="total"]')).toEqual(total)
    for (const [choice, named] of [
      ["소유자별", 1],
      ["팀별", 2],
      ["프로젝트별", NAMED_ROWS],
    ] as const) {
      await page.getByRole("radio", { name: choice }).check()
      await expect(count.locator("..")).toHaveText(
        `${choice} ${named}개 · 요청순`
      )
      expect(await shown(page, '[data-usage-row="total"]')).toEqual(total)
      // Every request names an owner, even the refused one.
      if (choice !== "소유자별")
        expect(await shown(page, '[data-usage-row="none"]')).toEqual(none)
      await expect(table(page).locator('[data-usage-row="other"]')).toHaveCount(
        choice === "프로젝트별" ? 1 : 0
      )
    }
    // Past the 200th: the last four of the projects that tie.
    expect(await shown(page, '[data-usage-row="other"]')).toEqual(
      cells("그 밖의 4개", 4, 4, "100.0%\n성공 4건")
    )
    // What adds rows up draws no bar.
    await expect(
      table(page).locator("[data-usage-row] .bg-chart-series")
    ).toHaveCount(2) // the row for no name, requests and tokens

    expect(
      traffic
        .apiRequests()
        .filter(({ url }) => new URL(url).pathname === USAGE_LATENCY_PATH)
    ).toEqual([])
    await page.getByRole("radio", { name: "모델별" }).check()
    const model = (name: string) => `[data-usage-key="${name}"]`
    await expect(table(page).locator(`tr${model("demo-small")}`)).toContainText(
      "95%는"
    )
    expect(await shown(page, model("demo-small"))).toEqual([
      ...cells("demo-small", 2, 200, "100.0%\n성공 2건"),
      "3초\n95%는 3.9초 이내",
    ])
    // Without an attempt to time it from, and refused before any model was called.
    expect(await shown(page, model("demo-large"))).toEqual([
      ...cells("demo-large", 203, 203, "100.0%\n성공 203건"),
      "—",
    ])
    expect(await shown(page, '[data-usage-row="none"]')).toEqual([...none, "—"])
    expect(await shown(page, '[data-usage-row="total"]')).toEqual([
      ...total,
      "—",
    ])
  })

  test("while rows of another choice stay on screen, only that choice's times are beside them", async ({
    page,
    lane,
  }) => {
    const row = table(page).locator('tr[data-usage-key="demo-small"]')
    const times = row.locator('[data-column="latency"]')
    let release = () => {}
    const holdSummary = async () => {
      const released = new Promise<void>((resolve) => (release = resolve))
      await page.route(
        (url) => url.pathname === USAGE_SUMMARY_PATH,
        async (route) => {
          await released
          await route.continue()
        },
        { times: 1 }
      )
    }

    await signIn(page, lane, "alice", "#/usage")
    await readPeriod(page, 1, GROUPS_END_HOURS_AGO)
    await page.getByRole("radio", { name: "모델별" }).check()
    await expect(times).toContainText("3초")

    // Another period: its own times are read before its rows are.
    await holdSummary()
    const read = page.waitForResponse(
      (response) => new URL(response.url()).pathname === USAGE_LATENCY_PATH
    )
    await readPeriod(page, 2, GROUPS_END_HOURS_AGO)
    await (await read).finished()
    await expect(times).toHaveText("불러오는 중")
    release()
    await expect(times).toContainText("3초")

    // Another grouping of the same period: they are still these rows' times.
    await holdSummary()
    await page.getByRole("radio", { name: "팀별" }).check()
    await expect(
      page.locator(".card-surface").filter({ has: table(page) })
    ).toHaveCSS("opacity", "0.5")
    await expect(times).toContainText("3초")
    release()
    await expect(row).toHaveCount(0)
  })

  test("the rows stay when only their times cannot be read", async ({
    page,
    lane,
  }) => {
    await page.route(
      (url) => url.pathname === USAGE_LATENCY_PATH,
      (route) =>
        route.fulfill({ status: 504, json: { error: "audit_query_timeout" } }),
      { times: 1 }
    )
    await signIn(page, lane, "alice", "#/usage")
    await readPeriod(page, 1, GROUPS_END_HOURS_AGO)
    await page.getByRole("radio", { name: "모델별" }).check()
    await expect(page.getByRole("alert")).toContainText(
      "응답 시간 · 조회 시간이 초과되었습니다"
    )
    await expect(
      table(page).locator('tr[data-usage-key="demo-small"]')
    ).toBeVisible()
    const times = table(page).getByRole("columnheader", { name: "응답 시간" })
    await expect(times).toHaveCount(0)

    await page.getByRole("button", { name: "새로고침" }).click()
    await expect(times).toBeVisible()
    await expect(page.getByRole("alert")).toHaveCount(0)
  })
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
  await expect(row(listed.owner)).toBeVisible()
  await expect(page.locator('[data-column="holder"]')).toHaveCount(0)
})
