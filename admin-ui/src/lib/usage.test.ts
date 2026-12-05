import { describe, expect, it } from "vitest"

import { barPercent } from "@/lib/usage"

describe("barPercent", () => {
  it("is the share of the column's largest value", () => {
    expect(barPercent(50, 200)).toBe(25)
    expect(barPercent(200, 200)).toBe(100)
  })

  it("is empty for nothing, and never past full", () => {
    expect(barPercent(0, 200)).toBe(0)
    expect(barPercent(5, 0)).toBe(0)
    expect(barPercent(300, 200)).toBe(100)
  })
})
