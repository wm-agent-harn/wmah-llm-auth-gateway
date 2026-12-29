import { readFileSync, writeFileSync } from "node:fs"

import type { Locator, Page } from "@playwright/test"

import { providerCalls } from "../e2e-shared/provider.ts"
import type {
  IssuedKey,
  Model,
  ModelList,
  ModelPrice,
} from "../src/lib/api-types.ts"
import {
  JSON_MEDIA_TYPE,
  KEYS_PATH,
  MODELS_EDIT_PATH,
  MODELS_IMPORT_PATH,
  MODELS_PATH,
  MODELS_RESUME_PATH,
  MODELS_STOP_PATH,
} from "../src/lib/constants.ts"
import { type LaneState } from "./lane.ts"
import {
  apiPost,
  apiSignIn,
  expect,
  expectAdminEvent,
  settle,
  signIn,
  test,
  uniqueName,
  type Ledger,
  type StreamEntry,
} from "./fixtures.ts"

// Names and prices here are made up.
const LONG_AGO = "2020-01-01"
const FAR_AHEAD = "2099-01-01"

function price(
  effective_from: string,
  amounts: [string, string, string]
): ModelPrice {
  const [input_per_1m, cached_input_per_1m, output_per_1m] = amounts
  return {
    effective_from,
    currency: "EUR",
    input_per_1m,
    cached_input_per_1m,
    output_per_1m,
  }
}

function row(page: Page, name: string): Locator {
  return page.locator(`tr[data-model="${name}"]`)
}

function menuButton(page: Page, name: string): Locator {
  return page.getByRole("button", { name: `${name} 모델 동작`, exact: true })
}

async function modelAction(page: Page, name: string, action: string) {
  await menuButton(page, name).click()
  await page.getByRole("menuitem", { name: action, exact: true }).click()
}

/** The table as the admin app reads it. */
async function modelTable(page: Page): Promise<Model[]> {
  const list = await page.evaluate(
    async (path) => (await (await fetch(path)).json()) as ModelList,
    MODELS_PATH
  )
  return list.models
}

/** What a caller of the gateway gets for `model`. */
async function call(lane: LaneState, key: string, model: string) {
  const response = await fetch(`${lane.gatewayUrl}/v1/chat/completions`, {
    method: "POST",
    headers: {
      authorization: `Bearer ${key}`,
      "content-type": JSON_MEDIA_TYPE,
    },
    body: JSON.stringify({
      model,
      messages: [{ role: "user", content: "hello" }],
    }),
  })
  return { status: response.status, body: await response.text() }
}

/** The names `GET /v1/models` gives a caller. */
async function modelsListed(lane: LaneState, key: string): Promise<string[]> {
  const response = await fetch(`${lane.gatewayUrl}/v1/models`, {
    headers: { authorization: `Bearer ${key}` },
  })
  const { data } = (await response.json()) as { data: { id: string }[] }
  return data.map(({ id }) => id)
}

/** The one event since `mark`, checked to be alice's `action` on `model`. */
async function onlyEvent(
  ledger: Ledger,
  mark: string,
  expected: { route: string; action: string; model: string }
): Promise<StreamEntry> {
  const events = await ledger.since(mark)
  expect(events.map((event) => event.fields.model)).toEqual([expected.model])
  expectAdminEvent(events[0], { operator: "alice", ...expected })
  return events[0]
}

function changesOf(event: StreamEntry): Record<string, [unknown, unknown]> {
  return JSON.parse(event.fields.changes) as Record<string, [unknown, unknown]>
}

test.beforeEach(async ({ ledger }) => {
  await ledger.emptyModelTable()
})
test.afterEach(async ({ ledger }) => {
  await ledger.emptyModelTable()
})

