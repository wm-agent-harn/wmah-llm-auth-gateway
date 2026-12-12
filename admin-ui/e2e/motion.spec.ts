// The admin app's motion (#90), in a real browser, with the OS's motion setting off and with
// `reducedMotion: "reduce"` emulated. The class strings are held by
// src/components/ui/motion.test.ts; this is what they compute to on the page: a dialog that
// keeps its fade and drops its zoom, a toast that only fades, a button that names what it
// transitions. Creating one console account gives the toast something to say.

import { expect, consoleName, signIn, test } from "./fixtures.ts"

const MODES = ["no-preference", "reduce"] as const

const MOTION_FAST_S = 0.11
const MOTION_MODERATE_S = 0.2
// The dialog's entrance zoom starts from this scale; reduced motion starts from the full size.
const DIALOG_ENTER_SCALE = 0.95
// A frame into a 200 ms ease-out fade, a toast is still mostly transparent.
const TOAST_FIRST_FRAME_OPACITY = 0.5
// The resting transform of the front toast: no offset, no shrink.
const TOAST_REST = "matrix(1, 0, 0, 1, 0, 0)"

type Sampled = { transform: string; opacity: string; height: number }
type Motion = { lagToastStart?: Sampled[] }

for (const mode of MODES) {
  const reduced = mode === "reduce"

  test(`motion, ${mode}: the dialog's zoom, the toast's slide and the button's transition`, async ({
    page,
    lane,
  }) => {
    await page.emulateMedia({ reducedMotion: mode })
    await signIn(page, lane, "alice", "#/accounts")

    // The button names what it transitions, on the fast token.
    const open = page.getByRole("button", { name: "계정 생성" })
    const transition = await open.evaluate((element) => {
      const style = getComputedStyle(element)
      return {
        property: style.transitionProperty,
        duration: style.transitionDuration,
      }
    })
    expect(transition.property).toBe("color, background-color, transform")
    expect(transition.duration).toBe(`${MOTION_FAST_S}s`)

    // The dialog still fades; its zoom starts from full size when reduced.
    await open.click()
    const dialog = page.getByRole("dialog", { name: "콘솔 계정 생성" })
    await expect(dialog).toBeVisible()
    const scales = await dialog.evaluate((element) => {
      const style = getComputedStyle(element)
      return {
        enter: Number(style.getPropertyValue("--tw-enter-scale")),
        fade: style.getPropertyValue("--tw-enter-opacity"),
      }
    })
    expect(scales.enter).toBe(reduced ? 1 : DIALOG_ENTER_SCALE)
    expect(Number(scales.fade), "the dialog stopped fading").toBe(0)

    // The toast: its first frame on screen, where its transition begins. (Base UI has taken
    // its starting-style attribute off by then; the computed values still start from it.)
    await page.evaluate(() => {
      const sampled: Sampled[] = []
      const first = new WeakSet<Element>()
      ;(window as Motion).lagToastStart = sampled
      const sample = () => {
        for (const toast of document.querySelectorAll('[data-slot="toast"]')) {
          if (first.has(toast)) continue
          first.add(toast)
          const style = getComputedStyle(toast)
          sampled.push({
            transform: style.transform,
            opacity: style.opacity,
            height: toast.getBoundingClientRect().height,
          })
        }
        requestAnimationFrame(sample)
      }
      requestAnimationFrame(sample)
    })
    await dialog.getByLabel("사용자명").fill(consoleName("motion"))
    await dialog.getByLabel("team").fill("e2e-team")
    await dialog.getByRole("button", { name: "생성" }).click()
    const toast = page.locator('[data-slot="toast"]')
    await expect(toast).toContainText("생성됨")
    await expect
      .poll(() => page.evaluate(() => (window as Motion).lagToastStart?.length))
      .toBeGreaterThan(0)
    const [start] = await page.evaluate(
      () => (window as Motion).lagToastStart ?? []
    )
    if (reduced) {
      expect(start.transform, "the toast slides under reduced motion").toBe(
        TOAST_REST
      )
      expect(Number(start.opacity), "the toast does not fade in").toBeLessThan(
        TOAST_FIRST_FRAME_OPACITY
      )
    } else {
      // Below its resting place by more than its own height: it slides in from off screen.
      const offset = Number(
        start.transform.split(", ").at(-1)?.replace(")", "")
      )
      expect(offset).toBeGreaterThan(start.height)
    }

    // What it transitions once it is up, and for how long.
    const timing = await toast.evaluate((element) => {
      const style = getComputedStyle(element)
      return {
        property: style.transitionProperty,
        duration: style.transitionDuration,
      }
    })
    expect(timing.property).toBe(
      reduced ? "opacity" : "transform, opacity, height"
    )
    expect(timing.duration.split(", ")[0]).toBe(`${MOTION_MODERATE_S}s`)
    for (const seconds of timing.duration.split(", ")) {
      expect(
        parseFloat(seconds),
        "a toast transition reaches 400 ms"
      ).toBeLessThan(0.4)
    }
  })
}
