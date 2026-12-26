import { describe, expect, it } from "vitest"

import { auditHistogramParams, EMPTY_AUDIT_FILTERS } from "@/lib/api"
import type { UsageSeries } from "@/lib/api-types"
import {
  assignTones,
  averagePerBucket,
  axisTicks,
  bucketEnd,
  bucketLabel,
  bucketRangeLabel,
  bucketsKey,
  errorRatePercent,
  histogramBucket,
  KEY_SERIES_TONES,
  labelledIndexes,
  lastValueIndex,
  linePath,
  narrowPeriod,
  niceCeiling,
  peakIndex,
  periodHours,
  requestsByStart,
  seriesLabel,
  seriesTone,
  successRatePercent,
  usageBucket,
  usageTotals,
} from "@/lib/charts"
import {
  HOURLY_BUCKET_MAX_HOURS,
  KEY_TREND_TOP,
  MAX_CHART_BUCKETS,
  SIX_HOUR_BUCKET_MAX_DAYS,
} from "@/lib/constants"
import { lastHours, toLocalInput } from "@/lib/format"

const NOW = new Date(2026, 11, 3, 15, 0)

function hoursBack(hours: number) {
  return lastHours(hours, NOW)
}

describe("chart buckets", () => {
  it("hours up to two days, then days for usage", () => {
    expect(periodHours(hoursBack(24))).toBe(24)
    expect(usageBucket(hoursBack(HOURLY_BUCKET_MAX_HOURS))).toBe("hour")
    expect(usageBucket(hoursBack(HOURLY_BUCKET_MAX_HOURS + 1))).toBe("day")
  })

  it("hours, six hours up to two weeks, then days for the histogram", () => {
    expect(histogramBucket(hoursBack(HOURLY_BUCKET_MAX_HOURS))).toBe("hour")
    expect(histogramBucket(hoursBack(HOURLY_BUCKET_MAX_HOURS + 1))).toBe("6h")
    expect(histogramBucket(hoursBack(SIX_HOUR_BUCKET_MAX_DAYS * 24))).toBe("6h")
    expect(histogramBucket(hoursBack(SIX_HOUR_BUCKET_MAX_DAYS * 24 + 1))).toBe(
      "day"
    )
  })

  it("draws nothing for a period whose days the backend would refuse", () => {
    const tooLong = hoursBack(MAX_CHART_BUCKETS * 24)
    expect(usageBucket(tooLong)).toBeNull()
    expect(histogramBucket(tooLong)).toBeNull()
  })
})

describe("bucketEnd and narrowPeriod", () => {
  it("a fixed bucket ends its hours later, a day at the next midnight", () => {
    const start = new Date(2026, 11, 3, 6, 0)
    expect(bucketEnd(start, "6h")).toEqual(new Date(2026, 11, 3, 12, 0))
    expect(bucketEnd(start, "hour")).toEqual(new Date(2026, 11, 3, 7, 0))
    expect(bucketEnd(new Date(2026, 11, 3), "day")).toEqual(
      new Date(2026, 11, 4)
    )
  })

  it("narrows to the bucket, clipped to the period it came from", () => {
    const period = {
      since: "2026-12-03T05:30",
      until: "2026-12-03T14:00",
    }
    expect(
      narrowPeriod(
        period,
        new Date(2026, 11, 3, 0, 0),
        new Date(2026, 11, 3, 6, 0)
      )
    ).toEqual({ since: "2026-12-03T05:30", until: "2026-12-03T06:00" })
    expect(
      narrowPeriod(
        period,
        new Date(2026, 11, 3, 6, 0),
        new Date(2026, 11, 3, 12, 0)
      )
    ).toEqual({
      since: toLocalInput(new Date(2026, 11, 3, 6, 0)),
      until: toLocalInput(new Date(2026, 11, 3, 12, 0)),
    })
  })

  it("a bucket outside the period narrows to nothing, never to an inverted period", () => {
    // A column of the last search, drawn while the next one loads, clicked.
    const period = { since: "2026-12-03T05:30", until: "2026-12-03T14:00" }
    expect(
      narrowPeriod(
        period,
        new Date(2026, 11, 2, 6, 0),
        new Date(2026, 11, 2, 12, 0)
      )
    ).toBeNull()
    expect(
      narrowPeriod(
        period,
        new Date(2026, 11, 3, 14, 0),
        new Date(2026, 11, 3, 15, 0)
      )
    ).toBeNull()
  })
})

