// The search period's presets and how the period is described to the operator.

import type { Period } from "@/lib/api"
import { UI_LOCALE } from "@/lib/constants"
import { lastHours } from "@/lib/format"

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

/** The period a search runs over: a preset counted back from `now` — the moment the search
 * is submitted, not the moment the preset was picked — or the range typed by hand. */
export function searchPeriod(
  choice: { period: Period; preset: number | null },
  now: Date
): Period {
  return choice.preset === null ? choice.period : lastHours(choice.preset, now)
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
