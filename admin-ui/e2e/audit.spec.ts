import { readFileSync } from "node:fs"

import type { Page } from "@playwright/test"

import {
  AUDIT_HISTOGRAM_PATH,
  AUDIT_OPENING_PERIOD_HOURS,
  AUDIT_PATH,
  KEY_TREND_TOP,
  MODELS_PATH,
  MODELS_STOP_PATH,
  USAGE_OPENING_PERIOD_HOURS,
  USAGE_SUMMARY_PATH,
  USAGE_TIMESERIES_PATH,
} from "../src/lib/constants.ts"
import type {
  AuditHistogram,
  AuditPage,
  Model,
  UsageSummary,
} from "../src/lib/api-types.ts"
import { ianaTimeZone } from "../src/lib/time-zone.ts"
import { psql } from "./infra.ts"
import { PG_APP_ROLE } from "./lane.ts"
import {
  attemptId,
  BEYOND_SPEC_PERIODS_MINUTES,
  modelEventSql,
  proxyOutcomesSql,
  SEED,
} from "./seed.ts"
import {
  apiPost,
  apiSignIn,
  expect,
  settle,
  signIn,
  test,
  uniqueName,
  type SentRequest,
  type Traffic,
} from "./fixtures.ts"

// The seeded rows (seed.ts): 8 inside the last day, 9 inside the last week.
const ROWS_LAST_DAY = 8
const ROWS_LAST_WEEK = 9
const HOURS_LAST_DAY = 24
const MS_PER_HOUR = 3_600_000
// A typed period starting at 03:30: inside the six-hour bucket that starts at 00:00, so its
// first column, narrowed, holds the hours 03:00, 04:00 and 05:00.
const SIX_HOURS = 6
const TYPED_SINCE_HOUR = 3
const TYPED_SINCE_MINUTE = 30

// The seeded proxy outcomes inside the last day (seed.ts): one failed, the rest succeeded.
const FAILED_PROXY_ROW = "s-proxy-4"
const FAILED_PROXY_RESULT = "provider_error"
const SUCCEEDED_PROXY_ROW = "s-proxy-1"
const SUCCEEDED_PROXY_RESULT = "success"
// The two kids the seeded proxy outcomes of the last week were made with.
const KIDS_LAST_WEEK = 2
// The presets each screen opens on (lib/period.ts presetLabel of the *_OPENING_PERIOD_HOURS).
const AUDIT_OPENING_PRESET = "최근 1일"
const USAGE_OPENING_PRESET = "최근 7일"

/** What the browser sent to one path, with its query. */
function sentTo(traffic: Traffic, path: string, since = 0) {
  return traffic
    .apiRequests(since)
    .filter((request: SentRequest) => new URL(request.url).pathname === path)
    .map((request) => new URL(request.url).searchParams)
}

/** The length of a sent period, in hours. */
function periodHours(params: URLSearchParams): number {
  return (
    (Date.parse(params.get("until")!) - Date.parse(params.get("since")!)) /
    MS_PER_HOUR
  )
}

// The first bytes of a UTF-8 file that says so — what lets Excel read its Korean.
const UTF8_BOM = Buffer.from([0xef, 0xbb, 0xbf])
// An export's file name: lag-<what>_<since>_<until>.csv, each end in UTC to the second.
const EXPORT_FILE_NAME = /^lag-[a-z-]+_\d{8}T\d{6}Z_\d{8}T\d{6}Z\.csv$/

/** An RFC 4180 CSV as rows of fields: a quoted field may hold commas, doubled quotes and line
 * breaks. */
function parseCsv(text: string): string[][] {
  const rows: string[][] = []
  let row: string[] = []
  let field = ""
  let quoted = false
  for (let at = 0; at < text.length; at += 1) {
    const char = text[at]
    if (quoted) {
      if (char === '"' && text[at + 1] === '"') {
        field += '"'
        at += 1
      } else if (char === '"') quoted = false
      else field += char
    } else if (char === '"') quoted = true
    else if (char === ",") {
      row.push(field)
      field = ""
    } else if (char === "\r" && text[at + 1] === "\n") {
      row.push(field)
      rows.push(row)
      row = []
      field = ""
      at += 1
    } else field += char
  }
  if (field !== "" || row.length > 0) rows.push([...row, field])
  return rows
}

