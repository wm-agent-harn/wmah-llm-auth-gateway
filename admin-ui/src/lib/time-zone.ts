// The zone the chart reads align their buckets in: the browser's, as an IANA name — the only
// kind the backend takes (audit_pg.py resolve_time_zone). No imports, so the E2E lane can
// use it too.

const OFFSET_ZONE = /^([+-])(\d{2}):(\d{2})$/

/** A zone the browser resolved, as an IANA name. A host set to a fixed offset (e.g. its
 * /etc/localtime is GMT) makes the browser report an offset id such as "+00:00", which the
 * backend refuses: a whole-hour offset becomes UTC or the matching Etc/GMT zone (whose sign
 * is inverted, by POSIX convention); any other offset has no IANA name, so null. */
export function ianaTimeZone(resolved: string): string | null {
  const match = OFFSET_ZONE.exec(resolved)
  if (match === null) return resolved
  const [, sign, hours, minutes] = match
  if (minutes !== "00") return null
  const offset = Number(hours)
  if (offset === 0) return "UTC"
  return `Etc/GMT${sign === "+" ? "-" : "+"}${offset}`
}

export function browserTimeZone(): string | null {
  return ianaTimeZone(Intl.DateTimeFormat().resolvedOptions().timeZone)
}
