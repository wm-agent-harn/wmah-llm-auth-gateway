// The console's motion (#90), judged in a real browser, in both modes: with the OS's
// motion setting off and with `reducedMotion: "reduce"` emulated. The rules themselves are in
// tests/security/test_console_page_motion.py; this is what they come to on the page.
//
// A 200 ms animation is over before a second round trip to the browser, so a mid-way frame is
// taken inside one page.evaluate: the animation is paused at half its time and the computed
// style read there, which is deterministic. What the real flow starts is read from the
// animationstart events a recorder captured while the spec clicked.

import type { Page } from "@playwright/test"

import {
  expect,
  issueKey,
  openConsole,
  revokeDialogFor,
  signIn,
  test,
} from "./fixtures.ts"
import { LOGIN_FAILED } from "./lane.ts"

const MODES = ["no-preference", "reduce"] as const
type Mode = (typeof MODES)[number]

const PROJECT = "motion"
const MOTION_MODERATE_MS = 200
const MOTION_FAST_MS = 110
// The press nudge: a button's rest is no transform, pressed it sits one CSS pixel lower.
const PRESSED = "matrix(1, 0, 0, 1, 0, 1)"

type Recorded = { name: string; target: string; pseudo: string }
type Motion = { lagMotion?: Recorded[] }

/** Records every CSS animation that starts on the page from here on. */
async function record(page: Page): Promise<void> {
  await page.evaluate(() => {
    const seen: Recorded[] = []
    ;(window as Motion).lagMotion = seen
    document.addEventListener(
      "animationstart",
      (event) => {
        const target = event.target as Element
        seen.push({
          name: event.animationName,
          target: target.id || target.className || target.tagName,
          pseudo: event.pseudoElement,
        })
      },
      true
    )
  })
}

const recorded = (page: Page) =>
  page.evaluate(() => (window as Motion).lagMotion ?? [])

type Frame = {
  name: string
  duration: number
  opacity: number
  transform: string
}

// How a mid-way frame starts the animation it reads. Named, not passed as code: the page's
// CSP refuses eval, and a refusal fails the spec.
type Restart = "open-dialog" | "show-panel" | "show-line"

/** Starts the animation `restart` names on `selector` (or its ::backdrop), pauses each at half
 * its time and reads what the element looks like there. All in one turn of the page. */
async function midFrames(
  page: Page,
  selector: string,
  restart: Restart
): Promise<{ element: Frame[]; backdrop: Frame[] }> {
  return page.evaluate(
    ({ selector, restart }) => {
      const element = document.querySelector(selector) as HTMLElement
      if (restart === "open-dialog") {
        ;(element as HTMLDialogElement).showModal()
      } else if (restart === "show-panel") {
        // Hidden, flushed so the style change registers, shown again.
        const box = document.getElementById("secret-box")!
        box.classList.add("hidden")
        void getComputedStyle(element).animationName
        box.classList.remove("hidden")
      } else {
        const text = element.textContent ?? ""
        element.textContent = ""
        void getComputedStyle(element).animationName
        element.textContent = text
      }
      const frames = (pseudo: string | null) =>
        document
          .getAnimations()
          .filter(
            (animation) =>
              animation instanceof CSSAnimation &&
              (animation.effect as KeyframeEffect).target === element &&
              (animation.effect as KeyframeEffect).pseudoElement === pseudo
          )
          .map((animation) => {
            const duration = Number(
              (animation.effect as KeyframeEffect).getComputedTiming().duration
            )
            animation.pause()
            animation.currentTime = duration / 2
            const style = getComputedStyle(element, pseudo ?? undefined)
            return {
              name: (animation as CSSAnimation).animationName,
              duration,
              opacity: Number(style.opacity),
              transform: style.transform,
            }
          })
      return { element: frames(null), backdrop: frames("::backdrop") }
    },
    { selector, restart }
  )
}

/** The scale in a `matrix(s, 0, 0, s, 0, 0)`, or 1 for `none`. */
function scaleOf(transform: string): number {
  if (transform === "none") return 1
  const match = /^matrix\(([\d.]+), 0, 0, ([\d.]+), 0, 0\)$/.exec(transform)
  expect(match, `${transform} is not a plain scale`).not.toBeNull()
  return Number(match![1])
}

