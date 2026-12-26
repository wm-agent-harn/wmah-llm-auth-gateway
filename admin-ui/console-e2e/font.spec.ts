// The font the page is really drawn in, asked of the browser rather than read from the CSS: a
// file that arrives without the Korean glyphs falls back to a font of the host without an
// error, and that is what the console's first Pretendard file did.

import type { Page } from "@playwright/test"

import { expect, issueKey, openConsole, signIn, test } from "./fixtures.ts"

// The two files, by the name each carries inside.
const REGULAR = "Pretendard-Regular"
const SEMIBOLD = "Pretendard-SemiBold"
const PROJECT = "my-project"
const LABEL = "글꼴 시험"

/** Every font that drew text inside the first element matching `selector`. */
async function fontsOf(page: Page, selector: string) {
  const devtools = await page.context().newCDPSession(page)
  await devtools.send("DOM.enable")
  await devtools.send("CSS.enable")
  const { root } = await devtools.send("DOM.getDocument", { depth: -1 })
  const { nodeId } = await devtools.send("DOM.querySelector", {
    nodeId: root.nodeId,
    selector,
  })
  const { fonts } = await devtools.send("CSS.getPlatformFontsForNode", {
    nodeId,
  })
  await devtools.detach()
  return fonts
}

test("Korean, Latin and digits are drawn in the bundled Pretendard, in both weights", async ({
  page,
  lane,
  account,
  seen,
}) => {
  await openConsole(page, lane)
  await signIn(page, account, seen)
  await page.fill("#label", LABEL)
  await issueKey(page, seen, PROJECT)
  await page.click("#secret-close")
  await expect(page.locator("#key-rows tr")).toHaveCount(1)
  await page.evaluate(() => document.fonts.ready)

  for (const [selector, file] of [
    [".brand", SEMIBOLD], // Latin and Hangul
    ["#logout-button", REGULAR], // Hangul
    ["#key-rows td:nth-child(2)", REGULAR], // the project, Latin
    ["#key-rows td:nth-child(3)", REGULAR], // the label, Hangul
    ["#key-rows td:nth-child(5)", REGULAR], // the expiry, digits and Hangul
    ["#issue-button", SEMIBOLD], // Hangul
  ] as const) {
    const fonts = await fontsOf(page, selector)
    expect(fonts.length, `${selector}: no glyph drawn`).toBeGreaterThan(0)
    for (const font of fonts) {
      expect(font.postScriptName, selector).toBe(file)
      expect(font.isCustomFont, `${selector}: a font of the host`).toBe(true)
    }
  }
  // OPENAI_API_KEY=<방금 받은 secret>: the Latin is the host's monospace and the Hangul is not,
  // on a host whose monospace font holds none, as the lane's does.
  const sample = await fontsOf(page, ".usage-env code:last-of-type")
  expect(
    sample
      .filter((font) => font.isCustomFont)
      .map((font) => font.postScriptName)
  ).toEqual([REGULAR])
})
