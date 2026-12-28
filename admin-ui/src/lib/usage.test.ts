import { describe, expect, it } from "vitest"

import type { Money, UsageCounts } from "@/lib/api-types"
import { barPercent, costText } from "@/lib/usage"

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

describe("costText", () => {
  const USD = { currency: "USD", amount: "0.12" }
  const EUR = { currency: "EUR", amount: "3.4" }
  const counts = (
    cost: Money[],
    unpriced_requests: number,
    unmeasured_requests: number
  ): UsageCounts => ({
    requests: 1300,
    successes: 1300,
    total_tokens: 100,
    cost,
    unpriced_requests,
    unmeasured_requests,
  })

  it.each([
    ["every request has an amount", [USD], 0, 0, "USD 0.12", null],
    ["some have none", [USD], 1200, 3, "USD 0.12", "1,203건 제외"],
    ["none has a price", [], 12, 0, "단가 없음", null],
    ["none has a price or tokens", [], 12, 3, "단가 없음", null],
    ["none has tokens", [], 0, 3, "토큰 기록 없음", null],
    ["the provider answered none", [], 0, 0, "—", null],
  ])("a row where %s", (_case, cost, unpriced, unmeasured, line, note) => {
    expect(costText(counts(cost, unpriced, unmeasured))).toEqual({
      lines: [line],
      note,
    })
  })

  it("gives each currency a line", () => {
    expect(costText(counts([EUR, USD], 0, 0)).lines).toEqual([
      "EUR 3.40",
      "USD 0.12",
    ])
  })

  // The note wraps between its reasons, never inside one.
  it.each([
    [[USD], 0, 0, "USD 0.12", null],
    [
      [USD],
      12,
      3,
      "USD 0.12",
      "15건 제외: 단가\u00a0없음\u00a012, 토큰\u00a0기록\u00a0없음\u00a03",
    ],
    // A reason with no request is not named.
    [[USD], 0, 3, "USD 0.12", "3건 제외: 토큰\u00a0기록\u00a0없음\u00a03"],
    [[], 1200, 0, "단가 없음", "1,200건 제외: 단가\u00a0없음\u00a01,200"],
    [[], 0, 0, "—", null],
  ])(
    "the total of %o without %i and %i says why",
    (cost, unpriced, unmeasured, line, note) => {
      expect(
        costText(counts(cost, unpriced, unmeasured), { reasons: true })
      ).toEqual({ lines: [line], note })
    }
  )
})
