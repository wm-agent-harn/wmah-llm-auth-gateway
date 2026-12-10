// A password shown as text never reaches the session state Chromium keeps on disk (#83).
//
// Measured before the fix (Chromium 153, a persistent profile, the browser killed with
// SIGKILL): a password typed into a field revealed by 「비밀번호 표시」 was in the profile's
// Sessions/ file within seconds, in UTF-16 -- the state Chromium uses to restore a crashed or
// restarted browser. A killed browser never fires pagehide, so masking again on the way out
// cannot help. The page now marks each field autocomplete="off" while it is shown, and
// Chromium leaves such a field out of that state.
//
// Each test runs the full Chromium build itself, with a profile of its own in a temp dir, and
// drives it over CDP: a Playwright-launched browser has no profile on disk, and could only be
// closed, never killed. The probe has a positive control: an ordinary text field, typed AFTER
// the revealed password, has to be found on disk first. That proves the probe can see a
// value at all, and that the state it found was saved after the password was typed. Only then
// is the browser killed and the password looked for, as UTF-8 and as UTF-16.

import { spawn, type ChildProcess } from "node:child_process"
import { randomUUID } from "node:crypto"
import {
  mkdtempSync,
  readdirSync,
  readFileSync,
  rmSync,
  statSync,
} from "node:fs"
import { tmpdir } from "node:os"
import { join, relative } from "node:path"

import { chromium, type Browser, type Page } from "@playwright/test"

import { ended } from "../e2e-shared/infra.ts"
import { POLL_INTERVAL_MS } from "../e2e-shared/lane.ts"
import {
  expect,
  newPassword,
  openConsole,
  openPasswordPanel,
  signIn,
  test,
  type CspWatch,
} from "./fixtures.ts"

// The full Chromium build in new headless mode, which keeps a profile on disk like a headed
// browser (measured: Default/Sessions/Session_* is written). --remote-debugging-port=0 picks a
// free port and prints it on stderr; the rest keeps a fresh profile from prompting.
const CHROMIUM_FLAGS = [
  "--headless=new",
  "--remote-debugging-port=0",
  "--no-first-run",
  "--no-default-browser-check",
  "--password-store=basic",
  "--no-sandbox",
]
const DEVTOOLS_LISTENING = /DevTools listening on (ws:\/\/\S+)/
const PROFILE_PREFIX = "lag-console-e2e-profile-"
const CONTROL_PREFIX = "restore-control-"
// How long Chromium gets to write the control into its session state. Measured: seconds.
const SAVE_TIMEOUT_MS = 30_000
// What each encoding of a value looks like in a file: Chromium pickles page state as UTF-16.
const ENCODINGS = ["utf8", "utf16le"] as const

type Launched = { browser: Browser; page: Page; chrome: ChildProcess }

/** Every file under `profile` holding `value`, with the encoding it was found in. */
function onDisk(profile: string, value: string): string[] {
  const found: string[] = []
  const walk = (dir: string) => {
    for (const name of readdirSync(dir)) {
      const path = join(dir, name)
      let stat
      try {
        stat = statSync(path)
      } catch {
        continue // a file Chromium removed between the listing and this read
      }
      if (stat.isDirectory()) walk(path)
      else if (stat.isFile()) {
        const bytes = readFileSync(path)
        for (const encoding of ENCODINGS)
          if (bytes.includes(Buffer.from(value, encoding)))
            found.push(`${relative(profile, path)} (${encoding})`)
      }
    }
  }
  walk(profile)
  return found
}

async function launch(profile: string, csp: CspWatch): Promise<Launched> {
  const chrome = spawn(
    chromium.executablePath(),
    [...CHROMIUM_FLAGS, `--user-data-dir=${profile}`, "about:blank"],
    // Its own process group, so killing it takes its renderers with it.
    { detached: true, stdio: ["ignore", "ignore", "pipe"] }
  )
  let stderr = ""
  const endpoint = await new Promise<string>((resolve, reject) => {
    chrome.stderr?.on("data", (chunk) => {
      stderr += chunk
      const match = DEVTOOLS_LISTENING.exec(stderr)
      if (match) resolve(match[1])
    })
    chrome.once("exit", () => reject(new Error(`Chromium exited: ${stderr}`)))
  })
  const browser = await chromium.connectOverCDP(endpoint)
  const context = browser.contexts()[0]
  const page = context.pages()[0] ?? (await context.newPage())
  await csp.watch(page)
  return { browser, page, chrome }
}

