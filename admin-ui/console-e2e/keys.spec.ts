// Issuing, copying, closing and revoking keys, and the expiring-soon badge.

import {
  adminIssueKey,
  countRequests,
  expect,
  isCall,
  issueKey,
  openConsole,
  recordWrites,
  signIn,
  staysEqual,
  test,
} from "./fixtures.ts"
import {
  ACTIVE_LABEL,
  CONSOLE_KEYS_PATH,
  COPIED,
  COPIED_LABEL,
  COPY_LABEL,
  EXPIRING_LABEL,
  REVOKED_LABEL,
  revokeButtonName,
  revokedSentence,
} from "./lane.ts"
import type { Page } from "@playwright/test"

const COPY_PROJECT = "copied"
const REVOKE_PROJECT = "revoked"
const SOON_PROJECT = "soon"
const LATER_PROJECT = "later"
const STALE_COPY_PROJECT = "copy-stale"
const NEXT_COPY_PROJECT = "copy-next"

// What the init script below leaves on window: whether a copy is being held, and its release.
type HeldCopy = { lagCopyHeld?: boolean; lagReleaseCopy?: () => void }

/** How many times the secret's text appears in the page, without handing it to a report. */
async function secretCount(page: Page, secret: string): Promise<number> {
  return page.evaluate(
    (secret) => (document.body.textContent ?? "").split(secret).length - 1,
    secret
  )
}

test("an issued secret is shown once, copied exactly, and gone when the panel closes", async ({
  page,
  context,
  lane,
  account,
  seen,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"], {
    origin: lane.origin,
  })
  await openConsole(page, lane)
  await signIn(page, account, seen)

  const issued = await issueKey(page, seen, COPY_PROJECT)

  await expect(page.locator("#secret-box")).toBeVisible()
  expect(
    await page.evaluate(
      (secret) =>
        document.getElementById("secret-value")?.textContent === secret,
      issued.secret
    ),
    "#secret-value holds the issued secret"
  ).toBe(true)
  expect(await secretCount(page, issued.secret)).toBe(1)

  await page.click("#copy-button")
  await expect(page.locator("#copy-status")).toHaveText(COPIED)
  await expect(page.locator("#copy-button")).toHaveText(COPIED_LABEL)
  expect(
    await page.evaluate(
      async (secret) => (await navigator.clipboard.readText()) === secret,
      issued.secret
    ),
    "the clipboard holds exactly the secret"
  ).toBe(true)

  await page.click("#secret-close")
  for (const id of ["#secret-box", "#copy-button", "#secret-close"])
    await expect(page.locator(id)).toBeHidden()
  await expect(page.locator("#secret-value")).toHaveText("")
  expect(await secretCount(page, issued.secret)).toBe(0)
  await expect(page.locator("#issue-button")).toBeFocused()
})

test("revoking asks first: 유지 and Esc send nothing, key 폐기 sends exactly one", async ({
  page,
  lane,
  account,
  seen,
}) => {
  await openConsole(page, lane)
  await signIn(page, account, seen)
  const issued = await issueKey(page, seen, REVOKE_PROJECT)
  await page.click("#secret-close")
  const revokePath = `${CONSOLE_KEYS_PATH}/${issued.kid}/revoke`
  const revokes = countRequests(page, revokePath, "POST")
  const rowButton = page.getByRole("button", {
    name: revokeButtonName(issued.kid),
    exact: true,
  })
  const dialog = page.locator("#revoke-dialog")

  await rowButton.click()
  await expect(dialog).toHaveJSProperty("open", true)
  await expect(page.locator("#revoke-cancel")).toBeFocused()
  await expect(page.locator("#revoke-kid")).toHaveText(issued.kid)
  await page.click("#revoke-cancel")
  await expect(dialog).toHaveJSProperty("open", false)
  await staysEqual(async () => revokes.count, 0, "유지 sent a revoke")

  await rowButton.click()
  await expect(page.locator("#revoke-cancel")).toBeFocused()
  await page.keyboard.press("Escape")
  await expect(dialog).toHaveJSProperty("open", false)
  await staysEqual(async () => revokes.count, 0, "Esc sent a revoke")

  await rowButton.click()
  const revoked = page.waitForResponse((r) => isCall(r, revokePath, "POST"))
  await page.click("#revoke-confirm")
  expect((await revoked).ok()).toBe(true)
  const row = page.locator("#key-rows tr", { hasText: issued.kid })
  await expect(row.locator(".badge")).toHaveText(REVOKED_LABEL)
  await expect(page.locator("#page-status")).toHaveText(
    revokedSentence(issued.kid)
  )
  await staysEqual(
    async () => revokes.count,
    1,
    "not exactly one revoke was sent"
  )
})

