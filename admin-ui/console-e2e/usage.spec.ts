// 「내 사용량」 (#129): what a person's own keys used, and whose answer is on screen.
//
// The lane calls no provider, so each spec writes the outcomes the gateway would have recorded
// into its usage stream, and the real gateway counts and prices them. Names and prices are made
// up, and every expected amount is worked out by hand.

import { randomUUID } from "node:crypto"

import { createClient } from "redis"

import {
  addPricedModel,
  adminIssueKey,
  countRequests,
  createAccount,
  expect,
  holdNext,
  isCall,
  newPassword,
  openConsole,
  openPasswordPanel,
  revokeDialogFor,
  signIn,
  staysEqual,
  test,
  type Account,
  type Hold,
  type Seen,
} from "./fixtures.ts"
import {
  CONSOLE_LOGOUT_PATH,
  CONSOLE_PASSWORD_PATH,
  CONSOLE_PROVIDER,
  CONSOLE_STREAM_KEY,
  CONSOLE_USAGE_PATH,
  JSON_MEDIA_TYPE,
  LOGOUT_FAILED,
  type ConsoleLaneState,
} from "./lane.ts"
import type { Locator, Page } from "@playwright/test"

const MS_PER_DAY = 86_400_000
const KEY_TTL_DAYS = 30
const SERVICE_UNAVAILABLE = 503

const READING = "사용량을 불러오는 중입니다."
const NOTHING = "이 기간에 사용한 기록이 없습니다."
const FAILED = "사용량을 불러오지 못했습니다. 잠시 후 다시 시도하세요."
const ESTIMATE =
  "금액은 단가로 계산한 추정치이며 실제 청구액과 다를 수 있습니다. 날짜는 UTC 기준이라 한국 시각 오전 9시에 바뀝니다."

type Outcome = {
  kid: string
  project: string
  model: string
  result?: string
  daysAgo?: number
  usage?: Record<string, unknown>
}

/** What the gateway records when a call with one of `account`'s keys ends. */
async function record(
  lane: ConsoleLaneState,
  account: Account,
  outcomes: readonly Outcome[]
): Promise<void> {
  const client = createClient({ url: lane.redisUrl })
  await client.connect()
  try {
    for (const outcome of outcomes) {
      const { kid, project, model, result = "success", daysAgo = 0 } = outcome
      const at = new Date(Date.now() - daysAgo * MS_PER_DAY).toISOString()
      await client.xAdd(CONSOLE_STREAM_KEY, "*", {
        event_kind: "proxy_usage",
        phase: "outcome",
        event_type: "outcome",
        correlation_id: randomUUID(),
        route: "/v1/chat/completions",
        occurred_at: at,
        created_at: at,
        kid,
        owner: account.username,
        team: account.team,
        project,
        model,
        result,
        ...(result === "model_not_found" ? {} : { provider: CONSOLE_PROVIDER }),
        ...(result === "success" ? { provider_status_code: "200" } : {}),
        ...(outcome.usage && { provider_usage: JSON.stringify(outcome.usage) }),
      })
    }
  } finally {
    await client.close()
  }
}

const usageRows = (page: Page) => page.locator("#my-usage-rows tr")
const usageRow = (page: Page, kid: string, model: string) =>
  usageRows(page).filter({ hasText: kid }).filter({ hasText: model })
/** A row's cells, a cell's lines joined as a screen reader hears them. */
const cells = (row: Locator) =>
  row
    .locator("td")
    .evaluateAll((found) =>
      found.map((cell) => (cell.textContent ?? "").replaceAll("\u00a0", " "))
    )

const status = (page: Page) => page.locator("#my-usage-status")
const table = (page: Page) => page.locator("#my-usage-table")

/** Presses a period and waits for the answer it asked for. */
async function choose(page: Page, days: 7 | 30): Promise<void> {
  const answered = page.waitForResponse(
    (r) =>
      isCall(r, CONSOLE_USAGE_PATH, "GET") &&
      new URL(r.url()).searchParams.get("days") === String(days)
  )
  await page.click(`#my-usage-${days}`)
  await answered
}

/** Lets the gateway answer the next usage read, and holds that answer until released: whoever
 * is signed in by then, it is still the answer to the one who asked. */
