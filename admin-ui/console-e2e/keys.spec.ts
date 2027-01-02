// Issuing, copying, closing and revoking keys, and the expiring-soon badge.

import { mkdtempSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { pathToFileURL } from "node:url"

import {
  adminIssueKey,
  countRequests,
  expect,
  holdNext,
  isCall,
  issueKey,
  openConsole,
  openPasswordPanel,
  recordWrites,
  signIn,
  staysEqual,
  test,
} from "./fixtures.ts"
import {
  ACTIVE_LABEL,
  CONSOLE_KEYS_PATH,
  CONSOLE_PATH,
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

  // While that copy is in flight, a new secret takes the panel. Since #107 a secret on screen
  // keeps 발급 disabled, so the panel is closed first: closing and issuing again is how a
  // new secret replaces one now.
  await page.click("#secret-close")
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

// --- #107: a secret on screen stays there, the 409 names the list, and the usage note ----------

const LOCKED_NOTE =
  "secret을 저장하고 패널을 닫으면 새 key를 발급할 수 있습니다."
const LOCKED_PROJECT = "locked"
const RELEASED_PROJECT = "released"
const CONFLICT_PROJECT = "taken-twice"
const SECRET_PLACEHOLDER = "<방금 받은 secret>"
const BASE_URL_PATH = "/v1"
// WCAG 2.2 1.4.3 (AA) for text under 18.66px bold or 24px.
const MIN_CONTRAST = 4.5
// The theme and the motion setting the page is judged in: the default, and the dark theme with
// reduced motion -- the page's other rendering (docs/console-accessibility.md).
const MODES = [
  { colorScheme: "light", reducedMotion: "no-preference" },
  { colorScheme: "dark", reducedMotion: "reduce" },
] as const
// The text #107 added to the issue card, each measured against what is drawn behind it.
const ADDED_TEXT = [
  ".issue-locked",
  ".usage h2",
  ".usage .note",
  ".usage-env code",
]

/** The WCAG contrast ratio of the first element matching `selector`: its text colour against
 * the first opaque background colour behind it, as the browser computed both. */
async function contrastOf(page: Page, selector: string): Promise<number> {
  return page
    .locator(selector)
    .first()
    .evaluate((element) => {
      const channels = (value: string) =>
        (value.match(/[\d.]+/g) ?? []).map(Number)
      const luminance = (value: string) => {
        const [r, g, b] = channels(value).map((channel) => {
          const c = channel / 255
          return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
        })
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
      }
      let behind: Element | null = element
      let background = ""
      while (behind && !background) {
        const colour = getComputedStyle(behind).backgroundColor
        const alpha = channels(colour)[3]
        if (alpha === undefined || alpha > 0) background = colour
        behind = behind.parentElement
      }
      const [light, dark] = [
        luminance(getComputedStyle(element).color),
        luminance(background || "rgb(255, 255, 255)"),
      ].sort((a, b) => b - a)
      return (light + 0.05) / (dark + 0.05)
    })
}

/** Whether #secret-value still holds exactly this secret, without handing it to a report. */
async function stillShows(page: Page, secret: string): Promise<boolean> {
  return page.evaluate(
    (secret) =>
      document.getElementById("secret-value")?.textContent === secret &&
      !document.getElementById("secret-box")?.classList.contains("hidden"),
    secret
  )
}

const ISSUE_LABEL = "발급"
const SECRET_WARNING =
  "지금 한 번만 보입니다. 이 패널을 닫으면 다시 볼 수 없습니다."

/** The accessible description Chromium itself computes (CDP) for the one button with this
 * name: what a screen reader is handed, rather than Playwright's own reading of the DOM. */
async function axDescription(page: Page, name: string): Promise<string> {
  const cdp = await page.context().newCDPSession(page)
  try {
    const { nodes } = (await cdp.send("Accessibility.getFullAXTree")) as {
      nodes: {
        ignored: boolean
        role?: { value?: string }
        name?: { value?: string }
        description?: { value?: string }
      }[]
    }
    const buttons = nodes.filter(
      (node) =>
        !node.ignored &&
        node.role?.value === "button" &&
        node.name?.value === name
    )
    expect(buttons, `buttons named ${name}`).toHaveLength(1)
    return buttons[0].description?.value ?? ""
  } finally {
    await cdp.detach()
  }
}

for (const mode of MODES) {
  test.describe(`${mode.colorScheme} theme, ${mode.reducedMotion} motion`, () => {
    test.use({
      colorScheme: mode.colorScheme,
      reducedMotion: mode.reducedMotion,
    })

    test("while a secret is on screen 발급 is disabled and says why; nothing takes the secret away until the panel closes", async ({
      page,
      lane,
      account,
      seen,
    }) => {
      await openConsole(page, lane)
      await signIn(page, account, seen)
      const issued = await issueKey(page, seen, LOCKED_PROJECT)

      await expect(page.locator("#secret-box")).toBeVisible()
      await expect(page.locator("#issue-button")).toBeDisabled()
      await expect(page.locator(".issue-locked")).toBeVisible()
      await expect(page.locator(".issue-locked")).toHaveText(LOCKED_NOTE)
      // What a screen reader is handed (#107 review): the disabled 발급 described by the note,
      // and 복사 -- where focus went -- by the panel's warning, never by the secret.
      expect(await axDescription(page, ISSUE_LABEL)).toBe(LOCKED_NOTE)
      expect(await axDescription(page, COPY_LABEL)).toBe(SECRET_WARNING)
      await expect(page.locator("#copy-button")).toBeFocused()
      for (const selector of ADDED_TEXT)
        expect(
          await contrastOf(page, selector),
          `${selector} in the ${mode.colorScheme} theme`
        ).toBeGreaterThanOrEqual(MIN_CONTRAST)

      // A second issue, three ways: the button itself, Enter in a field, and a submission
      // made by script (the issue handler's own guard). None sends anything or touches the
      // secret.
      const issues = countRequests(page, CONSOLE_KEYS_PATH, "POST")
      await page.locator("#issue-button").click({ force: true })
      await page.press("#project", "Enter")
      await page.evaluate(() =>
        (
          document.getElementById("issue-form") as HTMLFormElement
        ).requestSubmit()
      )
      await staysEqual(async () => issues.count, 0, "a second issue was sent")
      expect(
        await stillShows(page, issued.secret),
        "the secret left the panel"
      ).toBe(true)

      // Closing gives 발급 back, the note goes with the panel, and issuing works as before.
      await page.click("#secret-close")
      await expect(page.locator("#issue-button")).toBeEnabled()
      await expect(page.locator("#issue-button")).toBeFocused()
      await expect(page.locator(".issue-locked")).toBeHidden()
      await expect(page.locator("#issue-button")).not.toHaveAttribute(
        "aria-describedby"
      )
      expect(await axDescription(page, ISSUE_LABEL)).toBe("")
      const next = await issueKey(page, seen, RELEASED_PROJECT)
      expect(next.kid).not.toBe(issued.kid)
      await expect(page.locator("#secret-box")).toBeVisible()
    })

    test("the usage note shows this origin's /v1 and the two variables, never the secret", async ({
      page,
      lane,
      account,
      seen,
    }) => {
      await openConsole(page, lane)
      await signIn(page, account, seen)
      const issued = await issueKey(page, seen, LOCKED_PROJECT)
      const baseUrl = `${lane.origin}${BASE_URL_PATH}`

      await expect(page.locator(".usage")).toBeVisible()
      await expect(page.locator("#usage-base-url")).toHaveText(baseUrl)
      const lines = await page
        .locator(".usage-env code")
        .evaluateAll((codes) => codes.map((code) => code.textContent))
      expect(lines).toEqual([
        `OPENAI_BASE_URL=${baseUrl}`,
        `OPENAI_API_KEY=${SECRET_PLACEHOLDER}`,
      ])
      await expect(page.locator(".usage")).toContainText(
        "ChatOpenAI(disable_streaming=True)"
      )
      expect(
        await page.evaluate(
          (secret) =>
            (document.querySelector(".usage")?.textContent ?? "").includes(
              secret
            ),
          issued.secret
        ),
        "the usage note repeats the secret"
      ).toBe(false)
      expect(await secretCount(page, issued.secret)).toBe(1)
    })
  })
}

test("a refused second issue names the key list instead of a direction, with a project and without", async ({
  page,
  lane,
  account,
  seen,
}) => {
  await openConsole(page, lane)
  await signIn(page, account, seen)
  for (const project of [CONFLICT_PROJECT, ""]) {
    const held = await issueKey(page, seen, project)
    await page.click("#secret-close")
    await page.fill("#project", project)
    const refused = page.waitForResponse((r) =>
      isCall(r, CONSOLE_KEYS_PATH, "POST")
    )
    await page.click("#issue-button")
    expect((await refused).status()).toBe(409)
    await expect(page.locator("#issue-error")).toHaveText(
      project
        ? `key ${held.kid}: 이미 project “${project}”에서 활성 상태입니다. 내 API key 목록에서 폐기하거나 다른 project 이름을 쓰세요.`
        : `key ${held.kid}: 이미 project 없이 활성 상태입니다. 내 API key 목록에서 폐기하거나 이번 key에 project 이름을 붙이세요.`
    )
  }
})

// --- one issue at a time (#107 review) -----------------------------------------------------------

const FIRST_PROJECT = "first"
const SECOND_PROJECT = "second"
const DOUBLE_PROJECT = "double"
const AFTER_FAILURE_PROJECT = "after-failure"
const BUSY_ELSEWHERE_PROJECT = "busy-elsewhere"
const ISSUE_FAILED = "key를 발급하지 못했습니다."
const TYPED_ELSEWHERE = "typed-while-waiting"
const OPAQUE_BASE_URL = "<게이트웨이 주소>/v1"

test("while an issue is out, a second one with another project sends nothing, and the first secret stays with no conflict sentence", async ({
  page,
  lane,
  account,
  seen,
}) => {
  await openConsole(page, lane)
  await signIn(page, account, seen)
  const issues = countRequests(page, CONSOLE_KEYS_PATH, "POST")
  const issue = await holdNext(page, CONSOLE_KEYS_PATH, "POST")
  await page.fill("#project", FIRST_PROJECT)
  await page.click("#issue-button")
  await issue.held

  // Before the first answers: another project, then the button and Enter.
  await page.fill("#project", SECOND_PROJECT)
  await page.click("#issue-button")
  await page.press("#label", "Enter")
  const answered = page.waitForResponse((r) =>
    isCall(r, CONSOLE_KEYS_PATH, "POST")
  )
  issue.release()
  const response = await answered
  expect(response.status()).toBe(201)
  const first = (await response.json()) as { kid: string; secret: string }
  seen.add(first.secret)

  await expect(page.locator("#secret-box")).toBeVisible()
  await staysEqual(async () => issues.count, 1, "a second issue was sent")
  expect(await stillShows(page, first.secret), "the first secret left").toBe(
    true
  )
  await expect(page.locator("#issue-error")).toHaveText("")
  await expect(page.locator("#key-rows tr")).toHaveCount(1)
  await expect(page.locator("#key-rows tr")).toContainText(FIRST_PROJECT)
})

test("a double click on 발급 sends one issue: the secret, and no 409 beside it", async ({
  page,
  lane,
  account,
  seen,
}) => {
  await openConsole(page, lane)
  await signIn(page, account, seen)
  const issues = countRequests(page, CONSOLE_KEYS_PATH, "POST")
  const issue = await holdNext(page, CONSOLE_KEYS_PATH, "POST")
  await page.fill("#project", DOUBLE_PROJECT)
  await page.dblclick("#issue-button")
  await issue.held
  const answered = page.waitForResponse((r) =>
    isCall(r, CONSOLE_KEYS_PATH, "POST")
  )
  issue.release()
  const response = await answered
  expect(response.status()).toBe(201)
  const issued = (await response.json()) as { secret: string }
  seen.add(issued.secret)

  await expect(page.locator("#secret-box")).toBeVisible()
  await staysEqual(async () => issues.count, 1, "the double click issued twice")
  expect(await stillShows(page, issued.secret)).toBe(true)
  await expect(page.locator("#issue-error")).toHaveText("")
})

test("an issue that got no answer lets go: the next one is sent", async ({
  page,
  lane,
  account,
  seen,
}) => {
  await openConsole(page, lane)
  await signIn(page, account, seen)
  let failNext = true
  await page.route(
    (url) => url.pathname === CONSOLE_KEYS_PATH,
    async (route) => {
      if (failNext && route.request().method() === "POST") {
        failNext = false
        await route.abort("connectionreset")
        return
      }
      await route.continue()
    }
  )
  await page.fill("#project", AFTER_FAILURE_PROJECT)
  await page.click("#issue-button")
  await expect(page.locator("#issue-error")).toHaveText(ISSUE_FAILED)
  await expect(page.locator("#secret-box")).toBeHidden()

  // The 409 arm lets go too: the refused-second-issue test issues again after one.
  const issued = await issueKey(page, seen, AFTER_FAILURE_PROJECT)
  expect(await stillShows(page, issued.secret)).toBe(true)
  await expect(page.locator("#issue-error")).toHaveText("")
})

test("an issue answering while the person types in the password form leaves their focus there", async ({
  page,
  lane,
  account,
  seen,
}) => {
  await openConsole(page, lane)
  await signIn(page, account, seen)
  await openPasswordPanel(page)
  const issue = await holdNext(page, CONSOLE_KEYS_PATH, "POST")
  await page.fill("#project", BUSY_ELSEWHERE_PROJECT)
  await page.click("#issue-button")
  await issue.held
  await page.click("#current-password")
  await page.keyboard.type(TYPED_ELSEWHERE)
  const answered = page.waitForResponse((r) =>
    isCall(r, CONSOLE_KEYS_PATH, "POST")
  )
  issue.release()
  const response = await answered
  expect(response.status()).toBe(201)
  seen.add(((await response.json()) as { secret: string }).secret)

  await expect(page.locator("#secret-box")).toBeVisible()
  await expect(page.locator("#issue-button")).toBeDisabled()
  await staysEqual(
    () => page.evaluate(() => document.activeElement?.id ?? null),
    "current-password",
    "the issue answer took focus out of the password form"
  )
  await expect(page.locator("#current-password")).toHaveValue(TYPED_ELSEWHERE)
})

test("a copy of the page opened from a file names the gateway's address, not null", async ({
  page,
  lane,
}) => {
  // The page as delivered, saved and opened from disk: an opaque origin, which serialises as
  // "null". Its own requests fail there (file: has no /console); the note is what is read.
  const delivered = await fetch(`${lane.direct}${CONSOLE_PATH}`)
  expect(delivered.ok).toBe(true)
  const directory = mkdtempSync(join(tmpdir(), "lag-console-copy-"))
  try {
    const copy = join(directory, "console.html")
    writeFileSync(copy, await delivered.text())
    await page.goto(pathToFileURL(copy).href)
    expect(await page.evaluate(() => window.origin)).toBe("null")
    await expect(page.locator("#usage-base-url")).toHaveText(OPAQUE_BASE_URL)
    await expect(page.locator("#usage-env-base-url")).toHaveText(
      OPAQUE_BASE_URL
    )
  } finally {
    rmSync(directory, { recursive: true, force: true })
  }
})