test("a model added on screen is called at once at its own provider; stopped, it is 404", async ({
  page,
  lane,
  ledger,
}) => {
  const name = uniqueName("model")
  const bob = await apiSignIn(lane, "bob")
  const { secret } = await apiPost<IssuedKey>(bob, KEYS_PATH, {
    owner: uniqueName("caller"),
    team: "e2e-team",
  })
  expect((await call(lane, secret, name)).status).toBe(404)
  const alphaCalls = (await providerCalls(lane.providers.alpha)).length

  await signIn(page, lane, "alice", "#/models")
  await expect(page.getByRole("heading", { name: "모델" })).toBeVisible()
  await expect(page.getByTestId("model-count")).toHaveText("0")
  // Nothing to export yet.
  await expect(page.getByRole("link", { name: "내보내기" })).toHaveCount(0)

  // --- add ---
  let mark = await ledger.mark()
  await page.getByRole("button", { name: "모델 추가" }).click()
  const form = page.getByRole("dialog", { name: "모델 추가" })
  await form.getByLabel("이름", { exact: true }).fill(name)
  // Two are connected, so none is chosen for the operator.
  const provider = form.getByLabel("Provider", { exact: true })
  await expect(provider).toHaveValue("")
  await expect(provider.locator("option:enabled")).toHaveText(["alpha", "beta"])
  await provider.selectOption("beta")
  await form.getByLabel("Provider 쪽 이름").fill("beta-deployment")
  const maxOutput = form.getByLabel("최대 출력 토큰 (선택)")
  await expect(maxOutput).toHaveAccessibleDescription(
    "호출자에게 알려 주는 값. Claude 모델은 요청에 최대 출력이 없으면 이 값(21,333까지)을 보냄"
  )
  await maxOutput.fill("8000")
  await form.getByRole("checkbox", { name: "vision" }).check()
  await form.getByRole("checkbox", { name: "tools" }).check()
  await form.getByLabel("입력", { exact: true }).fill("1.00")
  await form.getByLabel("캐시 입력").fill("0.10")
  await form.getByLabel("출력", { exact: true }).fill("4.00")
  await form.getByRole("button", { name: "추가" }).click()
  await expect(form).toBeHidden()
  const added = await onlyEvent(ledger, mark, {
    route: MODELS_PATH,
    action: "add",
    model: name,
  })
  expect(changesOf(added)).toMatchObject({
    provider: [null, "beta"],
    provider_model: [null, "beta-deployment"],
    max_output_tokens: [null, 8000],
    features: [null, ["tools", "vision"]],
    offered: [null, true],
  })
  const announced = page.getByRole("region", { name: "Notifications" })
  await expect(announced).toContainText(`${name} 추가됨`)
  await expect(row(page, name)).toContainText("제공 중")
  await expect(row(page, name)).toContainText("beta-deployment")
  await expect(row(page, name)).toContainText(
    "입력 1.00 · 캐시 0.10 · 출력 4.00 USD"
  )
  await expect(row(page, name)).toContainText("8,000")
  await expect(page.getByRole("button", { name: "모델 추가" })).toBeFocused()

  const answered = await call(lane, secret, name)
  expect(answered.status, answered.body).toBe(200)
  expect(answered.body).toContain("from beta")
  expect((await providerCalls(lane.providers.beta)).at(-1)).toMatchObject({
    authorization: `Bearer ${lane.providers.beta.key}`,
    model: "beta-deployment",
  })
  expect(await providerCalls(lane.providers.alpha)).toHaveLength(alphaCalls)
  expect(await modelsListed(lane, secret)).toEqual([name])

  // --- stop, only after the confirmation ---
  mark = await ledger.mark()
  await modelAction(page, name, "제공 중지")
  const confirm = page.getByRole("alertdialog", { name: "모델 제공 중지" })
  await expect(confirm).toContainText(name)
  await confirm.getByRole("button", { name: "유지", exact: true }).click()
  await expect(confirm).toBeHidden()
  await settle(page)
  expect(await ledger.since(mark)).toEqual([])
  await modelAction(page, name, "제공 중지")
  await confirm.getByRole("button", { name: "제공 중지", exact: true }).click()
  await expect(confirm).toBeHidden()
  await onlyEvent(ledger, mark, {
    route: MODELS_STOP_PATH,
    action: "stop",
    model: name,
  })
  await expect(row(page, name)).toContainText("중지")
  await expect(menuButton(page, name)).toBeFocused()
  const betaCalls = (await providerCalls(lane.providers.beta)).length
  const refused = await call(lane, secret, name)
  expect(refused.status).toBe(404)
  expect(refused.body).toContain("model_not_found")
  expect(await providerCalls(lane.providers.beta)).toHaveLength(betaCalls)
  expect(await modelsListed(lane, secret)).toEqual([])

  // --- bring it back ---
  mark = await ledger.mark()
  await modelAction(page, name, "다시 제공")
  await expect(row(page, name)).toContainText("제공 중")
  await onlyEvent(ledger, mark, {
    route: MODELS_RESUME_PATH,
    action: "resume",
    model: name,
  })
  expect((await call(lane, secret, name)).status).toBe(200)
})

