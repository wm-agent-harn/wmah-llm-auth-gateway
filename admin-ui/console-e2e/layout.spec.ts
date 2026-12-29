// The signed-in view's layout by viewport width (#94). Below the two-column breakpoint the
// columns stack, so the key table has the page's full width and a row's revoke button is in
// view without scrolling the table; from the breakpoint on, the key list and the issue form
// sit side by side. Below 700px each key row stacks into a card of its own (#107). The CSS that does it is pinned in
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
// The issue form's own placeholders (page.py), without their 「예: 」: the row a developer
// would make first.
const PROJECT = "my-project"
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

// Below the card breakpoint (page.py, @media (max-width: 699px)): a phone, the narrowest width
// WCAG reflow asks for, and the last pixel before the table comes back. And the first pixel of
// the table layout, which #94/#96 measured from there up.
const CARD_WIDTHS = [390, 320, 699] as const
const TABLE_MIN_WIDTH = 700
const PHONE_HEIGHT = 844
// WCAG 2.2 2.5.8 (AA): a pointer target at least 24 by 24 CSS px.
const MIN_TARGET = 24

/** Chromium's own accessibility tree for the page (CDP), as role -> how many unignored nodes
 * carry it, and every cell's accessible name. What a screen reader is handed, not what the DOM
 * implies: CSS display values are what can take table semantics away. */
async function tableTree(
  page: Page
): Promise<{ roles: Record<string, number>; cells: string[] }> {
  const cdp = await page.context().newCDPSession(page)
  try {
    const { nodes } = (await cdp.send("Accessibility.getFullAXTree")) as {
      nodes: {
        ignored: boolean
        role?: { value?: string }
        name?: { value?: string }
      }[]
    }
    const roles: Record<string, number> = {}
    const cells: string[] = []
    for (const node of nodes) {
      const role = node.role?.value
      if (node.ignored || !role) continue
      roles[role] = (roles[role] ?? 0) + 1
      if (role === "cell") cells.push(node.name?.value ?? "")
    }
    return { roles, cells }
  } finally {
    await cdp.detach()
  }
}

test("below 700px each key row is a card: 상태, 만료 and 폐기 are in view with no sideways scroll, and the table is still a table", async ({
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
  const row = page.locator("#key-rows tr", { hasText: issued.kid })
  const revoke = page.getByRole("button", {
    name: revokeButtonName(issued.kid),
    exact: true,
  })
  const headers = await page
    .locator(".table-scroll thead th")
    .evaluateAll((cells) => cells.map((cell) => cell.textContent ?? ""))

  for (const width of CARD_WIDTHS) {
    await page.setViewportSize({ width, height: PHONE_HEIGHT })
    await revoke.scrollIntoViewIfNeeded()
    expect(
      await row.evaluate((element) => getComputedStyle(element).display),
      `${width}px: the row is not a card`
    ).toBe("block")
    for (const [cell, what] of [
      [row.locator("td").nth(3), "상태"],
      [row.locator("td").nth(4), "만료"],
      [revoke, "폐기"],
    ] as const)
      await expect(cell, `${width}px: ${what} is clipped`).toBeInViewport({
        ratio: 1,
      })
    const box = await revoke.boundingBox()
    expect(box, `${width}px: 폐기 has no box`).not.toBeNull()
    expect(box!.width).toBeGreaterThanOrEqual(MIN_TARGET)
    expect(box!.height).toBeGreaterThanOrEqual(MIN_TARGET)
    const widths = await page.evaluate(() => {
      const scroll = document.querySelector(".table-scroll") as HTMLElement
      return {
        page: document.documentElement.scrollWidth,
        viewport: document.documentElement.clientWidth,
        table: scroll.scrollWidth,
        region: scroll.clientWidth,
      }
    })
    expect(widths.page, `${width}px: the page scrolls sideways`).toBe(
      widths.viewport
    )
    expect(
      widths.table,
      `${width}px: the key table scrolls sideways`
    ).toBeLessThanOrEqual(widths.region)
  }

  // What assistive technology is handed at a phone's width: one table, its six column headers,
  // a header row and the key's row, and six cells named by their content alone -- the column
  // names drawn in front of them are not read a second time.
  await page.setViewportSize({ width: CARD_WIDTHS[0], height: PHONE_HEIGHT })
  const tree = await tableTree(page)
  expect(tree.roles["table"], "the table is no longer a table").toBe(1)
  expect(tree.roles["columnheader"]).toBe(headers.length)
  expect(tree.roles["row"]).toBe(2)
  expect(tree.cells).toHaveLength(headers.length)
  expect(tree.cells[0]).toBe(issued.kid)
  expect(tree.cells[1]).toBe(PROJECT)
  expect(tree.cells[2]).toBe(LABEL)
  // The first three are exact above; the rest must not carry their column's name either.
  for (const index of [3, 4, 5])
    expect(
      tree.cells[index].startsWith(headers[index]),
      `cell ${index} is read with its column name in front: ${tree.cells[index]}`
    ).toBe(false)
  // On screen the header row is gone (one clipped pixel, the visually-hidden way).
  const hiddenHeader = await page.locator(".table-scroll thead").boundingBox()
  expect(hiddenHeader!.height).toBeLessThanOrEqual(1)

  // From 700px the row is a table row again, under a header row on screen (#94/#96).
  await page.setViewportSize({ width: TABLE_MIN_WIDTH, height: PHONE_HEIGHT })
  expect(
    await row.evaluate((element) => getComputedStyle(element).display)
  ).toBe("table-row")
  const header = await page.locator(".table-scroll thead").boundingBox()
  expect(
    header!.height,
    "700px: the header row is not on screen"
  ).toBeGreaterThan(1)
  await expect(revoke, "700px: 폐기 is clipped").toBeInViewport({ ratio: 1 })
})
