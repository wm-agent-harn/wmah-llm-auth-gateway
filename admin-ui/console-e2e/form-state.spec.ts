// The show-password switches and the fields they reveal, across a history navigation and a
// reload (#81, a review leftover of #79). Runs in the default project, whose Chromium keeps
// the back/forward cache off: going back loads the page again, and form-state restoration is
// what puts state back. Measured on this Chromium, with the page's pagehide reset held back
// (the page as it was before #81):
//   - restoration runs after the page script's on-load reset, and turned a switch back on
//     beside its masked field;
//   - it restores text fields in order by type, so a password field revealed as text when
//     the state was saved handed its value to the next text field: a password typed into
//     「현재 비밀번호」 came back, in plain view, in #label.

import {
  expect,
  masked,
  maskState,
  newPassword,
  openConsole,
  openPasswordPanel,
  passwordFields,
  revealed,
  signIn,
  staysEqual,
  test,
  type Account,
  type Seen,
} from "./fixtures.ts"
import { HEALTH_PATH } from "./lane.ts"
import type { Page } from "@playwright/test"

// Typed into the plain fields before leaving, each to come back where it was typed.
const TYPED_PROJECT = "restored-project"
const TYPED_LABEL = "restored-label"
const TEXT_FIELDS = ["username", "project", "label"] as const

/** Signed in with both switches on and both forms shown as text. */
async function signInRevealed(
  page: Page,
  account: Account,
  seen: Seen
): Promise<void> {
  await page.check("#login-show-password")
  await signIn(page, account, seen)
  await openPasswordPanel(page)
  await page.check("#change-show-passwords")
  expect(await maskState(page)).toEqual(revealed(page))
}

async function values(
  page: Page,
  ids: readonly string[]
): Promise<Record<string, string>> {
  return page.evaluate(
    (ids) =>
      Object.fromEntries(
        ids.map((id) => [
          id,
          (document.getElementById(id) as HTMLInputElement).value,
        ])
      ),
    [...ids]
  )
}

async function awayAndBack(page: Page, origin: string): Promise<void> {
  await page.goto(`${origin}${HEALTH_PATH}`)
  await page.goBack()
  await expect(page.locator("#app")).toBeVisible()
}

test("after going back and after a reload, both switches are off, every field masked, and no password is restored anywhere", async ({
  page,
  lane,
  account,
  seen,
}) => {
  await openConsole(page, lane)
  await signInRevealed(page, account, seen)
  const typed = newPassword(seen)
  await page.fill("#current-password", typed)
  await page.fill("#project", TYPED_PROJECT)
  await page.fill("#label", TYPED_LABEL)

  await awayAndBack(page, lane.origin)
  await staysEqual(
    () => maskState(page),
    masked(page),
    "a switch came back on after going back"
  )
  // Restoration ran (the plain fields are back where they were typed), and put nothing a
  // password field held anywhere.
  expect(await values(page, TEXT_FIELDS)).toEqual({
    username: account.username,
    project: TYPED_PROJECT,
    label: TYPED_LABEL,
  })
  expect(await values(page, passwordFields(page))).toEqual(
    Object.fromEntries(passwordFields(page).map((id) => [id, ""]))
  )

  await openPasswordPanel(page)
  await page.check("#change-show-passwords")
  await page.reload()
  await expect(page.locator("#app")).toBeVisible()
  await staysEqual(
    () => maskState(page),
    masked(page),
    "a switch came back on after a reload"
  )
})

test("restoration alone does not turn a switch back on", async ({
  page,
  lane,
  account,
  seen,
}) => {
  // pagehide (#81) turns both switches off before the page's state is saved, which on its
  // own keeps restoration from finding them on. Held back here — a listener registered first
  // on the same target stops the page's — so what is measured is restoration against the
  // switches' autocomplete="off", the defence that does not depend on pagehide running.
  await page.addInitScript(() => {
    window.addEventListener("pagehide", (event) =>
      event.stopImmediatePropagation()
    )
  })
  await openConsole(page, lane)
  await signInRevealed(page, account, seen)

  await awayAndBack(page, lane.origin)

  // The first text field, which the page never fills itself: back as typed, so restoration
  // ran on this navigation.
  await expect(
    page.locator("#username"),
    "restoration did not run"
  ).toHaveValue(account.username)
  await staysEqual(
    () => maskState(page),
    masked(page),
    "restoration turned a switch back on"
  )
})