/** Kills the browser the way a crash or an OOM kill would: no pagehide, no clean shutdown. */
async function kill({ browser, chrome }: Launched): Promise<void> {
  if (chrome.pid !== undefined && ended(chrome) === null) {
    const exited = new Promise<void>((resolve) =>
      chrome.once("exit", () => resolve())
    )
    process.kill(-chrome.pid, "SIGKILL")
    await exited
  }
  await browser.close().catch(() => undefined)
}

/** Types the control after the password, waits until Chromium has saved it, then kills. */
async function savedThenKilled(
  launched: Launched,
  profile: string,
  controlField: string
): Promise<string> {
  const control = `${CONTROL_PREFIX}${randomUUID()}`
  await launched.page.fill(controlField, control)
  await expect
    .poll(() => onDisk(profile, control).length, {
      message:
        "Chromium never saved the control: this probe cannot see a value",
      timeout: SAVE_TIMEOUT_MS,
      intervals: [POLL_INTERVAL_MS],
    })
    .toBeGreaterThan(0)
  await kill(launched)
  return control
}

async function autocompleteOf(page: Page, id: string): Promise<string | null> {
  return page.evaluate(
    (id) => document.getElementById(id)?.getAttribute("autocomplete") ?? null,
    id
  )
}

test("a password shown on the sign-in form never reaches Chromium's saved session", async ({
  lane,
  csp,
  seen,
}) => {
  const profile = mkdtempSync(join(tmpdir(), PROFILE_PREFIX))
  let launched: Launched | null = null
  try {
    launched = await launch(profile, csp)
    const { page } = launched
    await openConsole(page, lane)
    const token = await autocompleteOf(page, "password")
    await page.check("#login-show-password")
    expect(await autocompleteOf(page, "password")).toBe("off")
    await page.uncheck("#login-show-password")
    expect(
      await autocompleteOf(page, "password"),
      "masked again, its own token back"
    ).toBe(token)
    await page.check("#login-show-password")
    const revealed = newPassword(seen)
    await page.fill("#password", revealed)
    await expect(page.locator("#password")).toHaveJSProperty("type", "text")

    const control = await savedThenKilled(launched, profile, "#username")

    expect(
      onDisk(profile, control).length,
      "the control is gone from disk"
    ).toBeGreaterThan(0)
    expect(
      onDisk(profile, revealed),
      "the revealed password is on disk"
    ).toEqual([])
  } finally {
    if (launched !== null) await kill(launched)
    rmSync(profile, { recursive: true, force: true })
  }
})

test("a password shown on the change-password form never reaches Chromium's saved session", async ({
  lane,
  csp,
  account,
  seen,
}) => {
  const profile = mkdtempSync(join(tmpdir(), PROFILE_PREFIX))
  let launched: Launched | null = null
  try {
    launched = await launch(profile, csp)
    const { page } = launched
    await openConsole(page, lane)
    await signIn(page, account, seen)
    await openPasswordPanel(page)
    // Typed while masked, then revealed: the value is in the field before it becomes text.
    const typed = newPassword(seen)
    await page.fill("#current-password", typed)
    await page.check("#change-show-passwords")
    const revealed = newPassword(seen)
    await page.fill("#new-password", revealed)
    for (const id of [
      "current-password",
      "new-password",
      "new-password-confirm",
    ])
      expect(await autocompleteOf(page, id), `#${id} while shown`).toBe("off")

    const control = await savedThenKilled(launched, profile, "#label")

    expect(
      onDisk(profile, control).length,
      "the control is gone from disk"
    ).toBeGreaterThan(0)
    expect(
      onDisk(profile, typed),
      "the password typed before revealing is on disk"
    ).toEqual([])
    expect(
      onDisk(profile, revealed),
      "the password typed while revealed is on disk"
    ).toEqual([])
  } finally {
    if (launched !== null) await kill(launched)
    rmSync(profile, { recursive: true, force: true })
  }
})
