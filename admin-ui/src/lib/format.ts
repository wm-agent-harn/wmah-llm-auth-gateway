import type { AuditActor, Key, Money } from "@/lib/api-types"
import { EXPIRING_SOON_DAYS, UI_LOCALE } from "@/lib/constants"

const TIMESTAMP_FORMAT = new Intl.DateTimeFormat(UI_LOCALE, {
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
})

const DATE_FORMAT = new Intl.DateTimeFormat(UI_LOCALE, {
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
})

const TIME_FORMAT = new Intl.DateTimeFormat(UI_LOCALE, {
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
})

const NUMBER_FORMAT = new Intl.NumberFormat(UI_LOCALE)

// "3분 전", "2일 전": always a number, never "어제" or "지난주", which name a calendar day or week
// the count of whole days or weeks does not (25 hours ago can be two days back on the calendar).
const AGO_FORMAT = new Intl.RelativeTimeFormat(UI_LOCALE, { numeric: "always" })
// Under a second: "지금".
const NOW_FORMAT = new Intl.RelativeTimeFormat(UI_LOCALE, { numeric: "auto" })
const MS_PER_SECOND = 1000
const SECONDS_PER_MINUTE = 60
const SECONDS_PER_HOUR = 60 * SECONDS_PER_MINUTE
const SECONDS_PER_DAY = 24 * SECONDS_PER_HOUR
// The units a time ago is written in, largest first, with their length in seconds: the first
// one that fits at least once whole is used. A month is 30 days and a year 365 — a figure to
// read at a glance; the absolute time stands beside it.
const AGO_UNITS: readonly [Intl.RelativeTimeFormatUnit, number][] = [
  ["year", 365 * SECONDS_PER_DAY],
  ["month", 30 * SECONDS_PER_DAY],
  ["week", 7 * SECONDS_PER_DAY],
  ["day", SECONDS_PER_DAY],
  ["hour", SECONDS_PER_HOUR],
  ["minute", SECONDS_PER_MINUTE],
  ["second", 1],
]

const COMPACT_FORMAT = new Intl.NumberFormat(UI_LOCALE, {
  notation: "compact",
  maximumFractionDigits: 1,
})

// A share in percent: one decimal from 1% up; below it two significant digits, so a small
// rate (0.25%) is not rounded into another one (0.3%) or into nothing (0%).
const PERCENT_FORMAT = new Intl.NumberFormat(UI_LOCALE, {
  maximumFractionDigits: 1,
})
const SMALL_PERCENT_FORMAT = new Intl.NumberFormat(UI_LOCALE, {
  maximumSignificantDigits: 2,
})

// "191", "5.7", "0.71": whole from ten up, two significant digits below — for a figure that
// is an average, where more digits would claim more than it says.
const AVERAGE_FORMAT = new Intl.NumberFormat(UI_LOCALE, {
  maximumFractionDigits: 0,
  maximumSignificantDigits: 2,
  roundingPriority: "morePrecision",
})
// "295만", "41만", "1.2천": compact with no more digits than that, for a large figure and for
// the value above a bar.
const SHORT_FORMAT = new Intl.NumberFormat(UI_LOCALE, {
  notation: "compact",
  useGrouping: true,
})

// Two places from 1 up, and up to four below it. An amount smaller than those can show is
// not written as nothing.
const MONEY_FORMAT = new Intl.NumberFormat(UI_LOCALE, {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
})
const SMALL_MONEY_FORMAT = new Intl.NumberFormat(UI_LOCALE, {
  minimumFractionDigits: 2,
  maximumFractionDigits: 4,
})
const SMALLEST_MONEY = 0.0001

export function formatTimestamp(iso: string | null): string {
  return formatWith(TIMESTAMP_FORMAT, iso)
}

/** The day alone, for columns where the time of day is noise. */
export function formatDate(iso: string | null): string {
  return formatWith(DATE_FORMAT, iso)
}

/** The time of day alone, beside its date: "18:05". */
export function formatTime(iso: string | null): string {
  return formatWith(TIME_FORMAT, iso)
}

