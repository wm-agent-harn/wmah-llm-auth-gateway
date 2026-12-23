// A page restored from the back/forward cache (#81). Runs only in the chromium-bfcache
// project: Playwright launches Chromium with --disable-back-forward-cache, and the headless
// shell keeps the cache off whatever the flags say (BackForwardCacheDisabledForDelegate,
// measured), so that project runs the full Chromium build without the flag.

import {
  expect,
  isCall,
  issueKey,
  masked,
  maskState,
  openConsole,
  openPasswordPanel,
  revealed,
  revokeDialogFor,
  signIn,
  test,
} from "./fixtures.ts"
import {
  CONSOLE_KEYS_PATH,
  FRAME_ANCESTORS_NONE,
  HEALTH_PATH,
  META_CSP,
  NO_STORE,
} from "./lane.ts"

const CACHED_PROJECT = "bfcache"

type Restored = { lagPageshowPersisted?: boolean }

test("a page back from the cache shows no secret and no password as text", async ({
  page,
  lane,
  account,
  seen,
}) => {
  const delivered = await openConsole(page, lane)
  // Decided in #83: the page itself is deliberately not no-store, so the cache can keep it --
  // a no-store page is never kept, and this would then test nothing -- while every JSON answer
  // under /console is no-store, the key list this sign-in fetches among them.
  expect(delivered.headers()["cache-control"] ?? "").not.toContain(NO_STORE)
  // Decided in #83 too: the CSP header the browser received is the page's own meta policy
  // with frame-ancestors added -- the whole policy from the first byte, not that directive
  // alone -- and the meta is still there for a copy of the page saved without its headers.
  const meta = await page.locator(META_CSP).getAttribute("content")
  expect(meta, "the page has no meta CSP").toBeTruthy()
  expect(delivered.headers()["content-security-policy"]).toBe(
    `${meta}; ${FRAME_ANCESTORS_NONE}`
  )
  await page.check("#login-show-password")
  const listed = page.waitForResponse((r) =>
    isCall(r, CONSOLE_KEYS_PATH, "GET")
  )
  await signIn(page, account, seen)
  expect((await listed).headers()["cache-control"]).toBe(NO_STORE)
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
        // 발급, disabled while the secret was up (#107), comes back with the panel gone.
        issueDisabled: (
          document.getElementById("issue-button") as HTMLButtonElement
        ).disabled,
      }),
      issued.secret
    )
  ).toEqual({
    secretLength: 0,
    secretInPage: false,
    panelHidden: true,
    issueDisabled: false,
  })
})

test("a page back from the cache is at rest: no panel, no animation left half way (#90)", async ({
  page,
  lane,
  account,
  seen,
}) => {
  await openConsole(page, lane)
  await signIn(page, account, seen)
  const issued = await issueKey(page, seen, CACHED_PROJECT)
  await expect(page.locator("#secret-box")).toBeVisible()
  // Leave while both are fresh: the panel has just appeared, the dialog has just opened, each
  // with an entrance that takes a few hundred milliseconds.
  await revokeDialogFor(page, issued.kid)
  await page.evaluate(() => {
    window.addEventListener("pageshow", (event) => {
      ;(window as Restored).lagPageshowPersisted = event.persisted
    })
  })

  await page.goto(`${lane.origin}${HEALTH_PATH}`)
  await page.goBack({ waitUntil: "commit" })
  await expect
    .poll(
      () => page.evaluate(() => (window as Restored).lagPageshowPersisted),
      { message: "the page was loaded again, not restored from the cache" }
    )
    .toBe(true)

  // The panel went with pagehide, and its animation with it, at once.
  expect(
    await page.evaluate(() => ({
      panelHidden: document
        .getElementById("secret-box")
        ?.classList.contains("hidden"),
      panelAnimations:
        document.querySelector(".secret-panel")?.getAnimations().length ?? -1,
    }))
  ).toEqual({ panelHidden: true, panelAnimations: 0 })

  // Whatever was running ends within its own duration, and the dialog rests whole.
  await expect
    .poll(
      () =>
        page.evaluate(
          () =>
            document
              .getAnimations()
              .filter((animation) => animation.playState === "running").length
        ),
      { message: "an animation is still running after the restore" }
    )
    .toBe(0)
  expect(
    await page.evaluate(() => {
      const dialog = document.getElementById(
        "revoke-dialog"
      ) as HTMLDialogElement
      const style = getComputedStyle(dialog)
      const backdrop = getComputedStyle(dialog, "::backdrop")
      return {
        open: dialog.open,
        opacity: style.opacity,
        transform: style.transform,
        backdropOpacity: backdrop.opacity,
      }
    })
  ).toEqual({
    open: true,
    opacity: "1",
    transform: "none",
    backdropOpacity: "1",
  })
})
