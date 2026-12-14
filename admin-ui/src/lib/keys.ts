// What the key screen derives from the list it loaded. Pure: the list (and the time) in.

import type { Key, ListedKey } from "@/lib/api-types"
import { RECENT_REVOKED_DAYS } from "@/lib/constants"
import { formatRemaining, formatTimeAgo, isExpiringSoon } from "@/lib/format"

const MS_PER_DAY = 86_400_000

/** What a key's badge shows: its status, with an active key near its end set apart. */
export type KeyDisplayStatus =
  "active" | "expiring" | "superseded" | "revoked" | "expired"

export function keyDisplayStatus(
  key: Pick<Key, "status" | "remaining_days">
): KeyDisplayStatus {
  return isExpiringSoon(key) ? "expiring" : key.status
}

export type KeyFigures = {
  active: number
  expiringSoon: number
  recentlyRevoked: number
}

/** The three figures above the key list. They describe the list as loaded — so the filters
 * applied to it — not every key the vault holds. */
export function keyFigures(keys: readonly Key[], now: Date): KeyFigures {
  const cutoff = now.getTime() - RECENT_REVOKED_DAYS * MS_PER_DAY
  return {
    active: keys.filter((key) => key.status === "active").length,
    expiringSoon: keys.filter(isExpiringSoon).length,
    recentlyRevoked: keys.filter(
      (key) =>
        key.status === "revoked" &&
        key.revoked_at !== null &&
        Date.parse(key.revoked_at) >= cutoff
    ).length,
  }
}

/** The 만료 column: the date the key ends or ended, and what that date is. */
export type KeyEnd = { at: string | null; note: string }

export function keyEnd(key: Key): KeyEnd {
  switch (key.status) {
    case "active":
      return { at: key.expires_at, note: formatRemaining(key) }
    case "superseded":
      return { at: key.superseded_at, note: "교체된 날" }
    case "revoked":
      return { at: key.revoked_at, note: "폐기한 날" }
    case "expired":
      return { at: key.expires_at, note: "만료된 날" }
  }
}

/** The 마지막 사용 column: how long ago the key last served a proxy call, and when — or why
 * there is no time. `available` false (the audit database could not be read) is not "never
 * used", so it is never shown as 기록 없음. */
export type KeyLastUsed = { at: string | null; text: string }

export function keyLastUsed(
  key: Pick<ListedKey, "last_used_at">,
  available: boolean,
  now: Date
): KeyLastUsed {
  if (!available) return { at: null, text: "읽지 못함" }
  if (key.last_used_at === null) return { at: null, text: "기록 없음" }
  return { at: key.last_used_at, text: formatTimeAgo(key.last_used_at, now) }
}

/** What a reissue made of the key it replaced, from the reissue's own answer: superseded by
 * the new kid, no longer active. When it was replaced is not in that answer — the list's
 * next read carries it — so `superseded_at` is left as it was. */
export function supersededBy(key: Key, successorKid: string): Key {
  return {
    ...key,
    status: "superseded",
    remaining_days: null,
    superseded_by_kid: successorKid,
  }
}

/** A neighbour in a key's lineage, and whether the loaded list holds it (so the drawer can
 * switch to it). */
export type LineageLink = { kid: string; listed: boolean }

export type KeyLineage = {
  previous: LineageLink | null
  next: LineageLink | null
}

/** The key this one replaced, and the key that replaced it. */
export function keyLineage(key: Key, keys: readonly Key[]): KeyLineage {
  const listed = new Set(keys.map((item) => item.kid))
  const link = (kid: string | null): LineageLink | null =>
    kid === null ? null : { kid, listed: listed.has(kid) }
  return {
    previous: link(key.supersedes_kid),
    next: link(key.superseded_by_kid),
  }
}
