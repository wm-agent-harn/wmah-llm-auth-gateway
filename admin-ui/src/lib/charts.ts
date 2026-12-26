// What the charts compute from a period and from the points the chart reads return. Pure:
// the period, the points and the zone in.

import type { Period } from "@/lib/api"
import type {
  HistogramBucket,
  UsageBucket,
  UsagePoint,
  UsageSeries,
} from "@/lib/api-types"
import {
  HOURLY_BUCKET_MAX_HOURS,
  MAX_CHART_BUCKETS,
  SIX_HOUR_BUCKET_MAX_DAYS,
  UI_LOCALE,
} from "@/lib/constants"
import { toLocalInput } from "@/lib/format"

const MS_PER_HOUR = 3_600_000

export const BUCKET_HOURS: Record<HistogramBucket, number> = {
  hour: 1,
  "6h": 6,
  day: 24,
}

export const BUCKET_LABELS: Record<HistogramBucket, string> = {
  hour: "1시간",
  "6h": "6시간",
  day: "1일",
}

/** The length of a period, in hours. */
export function periodHours(period: Period): number {
  return (
    (new Date(period.until).getTime() - new Date(period.since).getTime()) /
    MS_PER_HOUR
  )
}

// One more than the whole buckets: the first is aligned down, so it can start before
// `since` and add a bucket.
function fits(hours: number, bucket: HistogramBucket): boolean {
  return Math.ceil(hours / BUCKET_HOURS[bucket]) + 1 <= MAX_CHART_BUCKETS
}

/** The usage trend's bucket: hours up to two days, days beyond — or null when even days
 * are more than the backend draws (it would refuse the read). */
export function usageBucket(period: Period): UsageBucket | null {
  const hours = periodHours(period)
  if (hours <= HOURLY_BUCKET_MAX_HOURS) return "hour"
  return fits(hours, "day") ? "day" : null
}

/** The audit histogram's bucket: hours up to two days, six hours up to two weeks, days
 * beyond — or null as above. */
export function histogramBucket(period: Period): HistogramBucket | null {
  const hours = periodHours(period)
  if (hours <= HOURLY_BUCKET_MAX_HOURS) return "hour"
  if (hours <= SIX_HOUR_BUCKET_MAX_DAYS * 24) return "6h"
  return fits(hours, "day") ? "day" : null
}

/** Where a bucket ends: the next bucket's start. A day ends at the next local midnight, so
 * a DST day is 23 or 25 hours — the browser's zone is the one the buckets were asked in. */
export function bucketEnd(start: Date, bucket: HistogramBucket): Date {
  if (bucket !== "day") {
    return new Date(start.getTime() + BUCKET_HOURS[bucket] * MS_PER_HOUR)
  }
  const end = new Date(start)
  end.setDate(end.getDate() + 1)
  return end
}

/** The period narrowed to one bucket — never past the period it was a bucket of, whose
 * first and last buckets can stick out of it. Null when the bucket does not overlap the
 * period at all (a bucket of an earlier search): there is nothing to narrow to. */
export function narrowPeriod(
  period: Period,
  start: Date,
  end: Date
): Period | null {
  const since = Math.max(start.getTime(), new Date(period.since).getTime())
  const until = Math.min(end.getTime(), new Date(period.until).getTime())
  if (!(since < until)) return null
  return {
    since: toLocalInput(new Date(since)),
    until: toLocalInput(new Date(until)),
  }
}

/** An axis maximum: the data's maximum rounded up to 1, 2 or 5 times a power of ten. */
export function niceCeiling(value: number): number {
  if (!(value > 0)) return 1
  const power = 10 ** Math.floor(Math.log10(value))
  const fraction = value / power
  const step = fraction <= 1 ? 1 : fraction <= 2 ? 2 : fraction <= 5 ? 5 : 10
  return step * power
}

/** The y ticks of an axis from 0 to `max`, bottom first: 0, the middle and `max`. A count
 * axis (`integerOnly`) leaves out a middle that is not a whole number, so a small maximum
 * (1 or 5) never shows a half event. */
export function axisTicks(max: number, integerOnly: boolean): number[] {
  const ticks = [0, max / 2, max]
  return integerOnly ? ticks.filter((tick) => Number.isInteger(tick)) : ticks
}

/** Failed outcomes as a share of all, in percent; null for a bucket with no requests — a
 * gap in the line, not a 0%. */
export function errorRatePercent(point: {
  requests: number
  successes: number
}): number | null {
  if (point.requests <= 0) return null
  return ((point.requests - point.successes) / point.requests) * 100
}

/** Successful outcomes as a share of all, in percent; null with no requests. */
export function successRatePercent(row: {
  requests: number
  successes: number
}): number | null {
  if (row.requests <= 0) return null
  return (row.successes / row.requests) * 100
}

/** Every bucket added up. The period's error rate is errorRatePercent of this — failures over
 * requests — and not the mean of the buckets' rates, which would weigh a bucket of one
 * request like one of a thousand. */
export function usageTotals(
  points: readonly UsagePoint[]
): Omit<UsagePoint, "start"> {
  const totals = { requests: 0, successes: 0, total_tokens: 0 }
  for (const point of points) {
    totals.requests += point.requests
    totals.successes += point.successes
    totals.total_tokens += point.total_tokens
  }
  return totals
}

/** A period's total as an average per bucket length: per hour or per day of the period
 * itself, not per bucket drawn — the first and last buckets can stick out of it. */
export function averagePerBucket(
  total: number,
  period: Period,
  bucket: UsageBucket
): number {
  return total / (periodHours(period) / BUCKET_HOURS[bucket])
}

