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
  passwordFields,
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
// A launch that has not printed its endpoint by then is not going to: fail with what it said
// rather than wait out the test.
const DEVTOOLS_TIMEOUT_MS = 30_000
const PROFILE_PREFIX = "lag-console-e2e-profile-"
const CONTROL_PREFIX = "restore-control-"
// How long Chromium gets to write the control into its session state. Measured: seconds.
const SAVE_TIMEOUT_MS = 30_000
// What each encoding of a value looks like in a file: Chromium pickles page state as UTF-16.
const ENCODINGS = ["utf8", "utf16le"] as const
const SHOWN = "text"
// The sign-in form's password field: the one the change-password switch leaves alone.
const SIGN_IN_PASSWORD = "password"

type Started = { chrome: ChildProcess; browser?: Browser }
type Launched = { browser: Browser; page: Page; chrome: ChildProcess }
type Persistent = { profile: string; launch: () => Promise<Launched> }

/** `read()`, or null when Chromium removed the file or folder after it was listed. */
function unlessRemoved<T>(read: () => T): T | null {
  try {
    return read()
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return null
    throw error
  }
}

/** Every file under `profile` holding `value`, with the encoding it was found in. The browser
 * may still be running and removing its temporary files while this walks. */
function onDisk(profile: string, value: string): string[] {
  const found: string[] = []
  const walk = (dir: string) => {
    for (const name of unlessRemoved(() => readdirSync(dir)) ?? []) {
      const path = join(dir, name)
      const stat = unlessRemoved(() => statSync(path))
      if (stat === null) continue
      if (stat.isDirectory()) walk(path)
      else if (stat.isFile()) {
        const bytes = unlessRemoved(() => readFileSync(path))
        if (bytes === null) continue
        for (const encoding of ENCODINGS)
          if (bytes.includes(Buffer.from(value, encoding)))
            found.push(`${relative(profile, path)} (${encoding})`)
      }
    }
  }
  walk(profile)
  return found
}

function devtoolsEndpoint(chrome: ChildProcess): Promise<string> {
  let stderr = ""
  return new Promise<string>((resolve, reject) => {
    const fail = (why: string) => {
      clearTimeout(timer)
      reject(new Error(`Chromium ${why}: ${stderr}`))
    }
    const timer = setTimeout(
      () => fail(`printed no DevTools endpoint in ${DEVTOOLS_TIMEOUT_MS} ms`),
      DEVTOOLS_TIMEOUT_MS
    )
    chrome.stderr?.on("data", (chunk) => {
      stderr += chunk
      const match = DEVTOOLS_LISTENING.exec(stderr)
      if (match) {
        clearTimeout(timer)
        resolve(match[1])
      }
    })
    chrome.once("error", (error) => fail(`did not start (${error.message})`))
    chrome.once("exit", () => fail("exited"))
  })
}

async function launch(
  profile: string,
  csp: CspWatch,
  started: Started[]
): Promise<Launched> {
  const chrome = spawn(
    chromium.executablePath(),
    [...CHROMIUM_FLAGS, `--user-data-dir=${profile}`, "about:blank"],
    // Its own process group, so killing it takes its renderers with it.
    { detached: true, stdio: ["ignore", "ignore", "pipe"] }
  )
  // Recorded before anything can fail, so the fixture's teardown kills it whatever happens
  // next: a browser whose launch failed half-way still has its DevTools port open.
  const entry: Started = { chrome }
  started.push(entry)
  const browser = await chromium.connectOverCDP(await devtoolsEndpoint(chrome))
  entry.browser = browser
  const context = browser.contexts()[0]
  const page = context.pages()[0] ?? (await context.newPage())
  await csp.watch(page)
  return { browser, page, chrome }
}

/** Kills the browser the way a crash or an OOM kill would: no pagehide, no clean shutdown. */
async function kill({ browser, chrome }: Started): Promise<void> {
  if (chrome.pid !== undefined && ended(chrome) === null) {
    const exited = new Promise<void>((resolve) =>
      chrome.once("exit", () => resolve())
    )
    process.kill(-chrome.pid, "SIGKILL")
    await exited
  }
  await browser?.close().catch(() => undefined)
}

