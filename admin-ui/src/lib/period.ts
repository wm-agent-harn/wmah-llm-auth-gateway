// The search period's presets and how the period is described to the operator.

import type { Period } from "@/lib/api"
import { UI_LOCALE } from "@/lib/constants"
import { lastHours } from "@/lib/format"
import { ianaTimeZone } from "@/lib/time-zone"

export function presetLabel(hours: number): string {
  return hours % 24 === 0 ? `최근 ${hours / 24}일` : `최근 ${hours}시간`
}

/** A preset counted back from `now`, as the period fields hold it: what a screen opens with,
 * and searches at once. */
export function presetChoice(
  hours: number,
  now: Date
): { period: Period; preset: number } {
  return { period: lastHours(hours, now), preset: hours }
}

/** A period in one line, as the fields hold it, and the zone it is read in: "2026.12.09 18:40 –
 * 12.16 18:40 · Asia/Seoul". The end names its year only when it is another one. */
export function periodLabel(period: Period): string {
  const point = (local: string) => local.replaceAll("-", ".").replace("T", " ")
  const since = point(period.since)
  const until = point(period.until)
  const year = since.slice(0, 5)
  const zone = new Intl.DateTimeFormat(UI_LOCALE).resolvedOptions().timeZone
  // The zone by the name the charts give it.
  return `${since} – ${until.startsWith(year) ? until.slice(5) : until} · ${ianaTimeZone(zone) ?? zone}`
}

/** The zone the period fields are read in — the browser's own, never assumed: its name in
 * the UI's language and its IANA id, e.g. "대한민국 표준시 (Asia/Seoul)". `timeZone` is for
 * tests; the screens pass nothing. */
export function timeZoneLabel(now: Date, timeZone?: string): string {
  const format = new Intl.DateTimeFormat(UI_LOCALE, {
    timeZone,
    timeZoneName: "long",
  })
  const zone = format.resolvedOptions().timeZone
  const name = format
    .formatToParts(now)
    .find((part) => part.type === "timeZoneName")?.value
  return name && name !== zone ? `${name} (${zone})` : zone
}