/** Presses the screen's CSV 내보내기 and reads the file the browser saved. */
async function exportCsv(page: Page) {
  const downloaded = page.waitForEvent("download")
  await page.getByRole("link", { name: "CSV 내보내기" }).click()
  const download = await downloaded
  const bytes = readFileSync(await download.path())
  return {
    name: download.suggestedFilename(),
    bom: bytes.subarray(0, UTF8_BOM.length).equals(UTF8_BOM),
    rows: parseCsv(bytes.subarray(UTF8_BOM.length).toString("utf-8")),
  }
}

/** A sent period end as it appears in an export's file name. */
function fileTime(iso: string): string {
  return iso.replace(/[-:]/g, "").replace(/\.\d{3}Z$/, "Z")
}

/** A summary row as its CSV line: a group without a name has an empty key. */
function summaryLine(row: UsageSummary["rows"][number]): string[] {
  return [
    row.key ?? "",
    row.requests,
    row.successes,
    row.total_tokens,
    row.unpriced_requests,
    row.unmeasured_requests,
  ].map(String)
}

/** A Date as an `<input type="datetime-local">` value, in local time — the browser and
 * this runner share the host's zone. */
function localInput(instant: Date): string {
  const pad = (value: number) => String(value).padStart(2, "0")
  return (
    `${instant.getFullYear()}-${pad(instant.getMonth() + 1)}-${pad(instant.getDate())}` +
    `T${pad(instant.getHours())}:${pad(instant.getMinutes())}`
  )
}

test("the audit screen opens on the last day, already searched: one search and one histogram read", async ({
  page,
  lane,
  traffic,
}) => {
  await signIn(page, lane, "alice", "#/audit")
  await expect(page.getByRole("heading", { name: "감사" })).toBeVisible()
  await expect(page.getByTestId("audit-row-count")).toHaveText(
    String(ROWS_LAST_DAY)
  )
  await expect(page.getByTestId("histogram-total")).toHaveText(
    String(ROWS_LAST_DAY)
  )
  // The period fields show what was searched: the preset, chosen.
  await expect(
    page.getByRole("button", { name: AUDIT_OPENING_PRESET })
  ).toHaveAttribute("aria-pressed", "true")
  // A preset is searched as it is picked: there is nothing to submit.
  await expect(page.getByRole("button", { name: "검색" })).toHaveCount(0)
  // Each read once: nothing sends the opening search a second time.
  await settle(page)
  const searches = sentTo(traffic, AUDIT_PATH)
  expect(searches).toHaveLength(1)
  expect(searches[0].get("since")).toMatch(/Z$/)
  expect(searches[0].get("until")).toMatch(/Z$/)
  expect(periodHours(searches[0])).toBe(AUDIT_OPENING_PERIOD_HOURS)
  const histograms = sentTo(traffic, AUDIT_HISTOGRAM_PATH)
  expect(histograms).toHaveLength(1)
  expect(histograms[0].get("since")).toBe(searches[0].get("since"))
  expect(histograms[0].get("until")).toBe(searches[0].get("until"))
})

test("a failed proxy outcome wears the warn badge; a success stays plain text", async ({
  page,
  lane,
}) => {
  await signIn(page, lane, "alice", "#/audit")
  await expect(page.getByTestId("audit-row-count")).toHaveText(
    String(ROWS_LAST_DAY)
  )
  const results = page.getByRole("region", { name: "감사 이벤트 표" })
  const failed = results.locator(`tr[data-entry-id="${FAILED_PROXY_ROW}"]`)
  const badge = failed.getByTestId("failed-outcome")
  await expect(badge).toHaveText(FAILED_PROXY_RESULT)
  await expect(badge).toHaveClass(/(^|\s)text-status-warn(\s|$)/)
  await expect(badge).not.toHaveClass(/destructive/)
  // Only that row: a success, and an admin event's outcome, stay plain text.
  await expect(results.getByTestId("failed-outcome")).toHaveCount(1)
  const succeeded = results.locator(
    `tr[data-entry-id="${SUCCEEDED_PROXY_ROW}"]`
  )
  await expect(succeeded.locator("td").last()).toHaveText(
    SUCCEEDED_PROXY_RESULT
  )
})

