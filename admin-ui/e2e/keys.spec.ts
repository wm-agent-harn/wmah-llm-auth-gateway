import type { Page } from "@playwright/test"

import { KEYS_PATH, REISSUE_GRACE_HOURS } from "../src/lib/constants.ts"
import type { IssuedKey, Key, ReissuedKey } from "../src/lib/api-types.ts"
import {
  apiPost,
  apiSignIn,
  expect,
  expectAdminEvent,
  hold,
  settle,
  signIn,
  test,
  traces,
  uniqueName,
} from "./fixtures.ts"
import { psql } from "./infra.ts"
import { PG_APP_ROLE, type LaneState } from "./lane.ts"
import { proxyOutcomesSql } from "./seed.ts"

test.use({ permissions: ["clipboard-read", "clipboard-write"] })

const MINUTES_PER_DAY = 24 * 60
const MS_PER_HOUR = 3_600_000
const MS_PER_DAY = 24 * MS_PER_HOUR
// The used key's one served call, and the refused calls that named a kid (seed.ts: both older
// than any period another spec reads). 20 days is "2주 전" whole; 9 days would read "1주 전".
const USED_DAYS_AGO = 20
const REFUSED_DAYS_AGO = 9
// The line under the key table that states 마지막 사용's two limits, word for word: 기록 없음 is
// not "never used", which an operator about to revoke a key has to know.
const LAST_USED_LIMITS =
  "마지막 사용: 수 분 지연 · 감사 DB 도입 전 사용은 기록 없음"
// The line over the key table when last use could not be read, and the audit screen's notice
// for the same database, word for word: neither says only that it was unreachable.
const LAST_USED_UNAVAILABLE =
  "마지막 사용 조회 실패(감사 DB) · 키 목록은 정상 · 원인은 관리 앱 로그"
const AUDIT_UNREADABLE_TITLE = "감사 DB 를 읽을 수 없습니다"
const AUDIT_UNREADABLE_DETAIL =
  "DB 연결, 읽기 권한, 테이블을 확인하세요. 원인은 관리 앱 로그에 있습니다."
// The table the app's audit reads select from (wmah-data V003).
const AUDIT_TABLE = "lag_audit.usage_events"
// The desktop width the header is checked at: the actions sit at the right of the title.
const HEADER_VIEWPORT = { width: 1280, height: 800 }

