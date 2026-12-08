// A page restored from the back/forward cache (#81). Runs only in the chromium-bfcache
// project: Playwright launches Chromium with --disable-back-forward-cache, and the headless
// shell keeps the cache off whatever the flags say (BackForwardCacheDisabledForDelegate,
// measured), so that project runs the full Chromium build without the flag.

import {
  expect,
  issueKey,
  masked,
  maskState,
  openConsole,
  openPasswordPanel,
  revealed,
  signIn,
  test,
} from "./fixtures.ts"
import { HEALTH_PATH } from "./lane.ts"

const CACHED_PROJECT = "bfcache"

type Restored = { lagPageshowPersisted?: boolean }

test("a page back from the cache shows no secret and no password as text", async ({
  page,
  lane,
  account,
  seen,
}) => {
  const delivered = await openConsole(page, lane)
  // A no-store page is never kept for back/forward, and this would then test nothing.
  expect(delivered.headers()["cache-control"] ?? "").not.toContain("no-store")
  await page.check("#login-show-password")
  await signIn(page, account, seen)
  await openPasswordPanel(page)
  await page.check("#change-show-passwords")
  const issued = await issueKey(page, seen, CACHED_PROJECT)
  expect(await maskState(page)).toEqual(revealed(page))
  await expect(page.locator("#secret-box")).toBeVisible()
  await page.evaluate(() => {
    window.addEventListener("pageshow", (event) => {
      ;(window as Restored).lagPageshowPersisted = event.persisted
    })
  })

  await page.goto(`${lane.origin}${HEALTH_PATH}`)
  // A page restored from the cache fires no load event.
  await page.goBack({ waitUntil: "commit" })
  await expect
    .poll(
      () => page.evaluate(() => (window as Restored).lagPageshowPersisted),
      { message: "the page was loaded again, not restored from the cache" }
    )
    .toBe(true)

  expect(await maskState(page)).toEqual(masked(page))
  expect(
    await page.evaluate(
      (secret) => ({
        secretLength: (
          document.getElementById("secret-value")?.textContent ?? ""
        ).length,
        secretInPage: (document.body.textContent ?? "").includes(secret),
        panelHidden: document
          .getElementById("secret-box")
          ?.classList.contains("hidden"),
      }),
      issued.secret
    )
  ).toEqual({ secretLength: 0, secretInPage: false, panelHidden: true })
})
