import {
  ACCOUNTS_PATH,
  JSON_MEDIA_TYPE,
  KEYS_PATH,
  LOGIN_PATH,
} from "../src/lib/constants.ts"
import { expect, settle, signIn, test, uniqueName } from "./fixtures.ts"

test("signing in sends JSON and shows the operator", async ({
  page,
  lane,
  traffic,
}) => {
  await signIn(page, lane, "alice")
  const login = traffic.requests.find(
    (request) => new URL(request.url).pathname === LOGIN_PATH
  )
  expect(login?.method).toBe("POST")
  expect(login?.headers["content-type"]).toBe(JSON_MEDIA_TYPE)
  await expect(page.getByRole("heading", { name: "키" })).toBeVisible()
})

test("a wrong password is refused with the backend's reason", async ({
  page,
  lane,
}) => {
  await page.goto(`${lane.url}/`)
  await page.getByLabel("운영자").fill("bob")
  await page.getByLabel("비밀번호").fill("not the password at all")
  await page.getByRole("button", { name: "로그인" }).click()
  await expect(
    page.locator('[data-error-code="invalid_credentials"]')
  ).toContainText("비밀번호가 틀렸습니다")
  await expect(page.getByTestId("signed-in-user")).toHaveCount(0)
})

test("an expired session sends a read back to sign-in, and says why", async ({
  page,
  lane,
  ledger,
}) => {
  // Signing in reads the accounts and the keys (the sidebar counts both). Each is answered
  // before the session is expired: a read still in flight then would be refused instead, and
  // sign the screen out before the refresh this test presses (#87).
  const initialReads = Promise.all(
    [ACCOUNTS_PATH, KEYS_PATH].map((path) =>
      page.waitForResponse(
        (response) =>
          new URL(response.url()).pathname === path &&
          response.request().method() === "GET"
      )
    )
  )
  await signIn(page, lane, "alice", "#/accounts")
  await expect(page.getByRole("heading", { name: "콘솔 계정" })).toBeVisible()
  for (const read of await initialReads) expect(read.status()).toBe(200)
  expect(await ledger.expireAdminSessions()).toBeGreaterThan(0)

  await page.getByRole("button", { name: "새로고침" }).click()
  await expect(page.getByRole("button", { name: "로그인" })).toBeVisible()
  await expect(page.getByTestId("signed-out-notice")).toHaveText(
    "세션이 만료되었거나 거부되었습니다. 다시 로그인하세요."
  )

  // Signing in again returns to the screen the operator was on.
  await page.getByLabel("운영자").fill("alice")
  await page.getByLabel("비밀번호").fill(lane.passwords.alice)
  await page.getByRole("button", { name: "로그인" }).click()
  await expect(page.getByRole("heading", { name: "콘솔 계정" })).toBeVisible()
})

test("an expired session sends a write back to sign-in, and nothing is written", async ({
  page,
  lane,
  ledger,
}) => {
  await signIn(page, lane, "alice", "#/keys")
  await page.getByRole("button", { name: "키 발급" }).click()
  const dialog = page.getByRole("dialog", { name: "키 발급" })
  await dialog.getByLabel("owner").fill(uniqueName("expired"))
  await dialog.getByLabel("team").fill("e2e-team")
  expect(await ledger.expireAdminSessions()).toBeGreaterThan(0)

  const mark = await ledger.mark()
  const refused = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === KEYS_PATH &&
      response.request().method() === "POST"
  )
  await dialog.getByRole("button", { name: "발급" }).click()
  expect((await refused).status()).toBe(401)
  await expect(page.getByTestId("signed-out-notice")).toContainText(
    "세션이 만료"
  )
  await settle(page)
  expect(await ledger.since(mark)).toEqual([])
})

test("signing out ends the session in this browser", async ({ page, lane }) => {
  await signIn(page, lane, "alice")
  await page.getByRole("button", { name: "로그아웃" }).click()
  await expect(page.getByTestId("signed-out-notice")).toHaveText(
    "로그아웃했습니다."
  )
  await page.reload()
  await expect(page.getByRole("button", { name: "로그인" })).toBeVisible()
  await expect(page.getByTestId("signed-in-user")).toHaveCount(0)
})
