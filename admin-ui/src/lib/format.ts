import type { AuditActor, Key } from "@/lib/api-types"
import { EXPIRING_SOON_DAYS } from "@/lib/constants"

const TIMESTAMP_FORMAT = new Intl.DateTimeFormat("ko-KR", {
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
})

export function formatTimestamp(iso: string | null): string {
  if (iso === null) return "—"
  const instant = new Date(iso)
  return Number.isNaN(instant.getTime())
    ? iso
    : TIMESTAMP_FORMAT.format(instant)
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
  return key.remaining_days === 0 ? "오늘 만료" : `${key.remaining_days}일`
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
