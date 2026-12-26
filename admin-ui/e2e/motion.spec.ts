// The admin app's motion (#90), in a real browser, with the OS's motion setting off and with
// `reducedMotion: "reduce"` emulated. The class strings are held by
// src/components/ui/motion.test.ts; this is what they compute to on the page: a dialog that
// keeps its fade and drops its zoom, a toast that only fades, a button that names what it
// transitions. Creating one console account gives the toast something to say. Then what a press
// on the usage and audit screens moves: the segment's fill, the charts' marks, the screen.

import type { UsageTimeseries } from "../src/lib/api-types.ts"
import { USAGE_TIMESERIES_PATH } from "../src/lib/constants.ts"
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
type Motion = { lagToastStart?: Sampled[]; lagThumbSlides?: string[] }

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
    expect(transition.property).toBe("color, background-color, scale")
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

  test(`motion, ${mode}: a screen, the segment's fill and the charts' marks`, async ({
    page,
    lane,
  }) => {
    await page.emulateMedia({ reducedMotion: mode })
    // Every transition the segments' fill starts, from the page's first moment.
    await page.addInitScript(() => {
      const slides: string[] = []
      ;(window as Motion).lagThumbSlides = slides
      document.addEventListener("transitionrun", (event) => {
        if ((event.target as Element).matches('[data-slot="segment-thumb"]'))
          slides.push(event.propertyName)
      })
    })
    const slides = () =>
      page.evaluate(() => (window as Motion).lagThumbSlides?.length)
    await signIn(page, lane, "alice", "#/usage")
    await expect(page.getByTestId("key-trend-legend")).toBeVisible()
    const animation = (selector: string) =>
      page
        .locator(selector)
        .first()
        .evaluate((element) => {
          const style = getComputedStyle(element)
          return [style.animationName, style.animationDuration]
        })
    const moves = (name: string) => [
      reduced ? "fade" : name,
      `${MOTION_MODERATE_S}s`,
    ]
    expect(await animation("main .appear")).toEqual(moves("appear"))
    expect(await animation('[data-plot="requests"] g.chart-reveal')).toEqual(
      moves("chart-reveal")
    )

    // The fill is on the opening preset from the start. It slides to the segment pressed, or is
    // there at once; either way it ends on it.
    await page.evaluate(() => document.fonts.ready)
    expect(await slides(), "the fill slid in as the screen opened").toBe(0)
    const track = page.getByRole("group", { name: "기간" })
    const thumb = track.locator('[data-slot="segment-thumb"]')
    expect(
      await thumb.evaluate((element) => {
        const style = getComputedStyle(element)
        return style.transitionProperty
      })
    ).toBe(reduced ? "none" : "translate, width")
    const preset = track.getByRole("button", { name: "최근 1일" })
    await preset.click()
    await expect
      .poll(async () => {
        const [fill, segment] = [
          await thumb.boundingBox(),
          await preset.boundingBox(),
        ]
        return (["x", "y", "width", "height"] as const).every(
          (side) => Math.abs(fill![side] - segment![side]) < 1
        )
      })
      .toBe(true)
    if (reduced) expect(await slides()).toBe(0)
    else expect(await slides()).toBeGreaterThan(0)

    await page
      .getByRole("navigation", { name: "주 메뉴" })
      .getByRole("link", { name: "감사" })
      .click()
    await expect(page.getByTestId("audit-histogram")).toBeVisible()
    expect(
      await animation('[data-testid="audit-histogram"] .chart-rise')
    ).toEqual(moves("chart-rise"))
  })
}

test("a chart's marks are drawn anew for a new period, and stay through a refresh that changes a value", async ({
  page,
  lane,
}) => {
  await page.clock.setFixedTime(new Date())
  await signIn(page, lane, "alice", "#/usage")
  const marks = page.locator('[data-plot="requests"] g.chart-reveal')
  await expect(marks).toBeVisible()
  // The same element carries the mark for as long as it is not replaced.
  const kept = () =>
    marks.evaluate((element) => element.hasAttribute("data-seen"))
  await marks.evaluate((element) => element.setAttribute("data-seen", ""))

  const refresh = page.getByRole("button", { name: "새로고침" })
  await expect(refresh).toBeEnabled()
  // The refresh reads one more request in the first bucket than the backend counted.
  const total = page.getByTestId("trend-requests-total")
  const before = Number((await total.textContent())!.replaceAll(",", ""))
  await page.route(
    (url) =>
      url.pathname === USAGE_TIMESERIES_PATH &&
      !url.searchParams.has("group_by"),
    async (route) => {
      const response = await route.fetch()
      const trend = (await response.json()) as UsageTimeseries
      trend.points[0].requests += 1
      await route.fulfill({ response, json: trend })
    },
    { times: 1 }
  )
  await refresh.click()
  await expect(total).toHaveText((before + 1).toLocaleString("ko-KR"))
  expect(await kept()).toBe(true)

  await page.getByRole("button", { name: "최근 1일" }).click()
  await expect.poll(kept).toBe(false)
})