test("an incomplete period cannot be searched; a preset is searched at once, a typed period by 검색", async ({
  page,
  lane,
  traffic,
}) => {
  await signIn(page, lane, "alice", "#/audit")
  await expect(page.getByRole("heading", { name: "감사" })).toBeVisible()
  // The menu counts both lists even on a screen that shows neither.
  const menu = page.getByRole("navigation", { name: "주 메뉴" })
  await expect(menu.getByRole("link", { name: /^키/ })).toHaveAccessibleName(
    /^키\s*,\s*\d+\s*개$/
  )
  await expect(
    menu.getByRole("link", { name: /^콘솔 계정/ })
  ).toHaveAccessibleName(/^콘솔 계정\s*,\s*\d+\s*개$/)
  await expect(page.getByTestId("audit-row-count")).toHaveText(
    String(ROWS_LAST_DAY)
  )
  // Typed by hand, a period with one end missing sends nothing.
  const search = page.getByRole("button", { name: "검색" })
  await page.getByRole("button", { name: "직접 지정" }).click()
  await page.getByLabel("종료").fill("")
  await expect(search).toBeDisabled()
  const opened = sentTo(traffic, AUDIT_PATH).length
  await settle(page)
  expect(sentTo(traffic, AUDIT_PATH)).toHaveLength(opened)

  await page.getByRole("button", { name: "최근 7일" }).click()
  await expect(page.getByTestId("audit-row-count")).toHaveText(
    String(ROWS_LAST_WEEK)
  )
  await expect(search).toHaveCount(0)

  // A typed period that starts inside a six-hour bucket (03:30 of a week ago): from the
  // keyboard, its first column narrows to 03:30–06:00, whose hourly columns start at 03:00.
  // The column pressed is replaced, not kept — and focus moves to the first new one
  // instead of being lost with it.
  const since = new Date()
  since.setDate(since.getDate() - 7)
  since.setHours(TYPED_SINCE_HOUR, TYPED_SINCE_MINUTE, 0, 0)
  await page.getByRole("button", { name: "직접 지정" }).click()
  await page.getByLabel("시작").fill(localInput(since))
  await page
    .getByLabel("종료")
    .fill(localInput(new Date(Date.now() + MS_PER_HOUR)))
  // Until this period's histogram arrives, the last week's stays on screen as a placeholder
  // -- six-hour columns too, but disabled, so a column pressed then narrows nothing (#87).
  // Its read is answered, and its columns are no longer the placeholder's, before one is.
  const typedHistogram = page.waitForResponse((response) => {
    const url = new URL(response.url())
    return (
      url.pathname === AUDIT_HISTOGRAM_PATH &&
      url.searchParams.get("since") === since.toISOString()
    )
  })
  await search.click()
  const histogram = page.getByTestId("audit-histogram")
  const columns = histogram.locator("button[data-count]")
  expect((await typedHistogram).status()).toBe(200)
  await expect(columns.first()).not.toHaveAttribute("aria-disabled")
  await expect(histogram.getByRole("heading")).toContainText("6시간 단위")
  const earliest = Number(await columns.first().getAttribute("data-count"))
  await columns.first().focus()
  await page.keyboard.press("Enter")
  await expect(histogram.getByRole("heading")).toContainText("1시간 단위")
  await expect(columns).toHaveCount(SIX_HOURS - TYPED_SINCE_HOUR)
  await expect(page.getByTestId("audit-row-count")).toHaveText(String(earliest))
  await expect(columns.first()).toBeFocused()
})