// Base UI's toast viewport: the one live region every action result is announced in.
const ANNOUNCEMENTS = { name: "Notifications" } as const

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
  // The warning sits right under the value it is about.
  await expect(
    issueDialog
      .getByTestId("one-time-value")
      .locator("xpath=following-sibling::*[1]")
  ).toHaveAttribute("data-testid", "one-time-warning")
  // The result is announced by kid — never by the raw key.
  const announced = page.getByRole("region", ANNOUNCEMENTS)
  await expect(announced).toContainText(`${issued.kid} 발급됨`)
  await expect(announced).not.toContainText(issued.secret)
  await issueDialog.getByRole("button", { name: "복사" }).click()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
    issued.secret
  )
  await expect(
    issueDialog.getByRole("button", { name: "복사됨", exact: true })
  ).toBeVisible()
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

  // --- reissue, the lifetime carried over: from the key's drawer ---
  mark = await ledger.mark()
  await page.getByRole("button", { name: `${issued.kid} 상세` }).click()
  const drawer = page.getByTestId("key-drawer")
  await expect(
    drawer.getByRole("heading", { name: issued.kid, exact: true })
  ).toBeVisible()
  await drawer.getByRole("button", { name: `${issued.kid} 재발급` }).click()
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
  await expect(announced).toContainText(
    `${issued.kid} 재발급됨 · 새 키 ${reissued.kid}`
  )
  await expect(announced).not.toContainText(reissued.secret)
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
  await expect(reissueDialog).toBeHidden()
  await expect(firstRow).toHaveAttribute("data-status", "superseded")
  const secondRow = page.locator(`tr[data-kid="${reissued.kid}"]`)
  await expect(secondRow).toHaveAttribute("data-status", "active")
  await expect(secondRow).toContainText("90일")
  // The drawer stays on the replaced key, and its lineage leads to the new one.
  await expect(
    drawer.getByRole("button", { name: `${issued.kid} 재발급` })
  ).toHaveCount(0)
  await drawer.getByRole("button", { name: `${reissued.kid} 상세` }).click()
  await expect(
    drawer.getByRole("heading", { name: reissued.kid, exact: true })
  ).toBeVisible()

  // --- revoke, only after the confirmation, with the list showing active keys only ---
  // The revoked key then leaves the list; the drawer still shows what the revoke made of
  // it, not the active copy it was opened with.
  await drawer.getByRole("button", { name: "닫기", exact: true }).click()
  await expect(drawer).toBeHidden()
  await page.getByRole("button", { name: "상태 필터 추가" }).click()
  await page
    .getByRole("dialog", { name: "상태 필터" })
    .getByRole("button", { name: /^활성/ })
    .click()
  await expect(firstRow).toHaveCount(0)
  await page.getByRole("button", { name: `${reissued.kid} 상세` }).click()
  await expect(
    drawer.getByRole("heading", { name: reissued.kid, exact: true })
  ).toBeVisible()

  mark = await ledger.mark()
  await drawer.getByRole("button", { name: `${reissued.kid} 폐기` }).click()
  const confirm = page.getByRole("alertdialog", { name: "키 폐기" })
  await expect(confirm).toContainText(reissued.kid)
  await confirm.getByRole("button", { name: "유지", exact: true }).click()
  await settle(page)
  expect(await ledger.since(mark)).toEqual([])

  await drawer.getByRole("button", { name: `${reissued.kid} 폐기` }).click()
  await confirm.getByRole("button", { name: "키 폐기", exact: true }).click()
  await expect(confirm).toBeHidden()
  await expect(secondRow).toHaveCount(0)
  const drawerStatus = drawer.locator("[data-status-badge]")
  await expect(drawerStatus).toHaveAttribute("data-status-badge", "revoked")
  await expect(drawerStatus).toHaveText("폐기됨")
  await expect(
    drawer.getByRole("button", { name: `${reissued.kid} 재발급` })
  ).toHaveCount(0)
  await expect(
    drawer.getByRole("button", { name: `${reissued.kid} 폐기` })
  ).toHaveCount(0)
  // Without the filter, the list shows it revoked as well.
  await drawer.getByRole("button", { name: "닫기", exact: true }).click()
  await expect(drawer).toBeHidden()
  await page.getByRole("button", { name: "상태 필터 제거" }).click()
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

// --- a reissue that keeps the old key for a while (#130) ---

/** What the lane's gateway answers a caller holding this key. */
async function callWith(lane: LaneState, key: IssuedKey): Promise<number> {
  const response = await fetch(`${lane.gatewayUrl}/v1/models`, {
    headers: { authorization: `Bearer ${key.secret}` },
  })
  return response.status
}

/** The key's drawer, opened from its row; one that is open is closed first. */
async function openDrawer(page: Page, kid: string) {
  const drawer = page.getByTestId("key-drawer")
  if (await drawer.isVisible()) {
    await drawer.getByRole("button", { name: "닫기", exact: true }).click()
    await expect(drawer).toBeHidden()
  }
  await page.getByRole("button", { name: `${kid} 상세` }).click()
  await expect(
    drawer.getByRole("heading", { name: kid, exact: true })
  ).toBeVisible()
  return drawer
}

/** The reissue dialog of this key, and its choice to keep the old one. */
async function openReissue(page: Page, kid: string) {
  const drawer = await openDrawer(page, kid)
  await drawer.getByRole("button", { name: `${kid} 재발급` }).click()
  const dialog = page.getByRole("dialog", { name: "키 재발급" })
  const keep = dialog.getByRole("checkbox", {
    name: `기존 키를 ${REISSUE_GRACE_HOURS}시간 더 유지`,
  })
  await expect(dialog).toBeVisible()
  return { dialog, keep }
}

/** What the revoke dialog of this key says; the key is kept. */
async function revokeWarning(page: Page, kid: string): Promise<string> {
  const drawer = await openDrawer(page, kid)
  await drawer.getByRole("button", { name: `${kid} 폐기` }).click()
  const confirm = page.getByRole("alertdialog", { name: "키 폐기" })
  await expect(confirm).toContainText(kid)
  const said = (await confirm.textContent()) ?? ""
  await confirm.getByRole("button", { name: "유지", exact: true }).click()
  await expect(confirm).toBeHidden()
  return said
}