test("an optional field left blank is not sent; a refusal marks its field and keeps what was typed", async ({
  page,
  lane,
  ledger,
}) => {
  const taken = uniqueName("taken")
  const free = uniqueName("free")
  const bob = await apiSignIn(lane, "bob")
  await apiPost<Model>(bob, MODELS_PATH, {
    name: taken,
    provider: "alpha",
    provider_model: taken,
  })
  await signIn(page, lane, "alice", "#/models")
  const mark = await ledger.mark()
  await page.getByRole("button", { name: "모델 추가" }).click()
  const form = page.getByRole("dialog", { name: "모델 추가" })
  const name = form.getByLabel("이름", { exact: true })
  const input = form.getByLabel("입력", { exact: true })
  const submit = form.getByRole("button", { name: "추가" })
  const sent = () =>
    page.waitForRequest(
      (request) =>
        new URL(request.url()).pathname === MODELS_PATH &&
        request.method() === "POST"
    )

  await name.fill(taken)
  await form.getByLabel("Provider", { exact: true }).selectOption("alpha")
  await form.getByLabel("Provider 쪽 이름").fill("alpha-deployment")
  let request = sent()
  await submit.click()
  expect((await request).postDataJSON()).toEqual({
    name: taken,
    provider: "alpha",
    provider_model: "alpha-deployment",
  })
  await expect(form.locator('[data-error-code="model_exists"]')).toBeVisible()
  await expect(name).toHaveAttribute("aria-invalid", "true")
  await expect(name).toBeFocused()

  // One amount states a price, so the other two are asked for by name.
  await name.fill(free)
  await input.fill("one")
  request = sent()
  await submit.click()
  await request
  const refusal = form.locator('[data-error-code="invalid_model"]')
  await expect(refusal).toContainText("price.input_per_1m")
  await expect(refusal).toContainText("price.output_per_1m")
  await expect(name).not.toHaveAttribute("aria-invalid")
  await expect(input).toHaveAttribute("aria-invalid", "true")
  await expect(input).toBeFocused()
  await expect(input).toHaveValue("one")
  await expect(name).toHaveValue(free)
  await expect(form.getByLabel("Provider 쪽 이름")).toHaveValue(
    "alpha-deployment"
  )
  expect(await ledger.since(mark)).toEqual([])

  // Closed and opened again, the form starts empty.
  await form.getByRole("button", { name: "취소" }).click()
  await expect(form).toBeHidden()
  await page.getByRole("button", { name: "모델 추가" }).click()
  await expect(name).toHaveValue("")
  await expect(input).toHaveValue("")
  await expect(form.getByRole("alert")).toHaveCount(0)
})