test("a key inside the expiring-soon window wears 만료 임박, one day longer stays 활성", async ({
  page,
  lane,
  account,
  seen,
}) => {
  // The console cannot choose a lifetime; the admin API can, for this account's keys. The
  // threshold is the gateway's own (page.py), read by global setup -- never the admin app's.
  const soonDays = lane.expiringSoonDays
  const soon = await adminIssueKey(lane, seen, account, {
    project: SOON_PROJECT,
    ttlDays: soonDays,
  })
  const later = await adminIssueKey(lane, seen, account, {
    project: LATER_PROJECT,
    ttlDays: soonDays + 1,
  })
  await openConsole(page, lane)
  await signIn(page, account, seen)

  const soonRow = page.locator("#key-rows tr", { hasText: soon.kid })
  const laterRow = page.locator("#key-rows tr", { hasText: later.kid })
  await expect(soonRow.locator(".badge")).toHaveText(EXPIRING_LABEL)
  await expect(soonRow.locator(".expiry-left")).toHaveText(`${soonDays}일 남음`)
  await expect(laterRow.locator(".badge")).toHaveText(ACTIVE_LABEL)
  await expect(laterRow.locator(".expiry-left")).toHaveText(
    `${soonDays + 1}일 남음`
  )
})

test("a copy that settles after its secret was replaced says nothing beside the new one", async ({
  page,
  context,
  lane,
  account,
  seen,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"], {
    origin: lane.origin,
  })
  // The page's clipboard write really happens; only the promise the page waits on is held,
  // until the test lets it settle. Nothing else makes a copy outlast a panel change on demand,
  // and it is the one thing this scenario needs (#83).
  await page.addInitScript(() => {
    const clipboard = navigator.clipboard
    if (!clipboard) return
    const write = clipboard.writeText.bind(clipboard)
    clipboard.writeText = (text: string) =>
      write(text).then(
        () =>
          new Promise<void>((resolve) => {
            const held = window as unknown as HeldCopy
            held.lagCopyHeld = true
            held.lagReleaseCopy = resolve
          })
      )
  })
  await openConsole(page, lane)
  await signIn(page, account, seen)
  const first = await issueKey(page, seen, STALE_COPY_PROJECT)
  await page.click("#copy-button")
  await expect
    .poll(() =>
      page.evaluate(() => (window as unknown as HeldCopy).lagCopyHeld === true)
    )
    .toBe(true)

  // While that copy is in flight, a new secret takes the panel.
  const second = await issueKey(page, seen, NEXT_COPY_PROJECT)
  expect(
    await page.evaluate(
      (secret) =>
        document.getElementById("secret-value")?.textContent === secret,
      second.secret
    ),
    "#secret-value holds the second secret"
  ).toBe(true)
  const writes = await recordWrites(page, "copy-status")
  await page.evaluate(() => (window as unknown as HeldCopy).lagReleaseCopy?.())

  await staysEqual(
    () =>
      page.evaluate(() => ({
        status: document.getElementById("copy-status")?.textContent,
        label: document.getElementById("copy-button")?.textContent,
      })),
    { status: "", label: COPY_LABEL },
    "the first secret's copy outcome was written beside the second secret"
  )
  expect(writes, "#copy-status was written after the copy settled").toEqual([])
  // The write itself went through, with the secret that was on screen when it started.
  expect(
    await page.evaluate(
      async (secret) => (await navigator.clipboard.readText()) === secret,
      first.secret
    ),
    "the clipboard holds the first secret"
  ).toBe(true)
})