function formatWith(format: Intl.DateTimeFormat, iso: string | null): string {
  if (iso === null) return "—"
  const instant = new Date(iso)
  return Number.isNaN(instant.getTime()) ? iso : format.format(instant)
}

/** How long before `now` the instant `iso` was, in Korean: "30초 전", "3시간 전", "2주 전".
 * The count is whole units, rounded down. A time after `now` — the browser's clock behind the
 * server's — reads as "지금", like anything under a second; text that is not a time comes
 * back as it is. */
export function formatTimeAgo(iso: string, now: Date): string {
  const instant = new Date(iso)
  if (Number.isNaN(instant.getTime())) return iso
  const seconds = (now.getTime() - instant.getTime()) / MS_PER_SECOND
  for (const [unit, size] of AGO_UNITS) {
    if (seconds >= size)
      return AGO_FORMAT.format(-Math.floor(seconds / size), unit)
  }
  return NOW_FORMAT.format(0, "second")
}

export function formatCount(value: number): string {
  return NUMBER_FORMAT.format(value)
}

/** A large number shortened the Korean way (1.2만), for axis ticks and bar tips. */
export function formatCompact(value: number): string {
  return COMPACT_FORMAT.format(value)
}

export function formatAverage(value: number): string {
  return AVERAGE_FORMAT.format(value)
}

/** An amount after its currency's code: "USD 1.23", "USD 0.0001 미만", and "USD 0" for nothing. */
export function formatMoney({ currency, amount }: Money): string {
  const value = Number(amount)
  if (value === 0) return `${currency} 0`
  if (value < SMALLEST_MONEY) return `${currency} ${SMALLEST_MONEY} 미만`
  const format = value < 1 ? SMALL_MONEY_FORMAT : MONEY_FORMAT
  return `${currency} ${format.format(value)}`
}

/** Milliseconds as seconds, e.g. "2.9초", "65초". */
export function formatSeconds(ms: number): string {
  return `${formatAverage(ms / MS_PER_SECOND)}초`
}

/** A large number in as few digits as it can be told by: 2,950,000 is "295만". */
export function formatShort(value: number): string {
  return SHORT_FORMAT.format(value)
}

/** A percentage, e.g. "12.5%", "0.25%", "100%". */
export function formatPercent(value: number): string {
  const format = value > 0 && value < 1 ? SMALL_PERCENT_FORMAT : PERCENT_FORMAT
  return `${format.format(value)}%`
}

/** An active key with EXPIRING_SOON_DAYS or fewer left. The backend computes the days, so
 * the highlight agrees with what it will enforce. */
export function isExpiringSoon(
  key: Pick<Key, "status" | "remaining_days">
): boolean {
  return (
    key.status === "active" &&
    key.remaining_days !== null &&
    key.remaining_days <= EXPIRING_SOON_DAYS
  )
}

export function formatRemaining(
  key: Pick<Key, "status" | "remaining_days">
): string {
  if (key.status !== "active" || key.remaining_days === null) return "—"
  return key.remaining_days === 0 ? "오늘 만료" : `${key.remaining_days}일 남음`
}

export function formatActor(actor: AuditActor | null): string {
  if (actor === null) return "—"
  return [actor.kind, actor.id].filter(Boolean).join(" · ") || "—"
}

/** Start and end, as datetime-local values, of the `hours` before `now`. */
export function lastHours(
  hours: number,
  now: Date
): { since: string; until: string } {
  const until = new Date(now)
  until.setSeconds(0, 0)
  until.setMinutes(until.getMinutes() + 1)
  const since = new Date(until.getTime() - hours * 3_600_000)
  return { since: toLocalInput(since), until: toLocalInput(until) }
}

function pad(value: number): string {
  return String(value).padStart(2, "0")
}

/** A Date as an `<input type="datetime-local">` value, in local wall-clock time. */
export function toLocalInput(instant: Date): string {
  return (
    `${instant.getFullYear()}-${pad(instant.getMonth() + 1)}-${pad(instant.getDate())}` +
    `T${pad(instant.getHours())}:${pad(instant.getMinutes())}`
  )
}
