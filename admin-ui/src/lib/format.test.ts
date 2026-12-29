import { describe, expect, it } from "vitest"

import { EXPIRING_SOON_DAYS } from "@/lib/constants"
import {
  formatActor,
  formatAverage,
  formatMoney,
  formatPercent,
  formatRemaining,
  formatSeconds,
  formatShort,
  formatTime,
  formatTimeAgo,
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

describe("formatTime", () => {
  it("hours and minutes on a 24-hour clock, in local time", () => {
    expect(formatTime(new Date(2026, 11, 4, 18, 5).toISOString())).toBe("18:05")
    expect(formatTime(new Date(2026, 11, 4, 0, 5).toISOString())).toBe("00:05")
  })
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

describe("formatMoney", () => {
  it.each([
    ["1", "USD 1.00"],
    ["1234.5", "USD 1,234.50"],
    // Two places from 1 up.
    ["1.005", "USD 1.01"],
    ["1.2345", "USD 1.23"],
    // Up to four below it.
    ["0.12", "USD 0.12"],
    ["0.5", "USD 0.50"],
    ["0.12345", "USD 0.1235"],
    ["0.0001", "USD 0.0001"],
    // Less than that is not nothing.
    ["0.00009999", "USD 0.0001 미만"],
    ["0.000000000001", "USD 0.0001 미만"],
    // Nothing is a price of 0.
    ["0", "USD 0"],
  ])("%s is %s", (amount, text) => {
    expect(formatMoney({ currency: "USD", amount })).toBe(text)
  })
})

describe("formatAverage and formatShort", () => {
  it("an average is whole from ten up and keeps two digits below", () => {
    expect([190.57, 2211.4, 5.714, 0.714, 0].map(formatAverage)).toEqual([
      "191",
      "2,211",
      "5.7",
      "0.71",
      "0",
    ])
  })

  it("milliseconds are told in seconds, as an average is", () => {
    expect([3000, 2890, 850, 65_400].map(formatSeconds)).toEqual([
      "3초",
      "2.9초",
      "0.85초",
      "65초",
    ])
  })

  it("a large figure is told in as few digits as it can be", () => {
    expect(
      [350, 1300, 412_000, 2_950_000, 11_550_000].map(formatShort)
    ).toEqual(["350", "1.3천", "41만", "295만", "1,155만"])
  })
})

describe("formatTimeAgo", () => {
  const now = new Date("2026-12-14T12:00:00Z")
  const before = (seconds: number) =>
    new Date(now.getTime() - seconds * 1000).toISOString()

  it.each([
    [30, "30초 전"],
    [59, "59초 전"],
    [60, "1분 전"],
    [119, "1분 전"],
    [59 * 60, "59분 전"],
    [3 * 3600 + 59, "3시간 전"],
    [25 * 3600, "1일 전"],
    [47 * 3600, "1일 전"],
    [8 * 86400, "1주 전"],
    [40 * 86400, "1개월 전"],
    [400 * 86400, "1년 전"],
  ])("%i seconds before is %s", (seconds, expected) => {
    expect(formatTimeAgo(before(seconds), now)).toBe(expected)
  })

  it("never says yesterday or last week: those name a calendar day or week", () => {
    expect(formatTimeAgo(before(25 * 3600), now)).not.toBe("어제")
    expect(formatTimeAgo(before(8 * 86400), now)).not.toBe("지난주")
  })

  it("under a second, or after now on a clock behind the server's, is now", () => {
    expect(formatTimeAgo(now.toISOString(), now)).toBe("지금")
    expect(formatTimeAgo(before(-5), now)).toBe("지금")
  })

  it("text that is not a time comes back as it is", () => {
    expect(formatTimeAgo("not a time", now)).toBe("not a time")
  })
})