test("the audit search filters by actor: alice's admin_ui events only", async ({
  page,
  lane,
  traffic,
}) => {
  await signIn(page, lane, "alice", "#/audit")
  await expect(page.getByTestId("audit-row-count")).toHaveText(
    String(ROWS_LAST_DAY)
  )
  const [opened] = sentTo(traffic, AUDIT_PATH)
  // On a search already on screen, each chip re-runs it over the same period (#94: the
  // screen opens searched, so there is no "before the first search" any more).
  await page.getByRole("button", { name: "행위자 종류 필터 추가" }).click()
  await page
    .getByRole("dialog", { name: "행위자 종류 필터" })
    .getByRole("button", { name: /admin_ui/ })
    .click()
  await page.getByRole("button", { name: "행위자 ID 필터 추가" }).click()
  await page.getByLabel("행위자 ID", { exact: true }).fill("alice")
  const byActor = page.waitForResponse((response) => {
    const url = new URL(response.url())
    return (
      url.pathname === AUDIT_PATH &&
      url.searchParams.get("actor_id") === "alice"
    )
  })
  await page.getByRole("button", { name: "적용" }).click()
  expect((await byActor).status()).toBe(200)
  await expect(page.getByTestId("audit-row-count")).toHaveText(
    String(SEED.aliceAdminEvents24h)
  )
  const sent = sentTo(traffic, AUDIT_PATH)
  for (const params of sent) {
    expect(params.get("since")).toBe(opened.get("since"))
    expect(params.get("until")).toBe(opened.get("until"))
  }
  const params = sent[sent.length - 1]
  expect(params.get("actor_kind")).toBe("admin_ui")
  expect(params.get("actor_id")).toBe("alice")
  // The results table — not the histogram's "표로 보기" table beside it.
  await expect(
    page.getByRole("region", { name: "감사 이벤트 표" }).locator("tbody")
  ).not.toContainText("bootstrap_admin_bearer")

  // A value in an event's drawer narrows the search to it; the drawer closes and focus
  // lands on the results line, since the row that opened it is searched away.
  const before = traffic.requests.length
  await page.locator('[data-row-trigger="s-issue-1"]').click()
  await page.getByRole("button", { name: "kid 이 값으로 필터" }).click()
  await expect(page.getByTestId("audit-row-count")).toHaveText(
    String(SEED.aliceAdminEventsOnKid24h)
  )
  await expect(
    page
      .getByRole("status")
      .filter({ has: page.getByTestId("audit-row-count") })
  ).toBeFocused()
  const filtered = traffic.requests
    .slice(before)
    .filter((request) => new URL(request.url).pathname === AUDIT_PATH)
  expect(filtered).toHaveLength(1)
  const filteredParams = new URL(filtered[0].url).searchParams
  expect(filteredParams.get("kid")).toBe(SEED.kid)
  expect(filteredParams.get("actor_kind")).toBe("admin_ui")
  expect(filteredParams.get("actor_id")).toBe("alice")
})

test("a request number finds the request's two events and no other's, by hand and from an event's detail", async ({
  page,
  lane,
  traffic,
}) => {
  const kid = uniqueName("numbered")
  const [wanted, other] = [uniqueName("request"), uniqueName("request")]
  psql(
    lane.pgContainer,
    proxyOutcomesSql(
      [wanted, other].map((id) => ({
        id,
        kid,
        owner: "numbered-owner",
        result: "success",
        agoMinutes: BEYOND_SPEC_PERIODS_MINUTES,
        tookSeconds: 2,
      }))
    ),
    PG_APP_ROLE
  )
  const filterBy = async (label: string, value: string) => {
    await page.getByRole("button", { name: `${label} 필터 추가` }).click()
    await page.getByLabel(label, { exact: true }).fill(value)
    await page.getByRole("button", { name: "적용" }).click()
  }
  const count = page.getByTestId("audit-row-count")
  const results = page.getByRole("status").filter({ has: count })
  const ids = () =>
    page
      .locator("tr[data-entry-id]")
      .evaluateAll((rows) =>
        rows.map((row) => row.getAttribute("data-entry-id"))
      )

  await signIn(page, lane, "alice", "#/audit")
  await expect(count).toHaveText(String(ROWS_LAST_DAY))
  // Not in the last day: the screen says what else the number may be.
  await filterBy("요청 번호", wanted)
  await expect(results).toHaveText(
    "0건 · 이 기간에 기록이 없는 요청 번호 · 방금 보낸 요청은 1분쯤 뒤에 나옴 · 오래된 요청이면 기간을 넓히세요"
  )
  await page.getByRole("button", { name: "최근 30일" }).click()
  await expect(results).toHaveText("2건")
  expect(await ids()).toEqual([wanted, attemptId(wanted)])
  await expect(page.getByTestId("histogram-total")).toHaveText("2")
  const file = await exportCsv(page)
  const id = file.rows[0].indexOf("stream_entry_id")
  expect(file.rows.slice(1).map((row) => row[id])).toEqual([
    wanted,
    attemptId(wanted),
  ])

  // From the other request's outcome, among all four events of the key.
  await page.getByRole("button", { name: "요청 번호 필터 제거" }).click()
  await filterBy("키", kid)
  await expect(results).toHaveText("4건")
  await page.locator(`[data-row-trigger="${other}"]`).click()
  await page
    .getByRole("button", { name: "correlation_id 이 값으로 필터" })
    .click()
  await expect(results).toHaveText("2건")
  await expect(results).toBeFocused()
  expect(await ids()).toEqual([other, attemptId(other)])
  const params = sentTo(traffic, AUDIT_PATH).at(-1)!
  expect(params.get("correlation_id")).toBe(other)
  expect(params.get("kid")).toBe(kid)
})