async function holdAnswer(page: Page): Promise<Hold> {
  let release!: () => void
  const gate = new Promise<void>((resolve) => (release = resolve))
  let signal!: () => void
  const held = new Promise<void>((resolve) => (signal = resolve))
  await page.route(
    (url) => url.pathname === CONSOLE_USAGE_PATH,
    async (route) => {
      const response = await route.fetch()
      signal()
      await gate
      await route.fulfill({ response })
    },
    { times: 1 }
  )
  return { held, release }
}

/** Changes the password on the open form, which ends the session and puts the sign-in form
 * back up. */
async function endSession(page: Page, account: Account, seen: Seen) {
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
}

test("the last 30 days of a person's own keys: what they cost, what that leaves out, and the total", async ({
  page,
  lane,
  account,
  seen,
}) => {
  const priced = `demo-priced-${randomUUID()}`
  const unlisted = `demo-unlisted-${randomUUID()}`
  await addPricedModel(lane, priced)
  const mine = await adminIssueKey(lane, seen, account, {
    project: "my-project",
    ttlDays: KEY_TTL_DAYS,
  })
  const other = await adminIssueKey(lane, seen, account, {
    project: "nightly-report",
    ttlDays: KEY_TTL_DAYS,
  })
  const at = { kid: mine.kid, project: "my-project" }
  await record(lane, account, [
    {
      ...at,
      model: priced,
      usage: {
        prompt_tokens: 1_000_000,
        completion_tokens: 50_000,
        total_tokens: 1_050_000,
        prompt_tokens_details: {
          cached_tokens: 300_000,
          cache_write_tokens: 200_000,
        },
      },
    },
    { ...at, model: priced, result: "upstream_timeout" },
    {
      ...at,
      model: priced,
      daysAgo: 10,
      usage: {
        input_tokens: 2_000_000,
        output_tokens: 0,
        total_tokens: 2_000_000,
      },
    },
    ...[1, 2].map(() => ({
      ...at,
      model: unlisted,
      usage: {
        prompt_tokens: 1000,
        completion_tokens: 50,
        total_tokens: 1050,
      },
    })),
    { ...at, model: "demo-misspelt", result: "model_not_found" },
    {
      kid: other.kid,
      project: "nightly-report",
      model: priced,
      usage: { total_tokens: 500 },
    },
  ])

  await openConsole(page, lane)
  await signIn(page, account, seen)
  await expect(table(page)).toBeVisible()
  await expect(status(page)).toHaveText("")
  await expect(page.getByText(ESTIMATE)).toBeVisible()
  await expect(page.locator("#my-usage-30")).toHaveAttribute(
    "aria-pressed",
    "true"
  )
  // (500,000 * 1.00 + 300,000 * 0.10 + 200,000 * 1.25 + 50,000 * 4.00) / 1,000,000 = 0.98,
  // and ten days ago 2,000,000 * 1.00 / 1,000,000 = 2
  expect(await cells(usageRow(page, mine.kid, priced))).toEqual([
    `${mine.kid}, my-project`,
    priced,
    "3",
    "3,050,000",
    "USD 2.98, 1건 제외",
  ])
  expect(await cells(usageRow(page, mine.kid, unlisted))).toEqual([
    `${mine.kid}, my-project`,
    unlisted,
    "2",
    "2,100",
    "단가 없음",
  ])
  expect(await cells(usageRow(page, other.kid, priced))).toEqual([
    `${other.kid}, nightly-report`,
    priced,
    "1",
    "500",
    "토큰 기록 없음",
  ])
  // Refused before any model was called: the name that was sent is not written anywhere.
  expect(await cells(usageRow(page, mine.kid, "(없음)"))).toEqual([
    `${mine.kid}, my-project`,
    "(없음)",
    "1",
    "0",
    "—",
  ])
  await expect(page.locator("#app")).not.toContainText("demo-misspelt")
  await expect(usageRows(page)).toHaveCount(5)
  expect(await cells(usageRows(page).last())).toEqual([
    "합계",
    "7",
    "3,052,600",
    "USD 2.98, 4건 제외: 단가 없음 2, 토큰 기록 없음 2",
  ])

  // The use of ten days ago is not in the last seven.
  await choose(page, 7)
  await expect(page.locator("#my-usage-7")).toHaveAttribute(
    "aria-pressed",
    "true"
  )
  await expect(page.locator("#my-usage-30")).toHaveAttribute(
    "aria-pressed",
    "false"
  )
  await expect(usageRows(page)).toHaveCount(5)
  expect((await cells(usageRow(page, mine.kid, priced))).at(-1)).toBe(
    "USD 0.98, 1건 제외"
  )
})