for (const mode of MODES) {
  const reduced: boolean = (mode as Mode) === "reduce"

  test.describe(`motion, ${mode}`, () => {
    test.beforeEach(async ({ page }) => {
      await page.emulateMedia({ reducedMotion: mode })
    })

    test("the revoke dialog fades in and, unless reduced, grows from a slight scale", async ({
      page,
      lane,
      account,
      seen,
    }) => {
      await openConsole(page, lane)
      await signIn(page, account, seen)
      const issued = await issueKey(page, seen, PROJECT)
      await page.click("#secret-close")
      await record(page)
      await revokeDialogFor(page, issued.kid)

      // What the real click started: the dialog's entrance and the backdrop's fade.
      // (animationstart is dispatched with the next frame, so it is polled for.)
      await expect
        .poll(() => recorded(page))
        .toContainEqual({
          name: reduced ? "motion-fade-in" : "motion-dialog-in",
          target: "revoke-dialog",
          pseudo: "",
        })
      await expect
        .poll(() => recorded(page))
        .toContainEqual({
          name: "motion-fade-in",
          target: "revoke-dialog",
          pseudo: "::backdrop",
        })
      await page.click("#revoke-cancel")
      await expect(page.locator("#revoke-dialog")).toHaveJSProperty(
        "open",
        false
      )
      expect(
        await page.evaluate(
          () => document.getElementById("revoke-dialog")!.getAnimations().length
        ),
        "a closed dialog still has an animation"
      ).toBe(0)

      // Half way through a fresh opening.
      const mid = await midFrames(page, "#revoke-dialog", "open-dialog")
      expect(mid.element).toHaveLength(1)
      const [frame] = mid.element
      expect(frame.name).toBe(reduced ? "motion-fade-in" : "motion-dialog-in")
      expect(frame.duration).toBe(MOTION_MODERATE_MS)
      expect(frame.opacity).toBeGreaterThan(0)
      expect(frame.opacity).toBeLessThan(1)
      if (reduced) {
        expect(frame.transform, "the dialog moves under reduced motion").toBe(
          "none"
        )
      } else {
        expect(scaleOf(frame.transform)).toBeGreaterThan(0.96)
        expect(scaleOf(frame.transform)).toBeLessThan(1)
      }
      // The backdrop only fades, in either mode.
      expect(mid.backdrop).toHaveLength(1)
      expect(mid.backdrop[0].name).toBe("motion-fade-in")
      expect(mid.backdrop[0].opacity).toBeGreaterThan(0)
      expect(mid.backdrop[0].opacity).toBeLessThan(1)
      expect(mid.backdrop[0].transform).toBe("none")

      // It still appears and disappears, and rests untouched.
      await page.evaluate(() =>
        document
          .getElementById("revoke-dialog")!
          .getAnimations()
          .forEach((a) => a.finish())
      )
      const rest = await page.evaluate(() => {
        const style = getComputedStyle(
          document.getElementById("revoke-dialog")!
        )
        return { opacity: style.opacity, transform: style.transform }
      })
      expect(rest).toEqual({ opacity: "1", transform: "none" })
      await page.click("#revoke-cancel")
      await expect(page.locator("#revoke-dialog")).not.toBeVisible()
    })

    test("the secret panel fades in and, unless reduced, rises a little; closing leaves nothing running", async ({
      page,
      lane,
      account,
      seen,
    }) => {
      await openConsole(page, lane)
      await signIn(page, account, seen)
      await record(page)
      await issueKey(page, seen, PROJECT)
      await expect(page.locator("#secret-box")).toBeVisible()
      await expect
        .poll(() => recorded(page))
        .toContainEqual({
          name: reduced ? "motion-fade-in" : "motion-rise-in",
          target: "secret-panel",
          pseudo: "",
        })

      // Half way through the panel appearing again: hidden, flushed, shown.
      const mid = await midFrames(page, ".secret-panel", "show-panel")
      expect(mid.element).toHaveLength(1)
      const [frame] = mid.element
      expect(frame.name).toBe(reduced ? "motion-fade-in" : "motion-rise-in")
      expect(frame.duration).toBe(MOTION_MODERATE_MS)
      expect(frame.opacity).toBeGreaterThan(0)
      expect(frame.opacity).toBeLessThan(1)
      if (reduced) {
        expect(frame.transform, "the panel moves under reduced motion").toBe(
          "none"
        )
      } else {
        expect(frame.transform).toMatch(/^matrix\(1, 0, 0, 1, 0, [\d.]+\)$/)
      }

      // Closing hides it and takes the animation with it.
      await page.click("#secret-close")
      await expect(page.locator("#secret-box")).toBeHidden()
      expect(
        await page.evaluate(
          () => document.querySelector(".secret-panel")!.getAnimations().length
        ),
        "a hidden panel still has an animation"
      ).toBe(0)
    })

    test("an error line fades in and never moves; a pressed button nudges unless reduced", async ({
      page,
      lane,
    }) => {
      await openConsole(page, lane)
      await record(page)
      await page.fill("#username", "nobody")
      await page.fill("#password", "not-a-password-for-anybody")
      await page.click("#login-button")
      await expect(page.locator("#login-error")).toHaveText(LOGIN_FAILED)
      await expect
        .poll(() => recorded(page))
        .toContainEqual({
          name: "motion-fade-in",
          target: "login-error",
          pseudo: "",
        })
      const fade = await midFrames(page, "#login-error", "show-line")
      expect(fade.element).toHaveLength(1)
      expect(fade.element[0].duration).toBe(MOTION_FAST_MS)
      expect(fade.element[0].opacity).toBeGreaterThan(0)
      expect(fade.element[0].opacity).toBeLessThan(1)
      expect(fade.element[0].transform).toBe("none")

      // The button: colours transition on the fast token, and the press is the only movement.
      const button = page.locator("#login-button")
      const timing = await button.evaluate((element) => {
        const style = getComputedStyle(element)
        return {
          property: style.transitionProperty,
          duration: style.transitionDuration,
        }
      })
      expect(timing.property).toBe("color, background-color, transform")
      expect(timing.duration).toBe(`${MOTION_FAST_MS / 1000}s`)
      await button.hover()
      await page.mouse.down()
      const settled = (): Promise<string> =>
        button.evaluate(async (element) => {
          await Promise.all(element.getAnimations().map((a) => a.finished))
          return getComputedStyle(element).transform
        })
      const pressed = await settled()
      await page.mouse.move(0, 0)
      await page.mouse.up()
      expect(pressed).toBe(reduced ? "none" : PRESSED)
      expect(await settled(), "a released button stays pressed").toBe("none")
    })
  })
}
