// The drawing geometry the charts share, in CSS pixels, so the usage trend, the per-key
// trend and the audit histogram line up the same way. What only one chart uses stays in it.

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

const MAX_X_LABELS_WIDE = 8
const MAX_X_LABELS_NARROW = 4

/** How many x labels a chart of this width writes at most. */
export function maxXLabels(width: number): number {
  return width < CHART_NARROW_WIDTH_PX ? MAX_X_LABELS_NARROW : MAX_X_LABELS_WIDE
}