test("a model change, copied from the stream, is found by kind, action and actor, and says what changed", async ({
  page,
  lane,
  ledger,
}) => {
  const name = uniqueName("audited")
  const bob = await apiSignIn(lane, "bob")
  await apiPost<Model>(bob, MODELS_PATH, {
    name,
    provider: "alpha",
    provider_model: name,
  })
  const mark = await ledger.mark()
  await apiPost<Model>(bob, MODELS_STOP_PATH, { name })
  const [stopped] = await ledger.since(mark)
  // And one as a gateway that filled its empty table from LAG_MODELS writes it (app.py): the
  // lane's own has no such names.
  const filled = {
    id: `${stopped.id}-filled`,
    fields: {
      ...stopped.fields,
      action: "import",
      route: "LAG_MODELS",
      actor: JSON.stringify({ kind: "gateway_start", id: "LAG_MODELS" }),
    },
  }
  // Its counts are of the whole kind, so what an earlier run of it copied goes first.
  psql(
    lane.pgContainer,
    "delete from lag_audit.usage_events where event_kind = 'model_lifecycle';"
  )
  for (const event of [stopped, filled])
    psql(
      lane.pgContainer,
      modelEventSql(event, BEYOND_SPEC_PERIODS_MINUTES),
      PG_APP_ROLE
    )

  await signIn(page, lane, "alice", "#/audit")
  await page.getByRole("button", { name: "최근 30일" }).click()
  const choose = async (field: string, choice: string) => {
    await page
      .getByRole("button", { name: `${field} 필터 추가`, exact: true })
      .click()
    await page
      .getByRole("dialog", { name: `${field} 필터`, exact: true })
      .getByRole("button", { name: choice })
      .click()
  }
  await choose("종류", "모델 관리")
  await expect(page.getByTestId("audit-row-count")).toHaveText("2")
  await choose("동작", "모델 중지")
  const found = page.locator(`tr[data-entry-id="${stopped.id}"]`)
  await expect(page.getByTestId("audit-row-count")).toHaveText("1")
  await expect(found).toContainText("모델 관리")
  await expect(found).toContainText("모델 중지")
  await found.locator("[data-row-trigger]").click()
  const drawer = page.getByTestId("audit-drawer")
  // Its fields, each under the backend's own name.
  const field = (name: string) =>
    drawer.locator("dt", { hasText: new RegExp(`^${name}$`) }).locator("+ dd")
  await expect(field("model")).toHaveText(name)
  await expect(field("changes")).toHaveText('{"offered":[true,false]}')
  await expect(field("provider")).toHaveText("—")
  await page.keyboard.press("Escape")
  await expect(drawer).toBeHidden()

  await page.getByRole("button", { name: "동작 필터 제거" }).click()
  await choose("행위자 종류", "게이트웨이 시작")
  await expect(page.getByTestId("audit-row-count")).toHaveText("1")
  await expect(page.locator(`tr[data-entry-id="${filled.id}"]`)).toContainText(
    "모델 가져오기"
  )
})

