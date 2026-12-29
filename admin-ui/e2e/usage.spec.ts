// The usage screen's three cards and its ranking (#98): what each card says and draws, over a
// period of this file's own — older than any another spec reads (seed.ts).

import type { Page } from "@playwright/test"

import {
  KEYS_PATH,
  MODELS_PATH,
  USAGE_LATENCY_PATH,
  USAGE_SUMMARY_PATH,
  USAGE_TIMESERIES_PATH,
} from "../src/lib/constants.ts"
import type { IssuedKey, Model, UsageTimeseries } from "../src/lib/api-types.ts"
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
// Another, for the amounts, between the two.
const AMOUNTS_END_HOURS_AGO = 270 * HOURS_PER_DAY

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

const table = (page: Page) =>
  page.getByRole("region", { name: "사용량 순위 표" })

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

  /** A row's name, counts, amount and, by model, its times, as the table shows them. */
  const shown = async (page: Page, row: string) =>
    (await table(page).locator(`tr${row}`).locator("td").allInnerTexts()).map(
      (text) => text.replaceAll("\u00a0", " ")
    )
  const cells = (
    name: string,
    requests: number,
    tokens: number,
    amount: string,
    of: string
  ) => [name, String(requests), String(tokens), amount, of] as const
  // The seeded usage has a total and no more, which no price can be put to.
  const NO_TOKENS = "토큰 기록 없음"

  test("the rows add up to one total, with a row for no name and one for the rest", async ({
    page,
    lane,
    traffic,
  }) => {
    await signIn(page, lane, "alice", "#/usage")
    await readPeriod(page, 1, GROUPS_END_HOURS_AGO)
    const total = cells(
      "합계",
      206,
      403,
      `${NO_TOKENS}\n205건 제외: ${NO_TOKENS} 205`,
      "99.5%\n성공 205건"
    )
    const none = cells("(없음)", 1, 0, "—", "0.0%\n낮음\n성공 0건")
    const count = page.getByTestId("usage-row-count")

    await expect(count).toHaveText("1")
    expect(await shown(page, '[data-usage-row="total"]')).toEqual(total)
    for (const [choice, named] of [
      ["소유자별", 1],
      ["팀별", 2],
      ["프로젝트별", PROJECTS + 1],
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
    // The summary gives 200 names a row: the last four of the projects that tie are past it.
    expect(await shown(page, '[data-usage-row="other"]')).toEqual(
      cells("그 밖의 4개", 4, 4, NO_TOKENS, "100.0%\n성공 4건")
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
      ...cells("demo-small", 2, 200, NO_TOKENS, "100.0%\n성공 2건"),
      "3초\n95%는 3.9초 이내",
    ])
    // Without an attempt to time it from, and refused before any model was called.
    expect(await shown(page, model("demo-large"))).toEqual([
      ...cells("demo-large", 203, 203, NO_TOKENS, "100.0%\n성공 203건"),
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
    const hold = async (path: string) => {
      const released = new Promise<void>((resolve) => (release = resolve))
      await page.route(
        (url) => url.pathname === path,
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

    // Another period: its own times are read before its rows are, and then after them.
    for (const [days, first, last] of [
      [2, USAGE_LATENCY_PATH, USAGE_SUMMARY_PATH],
      [3, USAGE_SUMMARY_PATH, USAGE_LATENCY_PATH],
    ] as const) {
      await hold(last)
      const read = page.waitForResponse(
        (response) => new URL(response.url()).pathname === first
      )
      await readPeriod(page, days, GROUPS_END_HOURS_AGO)
      await (await read).finished()
      await settle(page)
      await expect(times).toHaveText("불러오는 중")
      release()
      await expect(times).toContainText("3초")
    }

    // Another grouping of the same period: they are still these rows' times.
    await hold(USAGE_SUMMARY_PATH)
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

test("a price typed on the models screen makes amounts of past use; what has none is counted, not zero", async ({
  page,
  lane,
}) => {
  const run = uniqueName("amount")
  const [priced, euro, unlisted, silent] = [
    `${run}-priced`,
    `${run}-euro`,
    `${run}-unlisted`,
    `${run}-silent`,
  ]
  const request = {
    kid: run,
    owner: `${run}-owner`,
    result: "success",
    agoMinutes: (AMOUNTS_END_HOURS_AGO + 1) * MINUTES_PER_HOUR,
  }
  // The total counts every row of the period, so what an earlier run left there goes first.
  psql(
    lane.pgContainer,
    "delete from lag_audit.usage_events where occurred_at between " +
      `now() - interval '${AMOUNTS_END_HOURS_AGO + 2} hours' and ` +
      `now() - interval '${AMOUNTS_END_HOURS_AGO} hours';`
  )
  psql(
    lane.pgContainer,
    proxyOutcomesSql([
      {
        ...request,
        id: `${run}-1`,
        model: priced,
        tokens: 1_050_000,
        tookSeconds: 65,
        usage: {
          prompt_tokens: 1_000_000,
          completion_tokens: 50_000,
          prompt_tokens_details: {
            cached_tokens: 300_000,
            cache_write_tokens: 200_000,
          },
        },
      },
      {
        ...request,
        id: `${run}-2`,
        model: priced,
        result: "upstream_timeout",
      },
      {
        ...request,
        id: `${run}-3`,
        model: euro,
        tokens: 2_500_000,
        usage: { input_tokens: 2_000_000, output_tokens: 500_000 },
      },
      ...["4", "5"].map((id) => ({
        ...request,
        id: `${run}-${id}`,
        model: unlisted,
        tokens: 1050,
        usage: { prompt_tokens: 1000, completion_tokens: 50 },
      })),
      { ...request, id: `${run}-6`, model: silent, tokens: 1050 },
      { ...request, id: `${run}-7`, result: "auth_failure" },
    ]),
    PG_APP_ROLE
  )
  await apiPost<Model>(await apiSignIn(lane, "bob"), MODELS_PATH, {
    name: euro,
    provider: "alpha",
    provider_model: euro,
    price: {
      effective_from: "2020-01-01",
      currency: "EUR",
      input_per_1m: "1.00",
      cached_input_per_1m: "0.10",
      output_per_1m: "4.00",
    },
  })
  const open = (screen: string) =>
    page
      .getByRole("navigation", { name: "주 메뉴" })
      .getByRole("link", { name: screen })
      .click()
  const byModel = async () => {
    await open("사용량")
    await readPeriod(page, 1, AMOUNTS_END_HOURS_AGO)
    await page.getByRole("radio", { name: "모델별" }).check()
  }
  const amount = (row: string) =>
    table(page).locator(`tr${row} [data-column="cost"]`)
  // The lines of a cell apart, as they are on screen.
  const asDrawn = { useInnerText: true }
  const amountOf = (model: string) => amount(`[data-usage-key="${model}"]`)

  // A price from before that use, without what it costs to write to the cache.
  await signIn(page, lane, "alice", "#/models")
  await page.getByRole("button", { name: "모델 추가" }).click()
  const add = page.getByRole("dialog", { name: "모델 추가" })
  await add.getByLabel("이름", { exact: true }).fill(priced)
  await add.getByLabel("Provider", { exact: true }).selectOption("alpha")
  await add.getByLabel("Provider 쪽 이름").fill(priced)
  await add.getByLabel("입력", { exact: true }).fill("1.00")
  await add.getByLabel("캐시 입력").fill("0.10")
  await expect(add.getByLabel("캐시 쓰기 (선택)")).toHaveAccessibleDescription(
    "캐시 쓰기를 따로 과금하지 않는 모델은 입력과 같은 값 · 비우면 캐시에 쓴 요청은 「단가 없음」"
  )
  await add.getByLabel("출력", { exact: true }).fill("4.00")
  await add.getByLabel("적용 시작일 (UTC)").fill("2020-01-01")
  await add.getByRole("button", { name: "추가" }).click()
  await expect(add).toBeHidden()
  await byModel()
  await expect(amountOf(priced)).toHaveText("단가 없음")

  // With it, the same use has an amount.
  await open("모델")
  await page.getByRole("button", { name: `${priced} 모델 동작` }).click()
  await page.getByRole("menuitem", { name: "수정" }).click()
  const edit = page.getByRole("dialog", { name: "모델 수정" })
  await edit
    .getByRole("checkbox", { name: "이미 적용된 가격 바로잡기" })
    .check()
  await expect(edit.getByLabel("캐시 쓰기 (선택)")).toHaveValue("")
  await edit.getByLabel("캐시 쓰기 (선택)").fill("1.25")
  await edit.getByRole("button", { name: "저장" }).click()
  await expect(edit).toBeHidden()
  await expect(page.locator(`tr[data-model="${priced}"]`)).toContainText(
    "입력 1.00 · 캐시 0.10 · 캐시 쓰기 1.25 · 출력 4.00 USD"
  )

  // A new price starts out blank, and says what it would go without.
  await page.getByRole("button", { name: `${priced} 모델 동작` }).click()
  await page.getByRole("menuitem", { name: "수정" }).click()
  const cacheWrite = edit.getByLabel("캐시 쓰기 (선택)")
  await expect(cacheWrite).toHaveValue("")
  await expect(cacheWrite).toHaveAccessibleDescription(/그날 단가 1\.25/)
  const correct = edit.getByRole("checkbox", {
    name: "이미 적용된 가격 바로잡기",
  })
  await correct.check()
  await expect(cacheWrite).toHaveValue("1.25")
  await correct.uncheck()
  await cacheWrite.fill("1.50")
  await expect(cacheWrite).not.toHaveAccessibleDescription(/그날 단가/)
  await edit.getByRole("button", { name: "취소" }).click()
  await expect(edit).toBeHidden()
  await byModel()
  // (500,000 * 1.00 + 300,000 * 0.10 + 200,000 * 1.25 + 50,000 * 4.00) / 1,000,000 = 0.98
  await expect(amountOf(priced)).toHaveText("USD 0.98 1건 제외", asDrawn)
  // (2,000,000 * 1.00 + 500,000 * 4.00) / 1,000,000 = 4
  await expect(amountOf(euro)).toHaveText("EUR 4.00")
  await expect(amountOf(unlisted)).toHaveText("단가 없음")
  await expect(amountOf(silent)).toHaveText("토큰 기록 없음")
  await expect(amount('[data-usage-row="none"]')).toHaveText("—")
  const total = "EUR 4.00 USD 0.98 4건 제외: 단가 없음 2, 토큰 기록 없음 2"
  await expect(amount('[data-usage-row="total"]')).toHaveText(total, asDrawn)
  await expect(
    page.getByText("금액은 단가로 계산한 추정치 · 청구액과 다를 수 있음")
  ).toBeVisible()

  // The file has the same amounts, a column for each currency.
  const file = await page
    .getByRole("link", { name: "CSV 내보내기" })
    .evaluate(async (link: HTMLAnchorElement) =>
      (await fetch(link.href)).text()
    )
  const lines = file.split("\r\n")
  expect(lines[0]).toMatch(/,unmeasured_requests,cost_EUR,cost_USD$/)
  expect(lines).toContain(`${priced},2,1,1050000,0,1,,0.98`)
  expect(lines).toContain(`${euro},1,1,2500000,0,0,4,`)

  // With an amount, what it leaves out and a response time in one row.
  await expect(
    table(page).locator(`tr[data-usage-key="${priced}"]`)
  ).toContainText("95%는 65초 이내")
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: 900 })
    expect(
      await table(page).evaluate(
        (region) => region.scrollWidth - region.clientWidth
      ),
      `the table scrolls sideways at ${width}px`
    ).toBe(0)
  }

  await page.getByRole("radio", { name: "팀별" }).check()
  await expect(
    table(page).locator('tr[data-usage-key="seed-team"]')
  ).toBeVisible()
  await expect(amount('[data-usage-row="total"]')).toHaveText(total, asDrawn)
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
