import type { AuditActor, Key } from "@/lib/api-types"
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

const NUMBER_FORMAT = new Intl.NumberFormat(UI_LOCALE)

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

export function formatTimestamp(iso: string | null): string {
  return formatWith(TIMESTAMP_FORMAT, iso)
}

/** The day alone, for columns where the time of day is noise. */
export function formatDate(iso: string | null): string {
  return formatWith(DATE_FORMAT, iso)
}

function formatWith(format: Intl.DateTimeFormat, iso: string | null): string {
  if (iso === null) return "—"
  const instant = new Date(iso)
  return Number.isNaN(instant.getTime()) ? iso : format.format(instant)
}

export function formatCount(value: number): string {
  return NUMBER_FORMAT.format(value)
}

/** A large number shortened the Korean way (1.2만), for axis ticks and bar tips. */
export function formatCompact(value: number): string {
  return COMPACT_FORMAT.format(value)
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