test("a model keeps a provider that is gone, but none is moved or brought back to one", async ({
  page,
  lane,
  ledger,
}) => {
  const name = uniqueName("orphan")
  const bob = await apiSignIn(lane, "bob")
  await apiPost<Model>(bob, MODELS_PATH, {
    name,
    provider: "beta",
    provider_model: "beta-deployment",
  })
  await signIn(page, lane, "alice", "#/models")
  await expect(row(page, name)).toContainText("제공 중")

  // Gone after the form offered it: the refusal marks it, and the list is read again.
  const add = page.getByRole("dialog", { name: "모델 추가" })
  const offered = add.getByLabel("Provider", { exact: true })
  await page.getByRole("button", { name: "모델 추가" }).click()
  await add.getByLabel("이름", { exact: true }).fill(uniqueName("late"))
  await offered.selectOption("beta")
  await add.getByLabel("Provider 쪽 이름").fill("beta-deployment")
  await ledger.pretendProviders(["alpha"])
  let mark = await ledger.mark()
  await add.getByRole("button", { name: "추가" }).click()
  await expect(offered).toHaveAttribute("aria-invalid", "true")
  expect(await ledger.since(mark)).toEqual([])
  await expect(offered.locator("option")).toHaveText([
    "beta (연결 안 됨)",
    "alpha",
  ])
  await expect(offered).toHaveValue("beta")
  await expect(row(page, name)).toContainText("Provider 연결 안 됨")
  await add.getByRole("button", { name: "취소" }).click()
  await expect(add).toBeHidden()
  await page.getByRole("button", { name: "모델 추가" }).click()
  await expect(offered.locator("option")).toHaveText(["alpha"])
  await add.getByRole("button", { name: "취소" }).click()
  await expect(add).toBeHidden()

  // Its price is saved without its provider changing.
  mark = await ledger.mark()
  await modelAction(page, name, "수정")
  const edit = page.getByRole("dialog", { name: "모델 수정" })
  await expect(edit).toContainText(name)
  const provider = edit.getByLabel("Provider", { exact: true })
  await expect(provider).toHaveValue("beta")
  await expect(provider.locator("option")).toHaveText([
    "beta (연결 안 됨)",
    "alpha",
  ])
  await edit.getByLabel("입력", { exact: true }).fill("1")
  await edit.getByLabel("캐시 입력").fill("1")
  await edit.getByLabel("출력", { exact: true }).fill("2")
  await edit.getByRole("button", { name: "저장" }).click()
  await expect(edit).toBeHidden()
  const saved = await onlyEvent(ledger, mark, {
    route: MODELS_EDIT_PATH,
    action: "update",
    model: name,
  })
  expect(Object.keys(changesOf(saved))).toEqual(["prices"])
  await expect(menuButton(page, name)).toBeFocused()

  await apiPost<Model>(bob, MODELS_STOP_PATH, { name })
  await page.getByRole("button", { name: "새로고침" }).click()
  await expect(row(page, name)).toContainText("중지")
  await menuButton(page, name).click()
  await expect(
    page.getByRole("menuitem", { name: /^다시 제공/ })
  ).toHaveAttribute("aria-disabled", "true")
  await page.keyboard.press("Escape")

  // Gone after the menu offered it: the refusal names the model, and the list is read again.
  await ledger.restoreProviders()
  await page.getByRole("button", { name: "새로고침" }).click()
  await menuButton(page, name).click()
  const resume = page.getByRole("menuitem", { name: "다시 제공", exact: true })
  await expect(resume).toBeEnabled()
  await ledger.pretendProviders(["alpha"])
  mark = await ledger.mark()
  await resume.click()
  await expect(page.getByRole("alert")).toContainText(`${name} 다시 제공 실패`)
  expect(await ledger.since(mark)).toEqual([])
  await expect(row(page, name)).toContainText("중지")
})

test("an edit of a model another operator changed is refused, and overwrites nothing", async ({
  page,
  lane,
  ledger,
}) => {
  const name = uniqueName("shared")
  const bob = await apiSignIn(lane, "bob")
  const definition = { name, provider: "alpha", provider_model: "first" }
  const created = await apiPost<Model>(bob, MODELS_PATH, definition)
  await signIn(page, lane, "alice", "#/models")
  await modelAction(page, name, "수정")
  const edit = page.getByRole("dialog", { name: "모델 수정" })
  await edit.getByLabel("Provider 쪽 이름").fill("from-alice")
  await apiPost<Model>(bob, MODELS_EDIT_PATH, {
    ...definition,
    provider_model: "from-bob",
    revision: created.revision,
  })

  let mark = await ledger.mark()
  await edit.getByRole("button", { name: "저장" }).click()
  await expect(edit.locator('[data-error-code="model_changed"]')).toContainText(
    "다시 수정"
  )
  await expect(edit.getByLabel("Provider 쪽 이름")).toHaveValue("from-alice")
  // The list behind the form is read again, so the next edit starts from bob's.
  await expect(row(page, name)).toContainText("from-bob")
  expect(await ledger.since(mark)).toEqual([])
  await edit.getByRole("button", { name: "취소" }).click()
  await expect(edit).toBeHidden()
  await modelAction(page, name, "수정")
  await expect(edit.getByLabel("Provider 쪽 이름")).toHaveValue("from-bob")
  await edit.getByLabel("Provider 쪽 이름").fill("from-alice")
  mark = await ledger.mark()
  await edit.getByRole("button", { name: "저장" }).click()
  await expect(edit).toBeHidden()
  await expect(row(page, name)).toContainText("from-alice")
  const saved = await onlyEvent(ledger, mark, {
    route: MODELS_EDIT_PATH,
    action: "update",
    model: name,
  })
  expect(changesOf(saved)).toEqual({
    provider_model: ["from-bob", "from-alice"],
  })
})

