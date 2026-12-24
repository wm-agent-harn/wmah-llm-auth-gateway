import type { Page } from "@playwright/test"

import { ACCOUNTS_PATH, KEYS_PATH } from "../src/lib/constants.ts"
import type { AccountWithPassword, IssuedKey } from "../src/lib/api-types.ts"
import {
  accountAction,
  apiPost,
  apiSignIn,
  type ApiSession,
  consoleName,
  expect,
  signIn,
  test,
  traces,
  uniqueName,
} from "./fixtures.ts"

const TEAM = "e2e-team"

/** Holds every request of this method and path from now on, until it is released. */
async function hold(page: Page, method: string, path: string) {
  let release = () => {}
  const released = new Promise<void>((resolve) => {
    release = resolve
  })
  let held = 0
  await page.route(
    (url) => url.pathname === path,
    async (route) => {
      if (route.request().method() !== method) return route.fallback()
      held += 1
      await released
      await route.continue()
    }
  )
  return { count: () => held, release }
}

// The four dialogs that show a value once (#114). `open` brings one up filled in and ready to
// submit, and returns the path its submission is sent to.
const DIALOGS: {
  title: string
  submit: string
  hash: string
  listPath: string
  open: (page: Page, api: ApiSession) => Promise<string>
  // What must hold once it is closed, the list's answer still held back.
  closed?: (page: Page) => Promise<void>
}[] = [
  {
    title: "콘솔 계정 생성",
    submit: "생성",
    hash: "#/accounts",
    listPath: ACCOUNTS_PATH,
    open: async (page) => {
      await page.getByRole("button", { name: "계정 생성" }).click()
      const dialog = page.getByRole("dialog", { name: "콘솔 계정 생성" })
      await dialog.getByLabel("사용자명").fill(consoleName("once"))
      await dialog.getByLabel("team").fill(TEAM)
      return ACCOUNTS_PATH
    },
  },
  {
    title: "비밀번호 리셋",
    submit: "리셋",
    hash: "#/accounts",
    listPath: ACCOUNTS_PATH,
    open: async (page, api) => {
      const { username } = await apiPost<AccountWithPassword>(
        api,
        ACCOUNTS_PATH,
        { username: consoleName("once"), team: TEAM }
      )
      await page.reload()
      await accountAction(page, username, "비밀번호 리셋")
      return `${ACCOUNTS_PATH}/${username}/reset`
    },
  },
  {
    title: "키 발급",
    submit: "발급",
    hash: "#/keys",
    listPath: KEYS_PATH,
    open: async (page) => {
      await page.getByRole("button", { name: "키 발급" }).click()
      const dialog = page.getByRole("dialog", { name: "키 발급" })
      await dialog.getByLabel("owner").fill(uniqueName("once"))
      await dialog.getByLabel("team").fill(TEAM)
      return KEYS_PATH
    },
  },
  {
    title: "키 재발급",
    submit: "재발급",
    hash: "#/keys",
    listPath: KEYS_PATH,
    open: async (page, api) => {
      const { kid } = await apiPost<IssuedKey>(api, KEYS_PATH, {
        owner: uniqueName("once"),
        team: TEAM,
      })
      await page.reload()
      await page.getByRole("button", { name: `${kid} 상세` }).click()
      await page
        .getByTestId("key-drawer")
        .getByRole("button", { name: `${kid} 재발급` })
        .click()
      return `${KEYS_PATH}/${kid}/reissue`
    },
    // The drawer behind it holds the replaced key: shown as replaced, with nothing left to do
    // to it, and focus on its title because the button that opened the dialog is gone.
    closed: async (page) => {
      const drawer = page.getByTestId("key-drawer")
      await expect(drawer.locator("[data-status-badge]")).toHaveAttribute(
        "data-status-badge",
        "superseded"
      )
      await expect(
        drawer.getByRole("button", { name: /(재발급|폐기)$/ })
      ).toHaveCount(0)
      await expect(drawer.getByRole("heading", { level: 2 })).toBeFocused()
    },
  },
]

for (const { title, submit, hash, listPath, open, closed } of DIALOGS) {
  for (const way of ["닫기", "Escape"] as const) {
    test(`${title}: ${way} closes it at once while the list is still being read again, and not before the value is shown`, async ({
      page,
      lane,
    }) => {
      const api = await apiSignIn(lane, "bob")
      await signIn(page, lane, "alice", hash)
      const submitPath = await open(page, api)
      const dialog = page.getByRole("dialog", { name: title, exact: true })
      const submission = await hold(page, "POST", submitPath)

      // Submitted and unanswered: closing now would lose the value that is on its way.
      await dialog.getByRole("button", { name: submit, exact: true }).click()
      await expect.poll(submission.count).toBe(1)
      await expect(dialog.getByRole("button", { name: "취소" })).toBeDisabled()
      await page.keyboard.press("Escape")
      await expect(dialog).toBeVisible()

      const reread = await hold(page, "GET", listPath)
      submission.release()
      const shown = dialog.getByTestId("one-time-value")
      await expect(shown).toHaveText(/^lag_(sk|tp)_/)
      const value = (await shown.textContent()) ?? ""
      await expect.poll(reread.count).toBeGreaterThan(0)

      // One press, with the list's answer still held back.
      if (way === "닫기")
        await dialog.getByRole("button", { name: way, exact: true }).click()
      else await page.keyboard.press(way)
      await expect(dialog).toBeHidden()
      expect(await traces(page)).not.toContain(value)
      await closed?.(page)
      reread.release()
    })
  }
}