// Each test's own Chromium and profile, held by a fixture rather than a try/finally in the
// test: Playwright runs a fixture's teardown after a test that failed or timed out too, with a
// timeout of its own, where a finally behind a pending await may never run. So neither the
// browser -- a process group of its own, with an unauthenticated DevTools port open -- nor
// the profile, which holds what the test typed, outlives the test.
const restoreTest = test.extend<{ persistent: Persistent }>({
  persistent: async ({ csp }, use) => {
    const profile = mkdtempSync(join(tmpdir(), PROFILE_PREFIX))
    const started: Started[] = []
    try {
      await use({ profile, launch: () => launch(profile, csp, started) })
    } finally {
      // The profile goes even if a kill fails: it holds what the test typed.
      try {
        for (const entry of started) await kill(entry).catch(() => undefined)
      } finally {
        rmSync(profile, { recursive: true, force: true })
      }
    }
  },
})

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

async function fieldState(
  page: Page,
  id: string
): Promise<{ type: string; autocomplete: string | null }> {
  return page.evaluate((id) => {
    const field = document.getElementById(id) as HTMLInputElement
    return {
      type: field.type,
      autocomplete: field.getAttribute("autocomplete"),
    }
  }, id)
}

/** What each field delivered as a password says for autocomplete, read while all are masked. */
async function tokensOf(page: Page): Promise<Map<string, string | null>> {
  const tokens = new Map<string, string | null>()
  for (const id of passwordFields(page))
    tokens.set(id, (await fieldState(page, id)).autocomplete)
  return tokens
}

/** Every field delivered as a password says "off" while it is shown as text and its own token
 * while masked; returns the ids of those shown. The fields come from the page as it loaded
 * (passwordFields), so one added later is checked without an edit here (#82). */
async function expectAutocompletes(
  page: Page,
  tokens: Map<string, string | null>
): Promise<string[]> {
  const shown: string[] = []
  for (const id of passwordFields(page)) {
    const { type, autocomplete } = await fieldState(page, id)
    if (type === SHOWN) shown.push(id)
    expect(
      autocomplete,
      `#${id} while ${type === SHOWN ? "shown" : "masked"}`
    ).toBe(type === SHOWN ? "off" : tokens.get(id))
  }
  return shown
}

restoreTest(
  "a password shown on the sign-in form never reaches Chromium's saved session",
  async ({ lane, seen, persistent }) => {
    const launched = await persistent.launch()
    const { page } = launched
    await openConsole(page, lane)
    const tokens = await tokensOf(page)
    await page.check("#login-show-password")
    expect(await expectAutocompletes(page, tokens)).toEqual([SIGN_IN_PASSWORD])
    await page.uncheck("#login-show-password")
    expect(
      await expectAutocompletes(page, tokens),
      "masked again, every field has its own token back"
    ).toEqual([])
    await page.check("#login-show-password")
    const revealed = newPassword(seen)
    await page.fill(`#${SIGN_IN_PASSWORD}`, revealed)
    await expect(page.locator(`#${SIGN_IN_PASSWORD}`)).toHaveJSProperty(
      "type",
      SHOWN
    )

    const control = await savedThenKilled(
      launched,
      persistent.profile,
      "#username"
    )

    expect(
      onDisk(persistent.profile, control).length,
      "the control is gone from disk"
    ).toBeGreaterThan(0)
    expect(
      onDisk(persistent.profile, revealed),
      "the revealed password is on disk"
    ).toEqual([])
  }
)

restoreTest(
  "a password shown on the change-password form never reaches Chromium's saved session",
  async ({ lane, account, seen, persistent }) => {
    const launched = await persistent.launch()
    const { page } = launched
    await openConsole(page, lane)
    const tokens = await tokensOf(page)
    await signIn(page, account, seen)
    await openPasswordPanel(page)
    // Typed while masked, then revealed: the value is in the field before it becomes text.
    const typed = newPassword(seen)
    await page.fill("#current-password", typed)
    await page.check("#change-show-passwords")
    const revealed = newPassword(seen)
    await page.fill("#new-password", revealed)
    // The switch shows every password field but the sign-in form's own.
    expect((await expectAutocompletes(page, tokens)).sort()).toEqual(
      passwordFields(page)
        .filter((id) => id !== SIGN_IN_PASSWORD)
        .sort()
    )

    const control = await savedThenKilled(
      launched,
      persistent.profile,
      "#label"
    )

    expect(
      onDisk(persistent.profile, control).length,
      "the control is gone from disk"
    ).toBeGreaterThan(0)
    expect(
      onDisk(persistent.profile, typed),
      "the password typed before revealing is on disk"
    ).toEqual([])
    expect(
      onDisk(persistent.profile, revealed),
      "the password typed while revealed is on disk"
    ).toEqual([])
  }
)
