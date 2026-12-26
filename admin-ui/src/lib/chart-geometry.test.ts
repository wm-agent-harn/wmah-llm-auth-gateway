import { describe, expect, it } from "vitest"

import { fittingLabels, labelWidth } from "@/lib/chart-geometry"

describe("labelWidth", () => {
  it("adds up the font's own advances at 11px, every digit as the widest", () => {
    expect(labelWidth("")).toBe(0)
    expect(labelWidth("182")).toBeCloseTo(3 * 0.62 * 11)
    expect(labelWidth("41만")).toBeCloseTo((2 * 0.62 + 0.86) * 11)
    expect(labelWidth("2.2%")).toBeCloseTo((2 * 0.62 + 0.25 + 0.85) * 11)
  })
})

describe("fittingLabels", () => {
  const centres = (count: number, step: number) =>
    Array.from({ length: count }, (_, index) => step * (index + 0.5))

  it("writes every label that has room, gap included", () => {
    expect(fittingLabels(centres(4, 24), 20, 96)).toEqual([0, 1, 2, 3])
  })

  it("leaves out evenly when neighbours would touch", () => {
    expect(fittingLabels(centres(6, 23), 20, 138)).toEqual([0, 2, 4])
  })

  it("never writes one that would be cut at an edge", () => {
    // 40 wide on 24px steps: the first is centred at 12 and the last 12 from the end.
    const xs = centres(8, 24)
    const written = fittingLabels(xs, 40, 192)
    expect(written).toEqual([1, 3, 5])
    for (const index of written) {
      expect(xs[index] - 20).toBeGreaterThanOrEqual(0)
      expect(xs[index] + 20).toBeLessThanOrEqual(192)
    }
  })

  it("writes none wider than the plot", () => {
    expect(fittingLabels([50], 120, 100)).toEqual([])
  })
})