test("the edit form shows every price with its period; one that applied changes only as a correction", async ({
  page,
  lane,
  ledger,
}) => {
  const name = uniqueName("priced")
  const bob = await apiSignIn(lane, "bob")
  await apiPost<Model>(bob, MODELS_PATH, {
    name,
    provider: "alpha",
    provider_model: name,
    price: {
      ...price(LONG_AGO, ["1.00", "0.10", "4.00"]),
      cache_write_per_1m: "1.25",
    },
  })
  await signIn(page, lane, "alice", "#/models")
  const edit = page.getByRole("dialog", { name: "모델 수정" })
  const from = edit.getByLabel("적용 시작일 (UTC)")
  const priceRow = (day: string) =>
    edit.locator(`tr[data-effective-from="${day}"]`)
  const fillPrice = async (day: string, amounts: string[]) => {
    await from.fill(day)
    await edit.getByLabel("입력", { exact: true }).fill(amounts[0])
    await edit.getByLabel("캐시 입력").fill(amounts[1])
    await edit.getByLabel("출력", { exact: true }).fill(amounts[2])
  }
  const save = edit.getByRole("button", { name: "저장" })

  // --- a price to come ---
  await modelAction(page, name, "수정")
  await expect(priceRow(LONG_AGO)).toContainText("현재")
  // A new price is in the currency of the last one.
  await expect(edit.getByLabel("통화")).toHaveValue("EUR")
  await fillPrice(FAR_AHEAD, ["0.80", "0.08", "3.20"])
  let mark = await ledger.mark()
  await save.click()
  await expect(edit).toBeHidden()
  await onlyEvent(ledger, mark, {
    route: MODELS_EDIT_PATH,
    action: "update",
    model: name,
  })
  await expect(row(page, name)).toContainText(
    "입력 1.00 · 캐시 0.10 · 캐시 쓰기 1.25 · 출력 4.00 EUR"
  )
  await expect(row(page, name)).toContainText(`다음 가격 ${FAR_AHEAD}`)

  // --- the one that applies ---
  await modelAction(page, name, "수정")
  await expect(priceRow(LONG_AGO).getByRole("cell")).toHaveText([
    `${LONG_AGO} ~ 2098-12-31`,
    ...["현재", "1.00", "0.10", "1.25", "4.00", "EUR"],
  ])
  // The one amount a price may go without.
  await expect(priceRow(FAR_AHEAD).getByRole("cell")).toHaveText([
    new RegExp(`^${FAR_AHEAD} ~`),
    ...["예정", "0.80", "0.08", "—", "3.20", "EUR"],
  ])
  // What a new price would go without is what the day chosen for it has, not the last price.
  const cacheWrite = edit.getByLabel("캐시 쓰기 (선택)")
  await expect(cacheWrite).toHaveAccessibleDescription(/그날 단가 1\.25/)
  await from.fill(FAR_AHEAD)
  await expect(cacheWrite).not.toHaveAccessibleDescription(/그날 단가/)
  await from.fill("2098-12-31")
  await expect(cacheWrite).toHaveAccessibleDescription(/그날 단가 1\.25/)
  await fillPrice(LONG_AGO, ["1.00", "0.25", "4.00"])
  mark = await ledger.mark()
  await save.click()
  await expect(
    edit.locator('[data-error-code="price_already_applied"]')
  ).toBeVisible()
  await expect(from).toHaveAttribute("aria-invalid", "true")
  await expect(from).toBeFocused()
  const correct = edit.getByRole("checkbox", {
    name: "이미 적용된 가격 바로잡기",
  })
  await correct.check()
  // What was typed for that day stays.
  await expect(from).toHaveValue(LONG_AGO)
  await expect(edit.getByLabel("캐시 입력")).toHaveValue("0.25")
  // Without its amounts a correction is refused, not saved as no change.
  await fillPrice(LONG_AGO, ["", "", ""])
  await save.click()
  await expect(edit.locator('[data-error-code="invalid_model"]')).toContainText(
    "price.cached_input_per_1m"
  )
  expect(await ledger.since(mark)).toEqual([])

  await fillPrice(LONG_AGO, ["1.00", "0.25", "4.00"])
  await save.click()
  await expect(edit).toBeHidden()
  await expect(row(page, name)).toContainText("캐시 0.25")
  const corrected = await onlyEvent(ledger, mark, {
    route: MODELS_EDIT_PATH,
    action: "update",
    model: name,
  })
  const [before, after] = changesOf(corrected).prices as ModelPrice[][]
  expect(before.map((item) => item.cached_input_per_1m)).toEqual([
    "0.10",
    "0.08",
  ])
  expect(after.map((item) => item.cached_input_per_1m)).toEqual([
    "0.25",
    "0.08",
  ])

  // --- the box alone: it takes the price that applies, so no new one of today is added ---
  await modelAction(page, name, "수정")
  await expect(from).not.toHaveValue(LONG_AGO)
  await correct.check()
  await expect(from).toHaveValue(LONG_AGO)
  await expect(edit.getByLabel("캐시 입력")).toHaveValue("0.25")
  await edit.getByLabel("출력", { exact: true }).fill("5.00")
  mark = await ledger.mark()
  await save.click()
  await expect(edit).toBeHidden()
  const again = await onlyEvent(ledger, mark, {
    route: MODELS_EDIT_PATH,
    action: "update",
    model: name,
  })
  const [, prices] = changesOf(again).prices as ModelPrice[][]
  expect(
    prices.map((item) => [item.effective_from, item.output_per_1m])
  ).toEqual([
    [LONG_AGO, "5.00"],
    [FAR_AHEAD, "3.20"],
  ])
  await expect(row(page, name)).toContainText("출력 5.00 EUR")

  // --- the box, then another day: the amounts are that day's, not those filled in before ---
  await modelAction(page, name, "수정")
  await correct.check()
  await from.fill(FAR_AHEAD)
  await expect(edit.getByLabel("입력", { exact: true })).toHaveValue("0.80")
  await edit.getByLabel("출력", { exact: true }).fill("3.00")
  mark = await ledger.mark()
  await save.click()
  await expect(edit).toBeHidden()
  const other = await onlyEvent(ledger, mark, {
    route: MODELS_EDIT_PATH,
    action: "update",
    model: name,
  })
  const [, latest] = changesOf(other).prices as ModelPrice[][]
  expect(
    latest.map((item) => [
      item.input_per_1m,
      item.cached_input_per_1m,
      item.output_per_1m,
    ])
  ).toEqual([
    ["1.00", "0.25", "5.00"],
    ["0.80", "0.08", "3.00"],
  ])
})

