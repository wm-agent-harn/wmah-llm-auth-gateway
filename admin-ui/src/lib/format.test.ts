import { describe, expect, it } from "vitest"

import { EXPIRING_SOON_DAYS } from "@/lib/constants"
import {
  formatActor,
  formatPercent,
  formatRemaining,
  isExpiringSoon,
  lastHours,
  toLocalInput,
} from "@/lib/format"

describe("isExpiringSoon", () => {
  it.each([
    [0, true],
    [EXPIRING_SOON_DAYS, true],
    [EXPIRING_SOON_DAYS + 1, false],
  ])("an active key with %i days left: %s", (days, expected) => {
    expect(isExpiringSoon({ status: "active", remaining_days: days })).toBe(
      expected
    )
  })

  it.each(["revoked", "expired", "superseded"] as const)(
    "a %s key is never highlighted",
    (status) => {
      expect(isExpiringSoon({ status, remaining_days: 1 })).toBe(false)
    }
  )
})

describe("formatRemaining", () => {
  it("names the last day", () => {
    expect(formatRemaining({ status: "active", remaining_days: 0 })).toBe(
      "오늘 만료"
    )
    expect(formatRemaining({ status: "active", remaining_days: 12 })).toBe(
      "12일 남음"
    )
    expect(formatRemaining({ status: "revoked", remaining_days: null })).toBe(
      "—"
    )
  })
})

describe("formatActor", () => {
  it("kind and id", () => {
    expect(formatActor({ kind: "admin_ui", id: "alice" })).toBe(
      "admin_ui · alice"
    )
    expect(formatActor(null)).toBe("—")
  })
})

describe("lastHours", () => {
  it("ends at the next whole minute and spans the hours asked", () => {
    const now = new Date(2026, 9, 10, 9, 30, 15)
    expect(lastHours(24, now)).toEqual({
      since: "2026-10-09T09:31",
      until: "2026-10-10T09:31",
    })
  })

  it("round-trips through datetime-local", () => {
    expect(toLocalInput(new Date(2026, 0, 2, 3, 4))).toBe("2026-01-02T03:04")
  })
})

describe("formatPercent", () => {
  it("keeps a small rate's digits instead of rounding it into another", () => {
    expect(formatPercent(0.25)).toBe("0.25%")
    expect(formatPercent(0.04)).toBe("0.04%")
  })

  it("one decimal from 1% up, none for a whole number", () => {
    expect(formatPercent(12.5)).toBe("12.5%")
    expect(formatPercent(33.333)).toBe("33.3%")
    expect(formatPercent(100)).toBe("100%")
    expect(formatPercent(0)).toBe("0%")
  })
})