describe("axisTicks", () => {
  it("a count axis shows whole numbers only", () => {
    expect(axisTicks(niceCeiling(0), true)).toEqual([0, 1])
    expect(axisTicks(5, true)).toEqual([0, 5])
    expect(axisTicks(10, true)).toEqual([0, 5, 10])
  })

  it("a percent axis keeps its middle", () => {
    expect(axisTicks(0.5, false)).toEqual([0, 0.25, 0.5])
  })
})

describe("niceCeiling", () => {
  it.each([
    [0, 1],
    [0.4, 0.5],
    [7, 10],
    [12, 20],
    [43, 50],
    [100, 100],
    [2_410_000, 5_000_000],
  ])("%d → %d", (value, expected) => {
    expect(niceCeiling(value)).toBeCloseTo(expected)
  })
})

describe("rates", () => {
  it("a bucket with no requests has no error rate, not 0%", () => {
    expect(errorRatePercent({ requests: 0, successes: 0 })).toBeNull()
    expect(errorRatePercent({ requests: 4, successes: 3 })).toBe(25)
    expect(successRatePercent({ requests: 4, successes: 3 })).toBe(75)
    expect(successRatePercent({ requests: 0, successes: 0 })).toBeNull()
  })
})

describe("a period's totals", () => {
  const point = (
    requests: number,
    successes: number,
    total_tokens: number
  ) => ({
    start: "2026-12-03T00:00:00+09:00",
    requests,
    successes,
    total_tokens,
  })

  it("weighs the error rate by requests, not by bucket", () => {
    // One bucket failed outright with one request; the mean of the two rates is 50%.
    const totals = usageTotals([point(99, 99, 900), point(1, 0, 0)])
    expect(totals).toEqual({ requests: 100, successes: 99, total_tokens: 900 })
    expect(errorRatePercent(totals)).toBeCloseTo(1)
  })

  it("has no error rate without a request", () => {
    expect(errorRatePercent(usageTotals([point(0, 0, 0)]))).toBeNull()
  })

  it("averages over the period's own length, not over the buckets drawn", () => {
    // Seven days that start mid-day are drawn as eight day buckets.
    expect(averagePerBucket(1400, hoursBack(7 * 24), "day")).toBeCloseTo(200)
    expect(averagePerBucket(48, hoursBack(24), "hour")).toBeCloseTo(2)
  })
})

describe("peakIndex", () => {
  it("is the first of the largest values, gaps passed over", () => {
    expect(peakIndex([null, 2, 7.9, null, 7.9])).toBe(2)
    expect(peakIndex([0, 0])).toBe(0)
    expect(peakIndex([null, null])).toBe(-1)
  })
})

describe("bucketsKey", () => {
  const hours = (from: number, count: number, requests: number) =>
    Array.from({ length: count }, (_, index) => ({
      start: new Date(Date.UTC(2026, 11, 3, from + index)).toISOString(),
      requests,
    }))

  it("is another one for other buckets, whichever end they differ at", () => {
    const keys = [
      hours(0, 24, 1),
      hours(1, 24, 1),
      hours(0, 25, 1),
      hours(1, 23, 1),
      [],
    ].map(bucketsKey)
    expect(new Set(keys).size).toBe(keys.length)
  })

  it("stays the same when a refresh only changes the values", () => {
    expect(bucketsKey(hours(0, 24, 7))).toBe(bucketsKey(hours(0, 24, 1)))
  })
})