for (const kept of [false, true]) {
  test(`a reissue, the old key ${kept ? "kept: both keys work until its time comes" : "not kept: only the new key works"}`, async ({
    page,
    lane,
    ledger,
  }) => {
    const api = await apiSignIn(lane, "bob")
    const old = await apiPost<IssuedKey>(api, KEYS_PATH, {
      owner: uniqueName("grace"),
      team: "e2e-team",
    })
    expect(await callWith(lane, old)).toBe(200)
    await signIn(page, lane, "alice", "#/keys")

    // Off to begin with, and off again once a dialog it was set in is closed.
    const { dialog, keep } = await openReissue(page, old.kid)
    await expect(keep).not.toBeChecked()
    await expect(dialog).toContainText("기존 키는 즉시 차단됩니다.")
    await expect(dialog).toContainText("키가 유출됐다면 고르지 마세요.")
    await keep.check()
    await expect(dialog).toContainText(
      `기존 키는 ${REISSUE_GRACE_HOURS}시간 뒤에 차단됩니다. 만료가 먼저면 그때 차단됩니다.`
    )
    await dialog.getByRole("button", { name: "취소" }).click()
    await expect(dialog).toBeHidden()
    // From the same drawer: closing that as well would take the choice with it.
    await page
      .getByTestId("key-drawer")
      .getByRole("button", { name: `${old.kid} 재발급` })
      .click()
    await expect(dialog).toBeVisible()
    await expect(keep).not.toBeChecked()

    if (kept) await keep.check()
    const answer = page.waitForResponse((response) =>
      response.url().endsWith(`/${old.kid}/reissue`)
    )
    await dialog.getByRole("button", { name: "재발급", exact: true }).click()
    const fresh = (await (await answer).json()) as ReissuedKey
    await expect(dialog.getByTestId("one-time-value")).toHaveText(fresh.secret)
    const blocked = dialog.getByText("그 전에 새 키로 바꾸세요.")
    await expect(blocked).toHaveCount(kept ? 1 : 0)
    expect(await callWith(lane, old)).toBe(kept ? 200 : 401)
    expect(await callWith(lane, fresh)).toBe(200)
    await dialog.getByRole("button", { name: "닫기", exact: true }).click()
    await expect(dialog).toBeHidden()

    const row = page.locator(`tr[data-kid="${old.kid}"]`)
    const badge = row.locator("[data-status-badge]")
    const note = row.getByTestId("key-end-note")
    if (kept) {
      await expect(badge).toHaveText("교체 유예")
      await expect(note).toHaveText(/^\d{2}:\d{2}에 막힘$/)
      await expect(row).not.toHaveAttribute("data-expiring", /.*/)

      await ledger.expireKey(old.kid)
      expect(await callWith(lane, old)).toBe(401)
      expect(await callWith(lane, fresh)).toBe(200)
      await page.reload()
      await expect(badge).toHaveText("만료됨")
      await expect(note).toHaveText("교체 유예 끝남")
    } else {
      await expect(badge).toHaveText("교체됨")
    }
  })
}