/** The index of the largest value, the first on a tie; -1 when every value is a gap. */
export function peakIndex(values: readonly (number | null)[]): number {
  let peak = -1
  values.forEach((value, index) => {
    if (value !== null && (peak < 0 || value > values[peak]!)) peak = index
  })
  return peak
}

// The categorical colours of the per-key trend, in the order free ones are handed out.
export const KEY_SERIES_TONES = ["key-1", "key-2", "key-3"] as const
export type KeyTone = (typeof KEY_SERIES_TONES)[number]
export type SeriesTone = KeyTone | "other"

/** Which leading kid holds which colour, after a new read. A kid that was a leader keeps
 * its colour while it stays one, whatever its new rank; a kid that became a leader takes the
 * first colour no kept leader holds, in the order the API returned the leaders. A kid no
 * longer leading frees its colour. Pure: the last assignment and the new series in. */
export function assignTones(
  previous: ReadonlyMap<string, KeyTone>,
  series: readonly UsageSeries[]
): Map<string, KeyTone> {
  const leaders = series.flatMap((item) => (item.other ? [] : [item.key]))
  const assigned = new Map<string, KeyTone>()
  for (const kid of leaders) {
    const kept = previous.get(kid)
    if (kept !== undefined) assigned.set(kid, kept)
  }
  const held = new Set(assigned.values())
  const free = KEY_SERIES_TONES.filter((tone) => !held.has(tone))
  for (const kid of leaders) {
    if (assigned.has(kid)) continue
    const tone = free.shift()
    if (tone === undefined) break
    assigned.set(kid, tone)
  }
  return assigned
}

/** The colour a per-key series is drawn in: its kid's colour, and gray for the folded rest
 * — and for a leader past the last colour, which only a `top` above KEY_TREND_TOP could
 * produce. */
export function seriesTone(
  series: UsageSeries,
  tones: ReadonlyMap<string, KeyTone>
): SeriesTone {
  if (series.other) return "other"
  return tones.get(series.key) ?? "other"
}

/** A per-key series as the legend and the tooltip name it. */
export function seriesLabel(series: UsageSeries): string {
  return series.other ? `기타 ${series.folded}개` : series.key
}

/** A per-key series' requests at each of `starts`, looked up by the bucket's start (as an
 * instant) rather than by position: a start the series lacks reads as 0, so a series a
 * bucket short of the axis can neither throw nor shift its line by a bucket. */
export function requestsByStart(
  series: UsageSeries,
  starts: readonly Date[]
): number[] {
  const byStart = new Map(
    series.points.map((point) => [Date.parse(point.start), point.requests])
  )
  return starts.map((start) => byStart.get(start.getTime()) ?? 0)
}

/** Names a chart's buckets. Marks keyed by it are drawn in anew when the period on screen
 * changes, and stay as they are when a refresh only changes a value. */
export function bucketsKey(points: readonly { start: string }[]): string {
  return `${points[0]?.start}/${points.at(-1)?.start}/${points.length}`
}

/** An SVG polyline through the points that lifts its pen over the gaps (null values). */
export function linePath(xs: number[], ys: (number | null)[]): string {
  let path = ""
  let drawing = false
  ys.forEach((y, index) => {
    if (y === null) {
      drawing = false
      return
    }
    path += `${drawing ? "L" : "M"}${xs[index]},${y}`
    drawing = true
  })
  return path
}

/** The index of the last value that is not a gap, or -1. */
export function lastValueIndex(values: (number | null)[]): number {
  for (let index = values.length - 1; index >= 0; index -= 1) {
    if (values[index] !== null) return index
  }
  return -1
}

/** Which of `count` x positions get a label, at most `maxLabels` of them, evenly. */
export function labelledIndexes(count: number, maxLabels: number): number[] {
  if (count <= 0) return []
  const step = Math.max(1, Math.ceil(count / Math.max(1, maxLabels)))
  const indexes: number[] = []
  for (let index = 0; index < count; index += step) indexes.push(index)
  return indexes
}

// One formatter per zone: building an Intl.DateTimeFormat is far dearer than using one, and
// every axis label, tooltip and table row goes through here.
const DAY_AND_HOUR_FORMATS = new Map<string, Intl.DateTimeFormat>()

function dayAndHourFormat(timeZone: string): Intl.DateTimeFormat {
  let format = DAY_AND_HOUR_FORMATS.get(timeZone)
  if (format === undefined) {
    format = new Intl.DateTimeFormat(UI_LOCALE, {
      timeZone,
      month: "numeric",
      day: "numeric",
      hour: "2-digit",
      hourCycle: "h23",
    })
    DAY_AND_HOUR_FORMATS.set(timeZone, format)
  }
  return format
}

function dayAndHour(instant: Date, timeZone: string) {
  const parts = Object.fromEntries(
    dayAndHourFormat(timeZone)
      .formatToParts(instant)
      .map((part) => [part.type, part.value])
  )
  return { day: `${parts.month}/${parts.day}`, hour: `${parts.hour}시` }
}

/** A bucket's start as an axis label in `timeZone`: "12/3" for a day, "12/3 09시" for an
 * hour or six. */
export function bucketLabel(
  start: Date,
  bucket: HistogramBucket,
  timeZone: string
): string {
  const { day, hour } = dayAndHour(start, timeZone)
  return bucket === "day" ? day : `${day} ${hour}`
}

/** The whole bucket, for a tooltip: "12/3" for a day, "12/3 06시–12시" otherwise. */
export function bucketRangeLabel(
  start: Date,
  bucket: HistogramBucket,
  timeZone: string
): string {
  if (bucket === "day") return bucketLabel(start, bucket, timeZone)
  const end = dayAndHour(bucketEnd(start, bucket), timeZone)
  return `${bucketLabel(start, bucket, timeZone)}–${end.hour}`
}