describe("per-key series", () => {
  const point = { start: "", requests: 0, successes: 0, total_tokens: 0 }
  const leader = (key: string): UsageSeries => ({
    key,
    other: false,
    points: [point],
  })
  const other: UsageSeries = {
    key: null,
    other: true,
    folded: 4,
    points: [point],
  }

  const tonesOf = (
    series: UsageSeries[],
    tones: ReadonlyMap<string, (typeof KEY_SERIES_TONES)[number]>
  ) => series.map((item) => seriesTone(item, tones))

  it("a first read hands the colours out in the order returned; the rest is gray", () => {
    const series = [leader("a"), leader("b"), leader("c"), other]
    expect(tonesOf(series, assignTones(new Map(), series))).toEqual([
      "key-1",
      "key-2",
      "key-3",
      "other",
    ])
    expect(KEY_SERIES_TONES).toHaveLength(KEY_TREND_TOP)
  })

  it("a kid keeps its colour while it leads, whatever its rank", () => {
    const first = assignTones(new Map(), [
      leader("a"),
      leader("b"),
      leader("c"),
    ])
    // c now leads and a fell to third: each keeps the colour it had.
    const reordered = [leader("c"), leader("b"), leader("a"), other]
    expect(tonesOf(reordered, assignTones(first, reordered))).toEqual([
      "key-3",
      "key-2",
      "key-1",
      "other",
    ])
  })

  it("a new leader takes the colour a dropped one freed; the others keep theirs", () => {
    const first = assignTones(new Map(), [
      leader("a"),
      leader("b"),
      leader("c"),
    ])
    const next = [leader("d"), leader("a"), leader("c"), other]
    expect(tonesOf(next, assignTones(first, next))).toEqual([
      "key-2",
      "key-1",
      "key-3",
      "other",
    ])
  })

  it("a leader past the last colour is gray", () => {
    const series = ["a", "b", "c", "d"].map(leader)
    expect(tonesOf(series, assignTones(new Map(), series))).toEqual([
      "key-1",
      "key-2",
      "key-3",
      "other",
    ])
  })

  it("names a kid by itself and the rest by how many it folded", () => {
    expect(seriesLabel(leader("k-1"))).toBe("k-1")
    expect(seriesLabel(other)).toBe("기타 4개")
  })

  it("reads a series by bucket start: one a bucket short neither throws nor shifts", () => {
    const at = (start: string, requests: number) => ({
      start,
      requests,
      successes: 0,
      total_tokens: 0,
    })
    const axis = [
      "2026-12-03T09:00:00+09:00",
      "2026-12-03T10:00:00+09:00",
      "2026-12-03T11:00:00+09:00",
    ].map((start) => new Date(start))
    const short: UsageSeries = {
      key: "a",
      other: false,
      points: [
        at("2026-12-03T09:00:00+09:00", 2),
        at("2026-12-03T11:00:00+09:00", 5),
      ],
    }
    expect(requestsByStart(short, axis)).toEqual([2, 0, 5])
    // The same instant written with another offset is the same bucket.
    const inUtc: UsageSeries = {
      key: null,
      other: true,
      folded: 2,
      points: [at("2026-12-03T01:00:00+00:00", 7)],
    }
    expect(requestsByStart(inUtc, axis)).toEqual([0, 7, 0])
  })
})

describe("linePath and lastValueIndex", () => {
  it("lifts the pen over a gap", () => {
    expect(linePath([0, 10, 20, 30], [5, null, 7, 8])).toBe("M0,5M20,7L30,8")
    expect(lastValueIndex([1, 2, null])).toBe(1)
    expect(lastValueIndex([null, null])).toBe(-1)
  })
})

describe("labelledIndexes", () => {
  it("labels at most the number asked, evenly from the first", () => {
    expect(labelledIndexes(14, 5)).toEqual([0, 3, 6, 9, 12])
    expect(labelledIndexes(3, 8)).toEqual([0, 1, 2])
    expect(labelledIndexes(0, 8)).toEqual([])
  })
})

describe("bucketLabel", () => {
  it("names a day by its date and an hour by its date and hour, in the zone given", () => {
    const start = new Date("2026-12-03T00:00:00Z")
    expect(bucketLabel(start, "day", "Asia/Seoul")).toBe("12/3")
    expect(bucketLabel(start, "hour", "Asia/Seoul")).toBe("12/3 09시")
    expect(bucketLabel(start, "6h", "UTC")).toBe("12/3 00시")
  })

  it("a tooltip names the whole bucket", () => {
    const start = new Date("2026-12-02T21:00:00Z") // 06시 in Seoul
    expect(bucketRangeLabel(start, "6h", "Asia/Seoul")).toBe("12/3 06시–12시")
    expect(bucketRangeLabel(start, "hour", "Asia/Seoul")).toBe("12/3 06시–07시")
    expect(bucketRangeLabel(start, "day", "Asia/Seoul")).toBe("12/3")
  })
})

describe("auditHistogramParams", () => {
  it("carries the search's filters, the bucket and the zone — never a page", () => {
    const params = auditHistogramParams(
      hoursBack(24),
      { ...EMPTY_AUDIT_FILTERS, kid: " k-1 ", actor_id: "alice" },
      "hour",
      "Asia/Seoul"
    )
    expect(params.get("bucket")).toBe("hour")
    expect(params.get("tz")).toBe("Asia/Seoul")
    expect(params.get("kid")).toBe("k-1")
    expect(params.get("actor_id")).toBe("alice")
    expect(params.has("owner")).toBe(false)
    expect(params.has("limit")).toBe(false)
    expect(params.has("cursor")).toBe(false)
    expect(params.get("since")).toMatch(/Z$/)
  })
})