test("while a replaced key still works: a reissue is refused with both ways on, and each key's revoke dialog names the other", async ({
  page,
  lane,
}) => {
  const api = await apiSignIn(lane, "bob")
  const scope = { owner: uniqueName("grace"), team: "e2e-team" }
  const old = await apiPost<IssuedKey>(api, KEYS_PATH, scope)
  await signIn(page, lane, "alice", "#/keys")
  const { dialog, keep } = await openReissue(page, old.kid)
  await keep.check()
  const answer = page.waitForResponse((response) =>
    response.url().endsWith(`/${old.kid}/reissue`)
  )
  await dialog.getByRole("button", { name: "재발급", exact: true }).click()
  const fresh = (await (await answer).json()) as ReissuedKey
  await dialog.getByRole("button", { name: "닫기", exact: true }).click()
  await expect(dialog).toBeHidden()

  // Closed after a success, with the choice made: the next key's dialog does not have it. The
  // lineage leads there in the same drawer: closing that would take the choice with it.
  const drawer = page.getByTestId("key-drawer")
  await drawer.getByRole("button", { name: `${fresh.kid} 상세` }).click()
  await drawer.getByRole("button", { name: `${fresh.kid} 재발급` }).click()
  await expect(dialog).toBeVisible()
  await expect(keep).not.toBeChecked()
  await dialog.getByRole("button", { name: "재발급", exact: true }).click()
  const refusal = dialog.locator(
    '[role="alert"][data-error-code="previous_key_still_valid"]'
  )
  await expect(refusal).toContainText("교체 유예 중에는 재발급할 수 없습니다")
  await expect(refusal).toContainText(
    new RegExp(
      `기존 키 ${old.kid}가 \\d{4}\\. \\d{2}\\. \\d{2}\\. \\d{2}:\\d{2}:\\d{2}까지 동작합니다\\.`
    )
  )
  await expect(refusal).toContainText(
    "서비스가 아직 기존 키를 쓰면 새 키를 폐기하고 새로 발급하세요(기간과 라벨은 다시 입력)."
  )
  await expect(refusal).toContainText(
    "기존 키를 폐기하면 재발급할 수 있지만, 그 키를 쓰는 서비스는 바로 끊깁니다."
  )
  await dialog.getByRole("button", { name: "취소" }).click()
  await expect(dialog).toBeHidden()

  // The new key revoked and a third one issued: the old key's lineage still names the revoked
  // one, and it is the third that works beside it.
  await apiPost<Key>(api, `${KEYS_PATH}/${fresh.kid}/revoke`)
  await page.reload()
  const row = page.locator(`tr[data-kid="${old.kid}"]`)
  await expect(row).toHaveAttribute("data-expiring", "true")
  expect(await revokeWarning(page, old.kid)).toContain(
    "같은 범위에 동작하는 다른 키가 없습니다."
  )
  const third = await apiPost<IssuedKey>(api, KEYS_PATH, scope)
  await page.reload()
  await expect(row.locator("[data-status-badge]")).toHaveText("교체 유예")
  expect(await revokeWarning(page, old.kid)).toContain(
    `같은 범위의 키 ${third.kid}는`
  )
  expect(await revokeWarning(page, third.kid)).toContain(
    `같은 범위의 키 ${old.kid}는`
  )
})

test("the new key revoked and the list not read again: the old key's revoke dialog does not say the new one works", async ({
  page,
  lane,
}) => {
  const api = await apiSignIn(lane, "bob")
  const old = await apiPost<IssuedKey>(api, KEYS_PATH, {
    owner: uniqueName("grace"),
    team: "e2e-team",
  })
  const fresh = await apiPost<ReissuedKey>(
    api,
    `${KEYS_PATH}/${old.kid}/reissue`,
    { keep_old_key: true }
  )
  await signIn(page, lane, "alice", "#/keys")
  const drawer = await openDrawer(page, fresh.kid)
  await page.route(
    (url) => url.pathname === KEYS_PATH,
    (route) =>
      route.fulfill({ status: 503, json: { error: "redis_unavailable" } })
  )
  await drawer.getByRole("button", { name: `${fresh.kid} 폐기` }).click()
  const confirm = page.getByRole("alertdialog", { name: "키 폐기" })
  await confirm.getByRole("button", { name: "키 폐기", exact: true }).click()
  await expect(confirm).toBeHidden()
  await expect(
    page.locator('[role="alert"][data-error-code="redis_unavailable"]')
  ).not.toHaveCount(0)
  const badge = drawer.locator("[data-status-badge]")
  await expect(badge).toHaveText("폐기됨")

  // By the lineage: the table is not shown while its list cannot be read.
  await drawer.getByRole("button", { name: `${old.kid} 상세` }).click()
  await expect(badge).toHaveText("만료 임박")
  await drawer.getByRole("button", { name: `${old.kid} 폐기` }).click()
  await expect(confirm).toContainText(
    "같은 범위에 동작하는 다른 키가 없습니다."
  )
  await expect(confirm).not.toContainText("계속 동작합니다")
})