test("the histogram adds up to the search, and a column narrows the search to its bucket", async ({
  page,
  lane,
  traffic,
}) => {
  // The screen opens on the last day, histogram and all.
  const histogramRead = page.waitForResponse(
    (response) => new URL(response.url()).pathname === AUDIT_HISTOGRAM_PATH
  )
  await signIn(page, lane, "alice", "#/audit")
  const drawn = (await (await histogramRead).json()) as AuditHistogram
  await expect(page.getByTestId("audit-row-count")).toHaveText(
    String(ROWS_LAST_DAY)
  )
  const histogram = page.getByTestId("audit-histogram")
  await expect(histogram.getByTestId("histogram-total")).toHaveText(
    String(ROWS_LAST_DAY)
  )
  const sent = traffic
    .apiRequests()
    .filter((request) => new URL(request.url).pathname === AUDIT_HISTOGRAM_PATH)
  expect(sent).toHaveLength(1)
  const params = new URL(sent[0].url).searchParams
  expect(params.get("bucket")).toBe("hour")
  // The browser's own zone, by its IANA name.
  expect(params.get("tz")).toBe(
    ianaTimeZone(
      await page.evaluate(
        () => Intl.DateTimeFormat().resolvedOptions().timeZone
      )
    )
  )

  // The fullest column, pressed from the keyboard, narrows the search — and the
  // histogram — to its hour: the search sent is exactly that hour, clipped to the period.
  const columns = histogram.locator("button[data-count]")
  const counts = await columns.evaluateAll((elements) =>
    elements.map((element) => Number(element.getAttribute("data-count")))
  )
  expect(counts.reduce((sum, count) => sum + count, 0)).toBe(ROWS_LAST_DAY)
  expect(counts).toEqual(drawn.points.map((point) => point.count))
  const fullest = counts.indexOf(Math.max(...counts))
  const start = Date.parse(drawn.points[fullest].start)
  const expectedSince = Math.max(start, Date.parse(params.get("since")!))
  const expectedUntil = Math.min(
    start + MS_PER_HOUR,
    Date.parse(params.get("until")!)
  )
  const narrowedSearch = page.waitForRequest(
    (request) => new URL(request.url()).pathname === AUDIT_PATH
  )
  await columns.nth(fullest).focus()
  await page.keyboard.press("Enter")
  const narrowed = new URL((await narrowedSearch).url()).searchParams
  expect(Date.parse(narrowed.get("since")!)).toBe(expectedSince)
  expect(Date.parse(narrowed.get("until")!)).toBe(expectedUntil)
  await expect(page.getByTestId("audit-row-count")).toHaveText(
    String(counts[fullest])
  )
  await expect(histogram.getByTestId("histogram-total")).toHaveText(
    String(counts[fullest])
  )
  // One column now, and focus is back on it rather than lost with the old ones.
  await expect(columns).toHaveCount(1)
  await expect(columns.first()).toBeFocused()
})

test("the usage screen opens on the last week, already read: one summary and one read per chart", async ({
  page,
  lane,
  traffic,
}) => {
  await signIn(page, lane, "alice", "#/usage")
  await expect(page.getByTestId("usage-row-count")).toHaveText(
    String(KIDS_LAST_WEEK)
  )
  await expect(page.getByTestId("key-trend-legend")).toBeVisible()
  // The period fields show what was read: the preset, chosen.
  await expect(
    page.getByRole("button", { name: USAGE_OPENING_PRESET })
  ).toHaveAttribute("aria-pressed", "true")
  // A preset is read as it is picked: there is nothing to submit.
  await expect(page.getByRole("button", { name: "집계" })).toHaveCount(0)
  // Each read once, and the two chart reads stay inside the backend's slots.
  await settle(page)
  const summaries = sentTo(traffic, USAGE_SUMMARY_PATH)
  expect(summaries).toHaveLength(1)
  expect(summaries[0].get("by")).toBe("kid")
  expect(periodHours(summaries[0])).toBe(USAGE_OPENING_PERIOD_HOURS)
  const trends = sentTo(traffic, USAGE_TIMESERIES_PATH)
  expect(trends.filter((params) => !params.has("group_by"))).toHaveLength(1)
  expect(
    trends.filter((params) => params.get("group_by") === "kid")
  ).toHaveLength(1)
  expect(trends).toHaveLength(2)
  for (const params of trends) {
    expect(params.get("since")).toBe(summaries[0].get("since"))
    expect(params.get("until")).toBe(summaries[0].get("until"))
  }
})