test("an exported file restores the table; a bad one lists its problems and stores nothing", async ({
  page,
  lane,
  ledger,
}, testInfo) => {
  const [first, second] = [uniqueName("a"), uniqueName("b")]
  const bob = await apiSignIn(lane, "bob")
  await apiPost<Model>(bob, MODELS_PATH, {
    name: first,
    provider: "beta",
    provider_model: "beta-deployment",
    max_output_tokens: 8000,
    features: ["tools"],
    price: price(LONG_AGO, ["1.00", "0.10", "4.00"]),
  })
  await apiPost<Model>(bob, MODELS_PATH, {
    name: second,
    provider: "alpha",
    provider_model: second,
  })
  await apiPost<Model>(bob, MODELS_STOP_PATH, { name: second })
  await signIn(page, lane, "alice", "#/models")
  const file = page.getByLabel("내보낸 모델 파일")
  await expect(page.getByTestId("model-count")).toHaveText("2")
  // Only an empty table takes a file.
  await expect(file).toHaveCount(0)
  const exported = await modelTable(page)
  const downloading = page.waitForEvent("download")
  await page.getByRole("link", { name: "내보내기" }).click()
  const download = await downloading
  expect(download.suggestedFilename()).toBe("lag-models.json")
  const bytes = readFileSync(await download.path())
  for (const { key } of Object.values(lane.providers))
    expect(bytes.includes(key)).toBe(false)

  await ledger.emptyModelTable()
  await page.getByRole("button", { name: "새로고침" }).click()
  await expect(page.getByTestId("model-count")).toHaveText("0")
  const importing = page.getByRole("button", { name: "가져오기" })
  await expect(importing).toBeDisabled()

  // --- a bad file ---
  let mark = await ledger.mark()
  const table = JSON.parse(bytes.toString("utf-8")) as {
    models: Record<string, unknown>[]
  }
  table.models[0].provider_model = "two words"
  delete table.models[1].offered
  const choose = (buffer: Buffer) =>
    file.setInputFiles({
      name: "lag-models.json",
      mimeType: JSON_MEDIA_TYPE,
      buffer,
    })
  await choose(Buffer.from(JSON.stringify(table)))
  await importing.click()
  const problems = page.getByTestId("import-problems").getByRole("listitem")
  await expect(problems).toHaveCount(2)
  // The corrected file may be the same one, which the browser takes only as a new choice.
  await expect(file).toHaveValue("")
  await expect(file).toBeFocused()
  await expect(importing).toBeDisabled()
  await expect(problems.nth(0)).toContainText("models.0.provider_model: ")
  await expect(problems.nth(1)).toContainText("models.1.offered: ")
  expect(await modelTable(page)).toEqual([])
  // Neither is a file of some other kind.
  await choose(Buffer.from([0xff, 0xfe, 0x00]))
  await expect(problems).toHaveCount(0)
  await importing.click()
  await expect(problems).toHaveCount(1)
  await expect(page.getByRole("alert")).toContainText("가져올 수 없는 파일")
  // Nor one that changed on disk after it was chosen, which the browser does not read.
  const path = testInfo.outputPath("lag-models.json")
  writeFileSync(path, bytes)
  await file.setInputFiles(path)
  writeFileSync(path, "{}")
  await importing.click()
  await expect(page.getByRole("alert")).toContainText("파일을 다시 고르세요")
  expect(await modelTable(page)).toEqual([])
  expect(await ledger.since(mark)).toEqual([])

  // --- the file as it was saved, on a gateway that lost a provider ---
  await ledger.pretendProviders(["alpha"])
  mark = await ledger.mark()
  await choose(bytes)
  await importing.click()
  await expect(page.getByTestId("model-count")).toHaveText("2")
  await expect(
    page.getByRole("region", { name: "Notifications" })
  ).toContainText("모델 2개 가져옴 · 1개는 Provider 연결 안 됨")
  const events = await ledger.since(mark)
  expect(events.map((event) => event.fields.model)).toEqual([first, second])
  for (const event of events)
    expectAdminEvent(event, {
      operator: "alice",
      route: MODELS_IMPORT_PATH,
      action: "import",
    })
  await expect(
    page.locator("p", { has: page.getByTestId("model-count") })
  ).toBeFocused()
  await ledger.restoreProviders()
  await page.getByRole("button", { name: "새로고침" }).click()
  await expect(row(page, first)).toContainText("제공 중")
  // Everything but the count of changes, which starts again.
  expect(await modelTable(page)).toEqual(
    exported.map((model) => ({ ...model, revision: 1 }))
  )
})

test("without a provider list the screen says why nothing can be added; a damaged entry is named", async ({
  page,
  lane,
  ledger,
}) => {
  const name = uniqueName("whole")
  const bob = await apiSignIn(lane, "bob")
  await apiPost<Model>(bob, MODELS_PATH, {
    name,
    provider: "alpha",
    provider_model: name,
  })
  await ledger.damageModel("damaged")
  await ledger.pretendProviders([])
  await signIn(page, lane, "alice", "#/models")
  await expect(page.getByTestId("no-providers")).toContainText(
    "게이트웨이를 시작하거나 다시 시작한 뒤"
  )
  await expect(page.getByRole("button", { name: "모델 추가" })).toBeDisabled()
  await expect(page.getByTestId("unreadable-models")).toContainText("damaged")
  await expect(row(page, name)).toBeVisible()
  // The file would leave the damaged one out.
  await expect(page.getByRole("link", { name: "내보내기" })).toHaveCount(0)
  await ledger.restoreProviders()
  await page.getByRole("button", { name: "새로고침" }).click()
  await expect(page.getByTestId("no-providers")).toHaveCount(0)
  await expect(page.getByRole("button", { name: "모델 추가" })).toBeEnabled()
})
