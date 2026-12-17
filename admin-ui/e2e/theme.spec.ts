// The fonts the screens are really drawn in (#98), asked of the browser rather than read from
// the CSS: a family that is named but never arrives falls back without an error.

import type { IssuedKey } from "../src/lib/api-types.ts"
import { KEYS_PATH } from "../src/lib/constants.ts"
import {
  apiPost,
  apiSignIn,
  expect,
  signIn,
  test,
  uniqueName,
} from "./fixtures.ts"

const SANS = /^IBM Plex Sans KR/
const MONO = /^IBM Plex Mono/
const FONT_FILE = /\.woff2$/

test("Hangul and Latin are drawn in IBM Plex Sans KR and a kid in IBM Plex Mono, all from the app's own origin", async ({
  page,
  lane,
  traffic,
}) => {
  const key = await apiPost<IssuedKey>(
    await apiSignIn(lane, "bob"),
    KEYS_PATH,
    {
      owner: uniqueName("font"),
      team: "e2e-team",
      label: "글꼴 시험",
    }
  )
  const refused: string[] = []
  page.on("console", (message) => {
    if (/Content Security Policy/i.test(message.text()))
      refused.push(message.text())
  })
  await signIn(page, lane, "alice", "#/keys")
  const row = `tr[data-kid="${key.kid}"]`
  await expect(page.locator(row)).toBeVisible()
  await page.evaluate(() => document.fonts.ready)

  const devtools = await page.context().newCDPSession(page)
  await devtools.send("DOM.enable")
  await devtools.send("CSS.enable")
  const { root } = await devtools.send("DOM.getDocument", { depth: -1 })
  const fontsOf = async (selector: string) => {
    const { nodeId } = await devtools.send("DOM.querySelector", {
      nodeId: root.nodeId,
      selector,
    })
    const { fonts } = await devtools.send("CSS.getPlatformFontsForNode", {
      nodeId,
    })
    expect(fonts.length, `${selector}: no glyph drawn`).toBeGreaterThan(0)
    return fonts
  }
  for (const [selector, family] of [
    ["main h1", SANS], // 키
    [`${row} td:nth-child(1) span`, SANS], // the label, Hangul
    [`${row} td:nth-child(2)`, SANS], // the owner, Latin
    [`[data-row-trigger="${key.kid}"]`, MONO],
  ] as const) {
    for (const font of await fontsOf(selector)) {
      expect(font.familyName, selector).toMatch(family)
      expect(font.isCustomFont, `${selector}: a font of the host`).toBe(true)
    }
  }

  const sent = traffic.requests.map((request) => new URL(request.url))
  expect(sent.filter((url) => url.origin !== lane.url)).toEqual([])
  expect(sent.filter((url) => FONT_FILE.test(url.pathname))).not.toEqual([])
  expect(refused).toEqual([])
})
