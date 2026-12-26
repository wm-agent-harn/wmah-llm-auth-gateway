import { describe, expect, it } from "vitest"

import {
  AUDIT_OPENING_PERIOD_HOURS,
  PERIOD_PRESETS_HOURS,
  USAGE_OPENING_PERIOD_HOURS,
} from "@/lib/constants"
import { lastHours } from "@/lib/format"
import {
  periodLabel,
  presetChoice,
  presetLabel,
  timeZoneLabel,
} from "@/lib/period"

describe("presetLabel", () => {
  it("names whole days in days and the rest in hours", () => {
    expect(PERIOD_PRESETS_HOURS.map(presetLabel)).toEqual([
      "최근 1일",
      "최근 7일",
      "최근 30일",
    ])
    expect(presetLabel(6)).toBe("최근 6시간")
  })
})

describe("timeZoneLabel", () => {
  const now = new Date("2026-12-03T06:00:00Z")

  it("names the zone it is given, with its IANA id", () => {
    const label = timeZoneLabel(now, "Asia/Seoul")
    expect(label).toMatch(/\(Asia\/Seoul\)$/)
    expect(label.length).toBeGreaterThan("(Asia/Seoul)".length)
  })

  it("defaults to the zone the runtime resolves", () => {
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone
    expect(timeZoneLabel(now)).toContain(zone)
  })
})

describe("periodLabel", () => {
  it("is one line to the minute; the end repeats the year only when it differs", () => {
    expect(
      periodLabel({ since: "2026-12-09T18:40", until: "2026-12-16T00:05" })
    ).toMatch(/^2026\.12\.09 18:40 – 12\.16 00:05 · \S+$/)
    expect(
      periodLabel({ since: "2025-12-30T00:00", until: "2026-01-02T00:00" })
    ).toContain("2025.12.30 00:00 – 2026.01.02 00:00 · ")
  })
})

describe("presetChoice", () => {
  const now = new Date(2026, 11, 14, 9, 40)

  it("is the preset counted back from now, with the preset chosen", () => {
    expect(presetChoice(24, now)).toEqual({
      period: lastHours(24, now),
      preset: 24,
    })
  })

  it("audit opens on the last day and usage on the last week, each a preset", () => {
    expect(presetLabel(AUDIT_OPENING_PERIOD_HOURS)).toBe("최근 1일")
    expect(presetLabel(USAGE_OPENING_PERIOD_HOURS)).toBe("최근 7일")
    expect(PERIOD_PRESETS_HOURS).toContain(AUDIT_OPENING_PERIOD_HOURS)
    expect(PERIOD_PRESETS_HOURS).toContain(USAGE_OPENING_PERIOD_HOURS)
  })
})