test("reading, nothing used and a failed read are three sentences, and a failure leaves the key list alone", async ({
  page,
  lane,
  account,
  seen,
}) => {
  const { kid } = await adminIssueKey(lane, seen, account, {
    project: "unused",
    ttlDays: KEY_TTL_DAYS,
  })
  const first = await holdNext(page, CONSOLE_USAGE_PATH, "GET")
  await openConsole(page, lane)
  await signIn(page, account, seen)
  await first.held
  await expect(status(page)).toHaveText(READING)
  await expect(table(page)).toBeHidden()
  first.release()
  await expect(status(page)).toHaveText(NOTHING)
  await expect(table(page)).toBeHidden()

  await page.route(
    (url) => url.pathname === CONSOLE_USAGE_PATH,
    (route) =>
      route.fulfill({
        status: SERVICE_UNAVAILABLE,
        contentType: JSON_MEDIA_TYPE,
        body: JSON.stringify({ detail: { error: "redis_unavailable" } }),
      }),
    { times: 1 }
  )
  await page.click("#my-usage-7")
  await expect(status(page)).toHaveText(FAILED)
  await expect(page.locator("#page-status")).toHaveText("")
  // The key list still works: its dialog opens, and the usage can be asked for again.
  await revokeDialogFor(page, kid)
  await page.click("#revoke-cancel")
  await choose(page, 7)
  await expect(status(page)).toHaveText(NOTHING)
  // No answer at all is the same sentence.
  await page.route(
    (url) => url.pathname === CONSOLE_USAGE_PATH,
    (route) => route.abort(),
    { times: 1 }
  )
  await page.click("#my-usage-30")
  await expect(status(page)).toHaveText(FAILED)
})

test("of two periods pressed one after the other, only the last one's answer stays", async ({
  page,
  lane,
  account,
  seen,
}) => {
  const model = `demo-priced-${randomUUID()}`
  await addPricedModel(lane, model)
  const { kid } = await adminIssueKey(lane, seen, account, {
    project: "periods",
    ttlDays: KEY_TTL_DAYS,
  })
  const usage = {
    prompt_tokens: 1_000_000,
    completion_tokens: 0,
    total_tokens: 1_000_000,
  }
  await record(lane, account, [
    { kid, project: "periods", model, usage },
    { kid, project: "periods", model, usage, daysAgo: 10 },
  ])
  await openConsole(page, lane)
  await signIn(page, account, seen)
  await expect(usageRows(page)).toHaveCount(2)

  // The rows of the period before are gone as soon as another is pressed.
  const slow = await holdAnswer(page)
  await page.click("#my-usage-30")
  await slow.held
  await expect(usageRows(page)).toHaveCount(0)
  await expect(table(page)).toBeHidden()
  await choose(page, 7)
  const total = () => cells(usageRows(page).last())
  const week = ["합계", "1", "1,000,000", "USD 1.00"]
  await expect.poll(total).toEqual(week)

  const late = page.waitForResponse((r) => isCall(r, CONSOLE_USAGE_PATH, "GET"))
  slow.release()
  await (await late).finished()
  await staysEqual(total, week, "the first period's answer was drawn")
})