test("usage per owner over the period, from the seeded proxy outcomes", async ({
  page,
  lane,
  traffic,
}) => {
  await signIn(page, lane, "alice", "#/usage")
  // The screen opens on the last week, read (#94); what follows is judged by the reads sent
  // after that.
  await expect(page.getByTestId("usage-row-count")).toHaveText(
    String(KIDS_LAST_WEEK)
  )
  await expect(page.getByTestId("key-trend-legend")).toBeVisible()
  await settle(page)
  const opened = Date.now()
  // Each choice is read as it is picked: the grouping over the week on screen, then the day.
  await page.getByRole("radio", { name: "소유자별" }).check()
  await expect(page.locator(`tr[data-usage-key="${SEED.owner}"]`)).toBeVisible()
  await page.getByRole("button", { name: "최근 1일" }).click()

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
  const sent = sentTo(traffic, USAGE_SUMMARY_PATH, opened)
  expect(sent.map((params) => params.get("by"))).toEqual(["owner", "owner"])
  expect(sent.map(periodHours)).toEqual([
    USAGE_OPENING_PERIOD_HOURS,
    HOURS_LAST_DAY,
  ])

  // A success rate under the threshold is named, not only coloured.
  await expect(
    page.locator(`tr[data-usage-key="${SEED.owner}"] [data-low-success]`)
  ).toContainText("낮음")
  await expect(
    page.locator(`tr[data-usage-key="${SEED.otherOwner}"] [data-low-success]`)
  ).toHaveCount(0)

  // The trend's hourly buckets add up to the same outcomes. One read of each chart, for the
  // day: the grouping of the rows is no part of what the charts ask.
  await expect(page.getByTestId("trend-requests-total")).toHaveText(
    String(SEED.requests24h[SEED.owner] + SEED.requests24h[SEED.otherOwner])
  )
  const trends = traffic
    .apiRequests(opened)
    .filter(
      (request) => new URL(request.url).pathname === USAGE_TIMESERIES_PATH
    )
    .map((request) => new URL(request.url).searchParams)
  const totals = trends.filter((params) => !params.has("group_by"))
  expect(totals).toHaveLength(1)
  expect(totals[0].get("bucket")).toBe("hour")

  // The per-key trend: the kids by requests over the period, in order, each in the legend.
  const perKey = trends.filter((params) => params.get("group_by") === "kid")
  expect(perKey).toHaveLength(1)
  expect(perKey[0].get("top")).toBe(String(KEY_TREND_TOP))
  expect(perKey[0].get("bucket")).toBe("hour")
  await expect(
    page.getByTestId("key-trend-legend").locator("[data-series-key]")
  ).toHaveText([SEED.kid, SEED.otherKid])
})

