// The drawing geometry and the label fitting the charts share, in CSS pixels. What only one
// chart uses stays in it.

import { CHART_NARROW_WIDTH_PX } from "@/lib/constants"

// Room left of the plot for the y tick labels.
export const PLOT_LEFT_PX = 52
// Room above the highest tick, so its line and label are not cut.
export const PLOT_PAD_TOP_PX = 10
// The x axis band under the plot.
export const X_AXIS_HEIGHT_PX = 22
// The dot at a line's last value: 8px across, inside a 2px ring of the surface.
export const END_DOT_RADIUS_PX = 4
// The dot where the crosshair meets a line.
export const MARKER_RADIUS_PX = 3.5

// The room kept between two neighbouring labels.
const LABEL_GAP_PX = 4
// Chart text is drawn at this size (text-[11px]).
const LABEL_FONT_PX = 11
// How far Pretendard (400) moves on per character, in em: what the widest digit, the marks of
// a number or a date, and a Hangul syllable take.
const DIGIT_EM = 0.62
const HANGUL_EM = 0.86
const MARK_EM: Record<string, number> = {
  ".": 0.25,
  ",": 0.26,
  "/": 0.33,
  "%": 0.85,
  " ": 0.25,
}

/** The width of a chart label at most, from the font's own advances: known before the font has
 * loaded, so a layout decided by it does not change when the font arrives. */
export function labelWidth(text: string): number {
  let em = 0
  for (const char of text)
    em += /\d/.test(char) ? DIGIT_EM : (MARK_EM[char] ?? HANGUL_EM)
  return em * LABEL_FONT_PX
}

/** Which labels, each `widest` wide at most and centred on its x, can be written between 0
 * and `width` without touching or being cut: from the left, every one that still has room. */
export function fittingLabels(
  xs: readonly number[],
  widest: number,
  width: number
): number[] {
  const indexes: number[] = []
  let free = 0
  xs.forEach((x, index) => {
    if (x - widest / 2 < free || x + widest / 2 > width) return
    indexes.push(index)
    free = x + widest / 2 + LABEL_GAP_PX
  })
  return indexes
}

const MAX_X_LABELS_WIDE = 8
const MAX_X_LABELS_NARROW = 4

/** How many x labels a chart of this width writes at most. */
export function maxXLabels(width: number): number {
  return width < CHART_NARROW_WIDTH_PX ? MAX_X_LABELS_NARROW : MAX_X_LABELS_WIDE
}