test("the next person on the same tab sees nothing of the one before, not even from an answer that comes late", async ({
  page,
  lane,
  account,
  seen,
}) => {
  const next = await createAccount(lane, seen)
  const { kid } = await adminIssueKey(lane, seen, account, {
    project: "before",
    ttlDays: KEY_TTL_DAYS,
  })
  const theirs = await adminIssueKey(lane, seen, next, {
    project: "after",
    ttlDays: KEY_TTL_DAYS,
  })
  const model = `demo-unlisted-${randomUUID()}`
  await record(lane, account, [{ kid, project: "before", model }])
  await record(lane, next, [{ kid: theirs.kid, project: "after", model }])

  await openConsole(page, lane)
  await signIn(page, account, seen)
  await expect(usageRow(page, kid, model)).toHaveCount(1)
  const slow = await holdAnswer(page)
  await page.click("#my-usage-7")
  await slow.held
  await openPasswordPanel(page)
  await endSession(page, account, seen)
  await expect(usageRows(page)).toHaveCount(0)

  await signIn(page, next, seen)
  await expect(usageRow(page, theirs.kid, model)).toHaveCount(1)
  const late = page.waitForResponse((r) => isCall(r, CONSOLE_USAGE_PATH, "GET"))
  slow.release()
  expect(await (await late).text()).toContain(kid)
  await staysEqual(
    async () => [
      await usageRows(page).count(),
      (await page.locator("#app").textContent())!.includes(kid),
    ],
    [2, false],
    "a late answer was drawn for the next person"
  )

  // Nor do rows that were on screen stay behind the sign-in form.
  await endSession(page, next, seen)
  await expect(usageRows(page)).toHaveCount(0)
  await expect(page.locator("#app")).not.toContainText(theirs.kid)
})

test("an answer leaves an open revoke dialog alone", async ({
  page,
  lane,
  account,
  seen,
}) => {
  const { kid } = await adminIssueKey(lane, seen, account, {
    project: "dialog",
    ttlDays: KEY_TTL_DAYS,
  })
  await openConsole(page, lane)
  await signIn(page, account, seen)
  await expect(status(page)).toHaveText(NOTHING)
  const slow = await holdNext(page, CONSOLE_USAGE_PATH, "GET")
  await page.click("#my-usage-7")
  await slow.held
  await revokeDialogFor(page, kid)
  slow.release()
  await expect(status(page)).toHaveText(NOTHING)
  await expect(page.locator("#revoke-dialog")).toHaveJSProperty("open", true)
  await expect(page.locator("#revoke-cancel")).toBeFocused()
})

test("a logout the server refuses reads the usage again, over the period on screen", async ({
  page,
  lane,
  account,
  seen,
}) => {
  await openConsole(page, lane)
  await signIn(page, account, seen)
  await choose(page, 7)
  await expect(status(page)).toHaveText(NOTHING)
  // Still being read at the click, so its answer is dropped.
  const slow = await holdNext(page, CONSOLE_USAGE_PATH, "GET")
  await page.click("#my-usage-7")
  await slow.held
  await page.route(
    (url) => url.pathname === CONSOLE_LOGOUT_PATH,
    (route) => route.fulfill({ status: SERVICE_UNAVAILABLE, body: "" }),
    { times: 1 }
  )
  const reads = countRequests(page, CONSOLE_USAGE_PATH, "GET")
  const again = page.waitForRequest((r) => isCall(r, CONSOLE_USAGE_PATH, "GET"))
  await page.click("#logout-button")
  expect(new URL((await again).url()).searchParams.get("days")).toBe("7")
  await expect(page.locator("#page-status")).toHaveText(LOGOUT_FAILED)
  await expect(status(page)).toHaveText(NOTHING)
  expect(reads.count).toBe(1)
  slow.release()
})

test("the day the gateway started counting is said in UTC, beside the use since then", async ({
  browser,
  lane,
  account,
  seen,
  csp,
}) => {
  // West of UTC, midnight there is still the day before.
  const context = await browser.newContext({ timezoneId: "America/New_York" })
  const page = await context.newPage()
  await csp.watch(page)
  await page.route(
    (url) => url.pathname === CONSOLE_USAGE_PATH,
    async (route) => {
      const response = await route.fetch()
      const body = (await response.json()) as object
      await route.fulfill({
        response,
        json: { ...body, counted_from: "2030-01-24" },
      })
    }
  )
  await openConsole(page, lane)
  await signIn(page, account, seen)
  await expect(page.locator("#my-usage-since")).toHaveText(
    "2030년 1월 24일 도중부터 모은 사용량입니다. 그 전에 쓴 것은 들어 있지 않습니다."
  )
  await expect(status(page)).toHaveText(NOTHING)
  await context.close()
})
