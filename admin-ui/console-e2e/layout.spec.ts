// The signed-in view's layout by viewport width (#94). Below the two-column breakpoint the
// columns stack, so the key table has the page's full width and a row's revoke button is in
// view without scrolling the table; from the breakpoint on, the key list and the issue form
// sit side by side. The CSS that does it is pinned in
// tests/security/test_console_page_presentation.py; this is what it comes to on the page,
// with a row as ordinary as the form's own placeholders make it.

import type { Page } from "@playwright/test"

import { expect, issueKey, openConsole, signIn, test } from "./fixtures.ts"
import { revokeButtonName } from "./lane.ts"

// The widths where the columns stack: one inside the range, and the last pixel before the
// breakpoint (page.py, @media (min-width: 1280px)).
const STACKED_WIDTHS = [1100, 1279] as const
const TWO_COLUMN_MIN_WIDTH = 1280
const VIEWPORT_HEIGHT = 900
// The issue form's own placeholders (page.py): the row a developer would make first.
const PROJECT = "wmah-agent"
const LABEL = "로컬 개발"

type Box = { left: number; right: number; top: number; bottom: number }

/** The two column cells of the signed-in view, as laid out now. */
async function columnBoxes(page: Page): Promise<Box[]> {
  return page.locator(".columns > *").evaluateAll((cells) =>
    cells.map((cell) => {
      const { left, right, top, bottom } = cell.getBoundingClientRect()
      return { left, right, top, bottom }
    })
  )
}

test("below 1280px the columns stack and a key row's 폐기 is in view without a table scroll; from 1280px they sit side by side", async ({
  page,
  lane,
  account,
  seen,
}) => {
  await openConsole(page, lane)
  await signIn(page, account, seen)
  await page.fill("#label", LABEL)
  const issued = await issueKey(page, seen, PROJECT)
  await page.click("#secret-close")
  const revoke = page.getByRole("button", {
    name: revokeButtonName(issued.kid),
    exact: true,
  })
  const tableScroll = page.locator(".table-scroll")

  for (const width of STACKED_WIDTHS) {
    await page.setViewportSize({ width, height: VIEWPORT_HEIGHT })
    const [left, right] = await columnBoxes(page)
    expect(
      right.top,
      `${width}px: the columns sit side by side`
    ).toBeGreaterThanOrEqual(left.bottom)
    const scroll = await tableScroll.evaluate((element) => ({
      scrollWidth: element.scrollWidth,
      clientWidth: element.clientWidth,
    }))
    expect(
      scroll.scrollWidth,
      `${width}px: the key table scrolls sideways inside .table-scroll`
    ).toBeLessThanOrEqual(scroll.clientWidth)
    await expect(revoke, `${width}px: 폐기 is clipped`).toBeInViewport({
      ratio: 1,
    })
    expect(
      await page.evaluate(
        () =>
          document.documentElement.scrollWidth <=
          document.documentElement.clientWidth
      ),
      `${width}px: the page scrolls sideways`
    ).toBe(true)
  }

  await page.setViewportSize({
    width: TWO_COLUMN_MIN_WIDTH,
    height: VIEWPORT_HEIGHT,
  })
  const [left, right] = await columnBoxes(page)
  expect(right.top, "1280px: the columns stack").toBe(left.top)
  expect(right.left, "1280px: the columns overlap").toBeGreaterThanOrEqual(
    left.right
  )
})