test("a reissue refused because another operator was first: the list is read again and holds the new key", async ({
  page,
  lane,
}) => {
  const api = await apiSignIn(lane, "bob")
  const old = await apiPost<IssuedKey>(api, KEYS_PATH, {
    owner: uniqueName("grace"),
    team: "e2e-team",
  })
  await signIn(page, lane, "alice", "#/keys")
  const { dialog } = await openReissue(page, old.kid)
  const fresh = await apiPost<ReissuedKey>(
    api,
    `${KEYS_PATH}/${old.kid}/reissue`,
    { keep_old_key: true }
  )
  await dialog.getByRole("button", { name: "재발급", exact: true }).click()
  await expect(
    dialog.locator('[data-error-code="previous_key_still_valid"]')
  ).toBeVisible()
  await expect(page.locator(`tr[data-kid="${fresh.kid}"]`)).toHaveCount(1)
  await expect(
    page.locator(`tr[data-kid="${old.kid}"] [data-status-badge]`)
  ).toHaveText("교체 유예")
})

test("a key issued in the new one's place and the list not read again: the old key's revoke dialog names it", async ({
  page,
  lane,
}) => {
  const api = await apiSignIn(lane, "bob")
  const scope = { owner: uniqueName("grace"), team: "e2e-team" }
  const old = await apiPost<IssuedKey>(api, KEYS_PATH, scope)
  const fresh = await apiPost<ReissuedKey>(
    api,
    `${KEYS_PATH}/${old.kid}/reissue`,
    { keep_old_key: true }
  )
  await apiPost<Key>(api, `${KEYS_PATH}/${fresh.kid}/revoke`)
  await signIn(page, lane, "alice", "#/keys")
  const badge = page.locator(`tr[data-kid="${old.kid}"] [data-status-badge]`)
  await expect(badge).toHaveText("만료 임박")

  await page.getByRole("button", { name: "키 발급" }).click()
  const dialog = page.getByRole("dialog", { name: "키 발급" })
  await dialog.getByLabel("owner").fill(scope.owner)
  await dialog.getByLabel("team").fill(scope.team)
  const reread = await hold(page, "GET", KEYS_PATH)
  const answer = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === KEYS_PATH &&
      response.request().method() === "POST"
  )
  await dialog.getByRole("button", { name: "발급", exact: true }).click()
  const third = (await (await answer).json()) as IssuedKey
  await dialog.getByRole("button", { name: "닫기", exact: true }).click()
  await expect(dialog).toBeHidden()
  await expect.poll(reread.count).toBeGreaterThan(0)

  await expect(badge).toHaveText("교체 유예")
  expect(await revokeWarning(page, old.kid)).toContain(
    `같은 범위의 키 ${third.kid}는`
  )
  reread.release()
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
  await expect(soonRow.getByTestId("expiring-badge")).toHaveText("만료 임박")
  await expect(soonRow.getByTestId("key-end-note")).toHaveText("3일 남음")
  await expect(laterRow).toHaveAttribute("data-status", "active")
  await expect(laterRow.getByTestId("key-end-note")).toHaveText("30일 남음")
  await expect(laterRow).not.toHaveAttribute("data-expiring", /.*/)
  await expect(laterRow.getByTestId("expiring-badge")).toHaveCount(0)
})