test("CSV 내보내기 downloads the audit search on screen: every row and column, not a period only typed", async ({
  page,
  lane,
  traffic,
}) => {
  const opened = page.waitForResponse(
    (response) => new URL(response.url()).pathname === AUDIT_PATH
  )
  await signIn(page, lane, "alice", "#/audit")
  const shown = (await (await opened).json()) as AuditPage
  await expect(page.getByTestId("audit-row-count")).toHaveText(
    String(ROWS_LAST_DAY)
  )
  const [searched] = sentTo(traffic, AUDIT_PATH)
  // Drawn as the outline button beside it, border and all.
  const link = page.getByRole("link", { name: "CSV 내보내기" })
  const refresh = page.getByRole("button", { name: "새로고침" })
  await expect(refresh).toBeEnabled()
  for (const property of ["border-top-color", "background-color", "height"]) {
    const style = (element: Element, name: string) =>
      getComputedStyle(element).getPropertyValue(name)
    expect(await link.evaluate(style, property), property).toBe(
      await refresh.evaluate(style, property)
    )
  }

  let file = await exportCsv(page)
  expect(file.bom).toBe(true)
  expect(file.name).toMatch(EXPORT_FILE_NAME)
  expect(file.name).toBe(
    `lag-audit_${fileTime(searched.get("since")!)}_${fileTime(searched.get("until")!)}.csv`
  )
  // The API's own field names, then the rows the screen shows, in its order.
  expect(file.rows[0]).toEqual(Object.keys(shown.events[0]))
  const id = file.rows[0].indexOf("stream_entry_id")
  expect(file.rows.slice(1).map((row) => row[id])).toEqual(
    shown.events.map((event) => event.stream_entry_id)
  )

  // A period typed but not searched is not what the file holds; searched, it is.
  await page.getByRole("button", { name: "직접 지정" }).click()
  await page
    .getByLabel("시작")
    .fill(
      localInput(
        new Date(Date.now() - USAGE_OPENING_PERIOD_HOURS * MS_PER_HOUR)
      )
    )
  file = await exportCsv(page)
  expect(file.rows).toHaveLength(1 + ROWS_LAST_DAY)
  await page.getByRole("button", { name: "검색" }).click()
  await expect(page.getByTestId("audit-row-count")).toHaveText(
    String(ROWS_LAST_WEEK)
  )
  file = await exportCsv(page)
  expect(file.rows).toHaveLength(1 + ROWS_LAST_WEEK)

  // A filter applied: its rows only.
  await page.getByRole("button", { name: "행위자 ID 필터 추가" }).click()
  await page.getByLabel("행위자 ID", { exact: true }).fill("alice")
  await page.getByRole("button", { name: "적용" }).click()
  await expect(page.getByTestId("audit-row-count")).toHaveText(
    String(SEED.aliceAdminEvents24h)
  )
  file = await exportCsv(page)
  const actor = file.rows[0].indexOf("actor")
  expect(file.rows).toHaveLength(1 + SEED.aliceAdminEvents24h)
  for (const row of file.rows.slice(1)) {
    expect(JSON.parse(row[actor])).toEqual({ kind: "admin_ui", id: "alice" })
  }
})

test("CSV 내보내기 downloads the usage summary on screen: every row, by the grouping on screen", async ({
  page,
  lane,
}) => {
  const opened = page.waitForResponse(
    (response) => new URL(response.url()).pathname === USAGE_SUMMARY_PATH
  )
  await signIn(page, lane, "alice", "#/usage")
  const byKid = (await (await opened).json()) as UsageSummary
  await expect(page.getByTestId("usage-row-count")).toHaveText(
    String(KIDS_LAST_WEEK)
  )

  let file = await exportCsv(page)
  expect(file.bom).toBe(true)
  expect(file.name).toMatch(EXPORT_FILE_NAME)
  expect(file.name).toMatch(/^lag-usage-by-kid_/)
  // Without a price there is no currency, and so no column of amounts.
  expect(file.rows).toEqual([
    [
      "key",
      "requests",
      "successes",
      "total_tokens",
      "unpriced_requests",
      "unmeasured_requests",
    ],
    ...byKid.rows.map(summaryLine),
  ])

  // The seeded requests name a team, and no project or model.
  for (const [choice, by, keys] of [
    ["소유자별", "owner", [SEED.owner, SEED.otherOwner]],
    ["팀별", "team", ["seed-team"]],
    ["프로젝트별", "project", [""]],
    ["모델별", "model", [""]],
  ] as const) {
    const read = page.waitForResponse((response) => {
      const url = new URL(response.url())
      return (
        url.pathname === USAGE_SUMMARY_PATH && url.searchParams.get("by") === by
      )
    })
    await page.getByRole("radio", { name: choice }).check()
    const summary = (await (await read).json()) as UsageSummary
    file = await exportCsv(page)
    expect(file.name).toMatch(new RegExp(`^lag-usage-by-${by}_`))
    expect(file.rows.slice(1)).toEqual(summary.rows.map(summaryLine))
    expect(file.rows.slice(1).map((row) => row[0])).toEqual(keys)
  }
})