test("the key list shows when each key last served a call: how long ago, or 기록 없음", async ({
  page,
  lane,
}) => {
  const api = await apiSignIn(lane, "bob")
  const used = await apiPost<IssuedKey>(api, KEYS_PATH, {
    owner: uniqueName("used"),
    team: "e2e-team",
  })
  const unused = await apiPost<IssuedKey>(api, KEYS_PATH, {
    owner: uniqueName("unused"),
    team: "e2e-team",
  })
  psql(
    lane.pgContainer,
    proxyOutcomesSql([
      {
        id: `last-used-${used.kid}`,
        kid: used.kid,
        owner: used.owner,
        result: "success",
        agoMinutes: USED_DAYS_AGO * MINUTES_PER_DAY,
      },
      // A refused request names a kid without owning it: newer, and no use of either key.
      ...[used, unused].map((key) => ({
        id: `refused-${key.kid}`,
        kid: key.kid,
        owner: key.owner,
        result: "auth_failure",
        agoMinutes: REFUSED_DAYS_AGO * MINUTES_PER_DAY,
      })),
    ]),
    PG_APP_ROLE
  )

  await signIn(page, lane, "alice", "#/keys")
  await expect(
    page.getByRole("columnheader", { name: "마지막 사용" })
  ).toBeVisible()
  const usedCell = page
    .locator(`tr[data-kid="${used.kid}"]`)
    .getByTestId("key-last-used")
  await expect(usedCell.locator("time")).toHaveText("2주 전")
  // The time itself, under it: the seeded call's, give or take the lane's clock.
  const at = Date.parse(
    (await usedCell.locator("time").getAttribute("datetime"))!
  )
  expect(Math.abs(Date.now() - at - USED_DAYS_AGO * MS_PER_DAY)).toBeLessThan(
    MS_PER_HOUR
  )
  await expect(usedCell).toContainText(
    /\d{4}\. \d{2}\. \d{2}\. \d{2}:\d{2}:\d{2}/
  )
  await expect(
    page.locator(`tr[data-kid="${unused.kid}"]`).getByTestId("key-last-used")
  ).toHaveText("기록 없음")
  await expect(page.getByTestId("last-used-unavailable")).toHaveCount(0)
  // The two limits, said once, in one muted line under the table.
  const limits = page.getByTestId("last-used-limits")
  await expect(limits).toHaveText(LAST_USED_LIMITS)
  await expect(page.getByText(LAST_USED_LIMITS)).toHaveCount(1)
  const table = (await page
    .getByRole("region", { name: "키 표" })
    .boundingBox())!
  expect((await limits.boundingBox())!.y).toBeGreaterThanOrEqual(
    table.y + table.height
  )
})

test("an audit database the app reaches but may not read: the key list without last use, the audit screen's 503, each said as more than unreachable", async ({
  page,
  lane,
}) => {
  const api = await apiSignIn(lane, "bob")
  const key = await apiPost<IssuedKey>(api, KEYS_PATH, {
    owner: uniqueName("unreadable"),
    team: "e2e-team",
  })
  // The app's role owns the table (infra.ts), so this is the one privilege between it and a
  // 42501 — given back below whatever the test does, for the specs after this one.
  psql(lane.pgContainer, `revoke select on ${AUDIT_TABLE} from ${PG_APP_ROLE};`)
  try {
    await signIn(page, lane, "alice", "#/keys")
    await expect(
      page.locator(`tr[data-kid="${key.kid}"]`).getByTestId("key-last-used")
    ).toHaveText("읽지 못함")
    await expect(page.getByTestId("last-used-unavailable")).toHaveText(
      LAST_USED_UNAVAILABLE
    )

    await page.goto(`${lane.url}/#/audit`)
    const refused = page.locator(
      '[role="alert"][data-error-code="audit_database_unavailable"]'
    )
    // Both reads the screen makes on opening, the search and the histogram, answered:
    // each a 503, so the loop sees both and the no-500 check below means something.
    await expect(refused).toHaveCount(2)
    for (const alert of await refused.all()) {
      await expect(alert).toContainText(AUDIT_UNREADABLE_TITLE)
      await expect(alert).toContainText(AUDIT_UNREADABLE_DETAIL)
    }
    await expect(
      page.locator('[role="alert"][data-error-kind="server"]')
    ).toHaveCount(0)
  } finally {
    psql(lane.pgContainer, `grant select on ${AUDIT_TABLE} to ${PG_APP_ROLE};`)
  }
})

test("the key screen's header keeps 새로고침 and 키 발급 on the title's row at 1280px", async ({
  page,
  lane,
}) => {
  await page.setViewportSize(HEADER_VIEWPORT)
  await signIn(page, lane, "alice", "#/keys")
  const title = page.getByRole("heading", { name: "키", exact: true })
  await expect(title).toBeVisible()
  const titleBox = (await title.boundingBox())!
  for (const name of ["새로고침", "키 발급"]) {
    const action = page.getByRole("button", { name, exact: true })
    await expect(action).toBeVisible()
    // On the title's row: its top is above the title's bottom, not on a row of its own.
    expect((await action.boundingBox())!.y, name).toBeLessThan(
      titleBox.y + titleBox.height
    )
  }
})
