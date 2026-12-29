// What the key screen derives from the list it loaded. Pure: the list (and the time) in.

import type {
  IssuedKey,
  Key,
  KeyList,
  ListedKey,
  ReissuedKey,
} from "@/lib/api-types"
import { RECENT_REVOKED_DAYS } from "@/lib/constants"
import {
  formatRemaining,
  formatTime,
  formatTimeAgo,
  formatTimestamp,
  isExpiringSoon,
} from "@/lib/format"

const MS_PER_DAY = 86_400_000

/** The other key that works for the same owner, team and project: a replaced key that was kept,
 * or the key issued after it (#130). There is at most one. Found by the scope and not by the
 * lineage, which goes on naming the new key after it is revoked and another is issued. */
function otherWorkingKey(key: Key, keys: readonly Key[]): Key | undefined {
  return keys.find(
    (other) =>
      other.kid !== key.kid &&
      other.status === "active" &&
      other.owner === key.owner &&
      other.team === key.team &&
      other.project === key.project
  )
}

/** What a key's badge shows: its status, with an active key near its end set apart, and a
 * replaced key that still works set apart from both while another key can take over from it. */
export type KeyDisplayStatus =
  "active" | "grace" | "expiring" | "superseded" | "revoked" | "expired"

export function keyDisplayStatus(
  key: Key,
  keys: readonly Key[]
): KeyDisplayStatus {
  if (key.grace_until != null && otherWorkingKey(key, keys)) return "grace"
  return isExpiringSoon(key) ? "expiring" : key.status
}

/** What revoking this key leaves working in its scope, for the dialog that asks; null when
 * there is nothing to say. */
export function revokeNote(key: Key, keys: readonly Key[]): string | null {
  if (key.status !== "active") return null
  const other = otherWorkingKey(key, keys)
  if (other !== undefined)
    return `같은 범위의 키 ${other.kid}는 ${formatTimestamp(other.expires_at)}까지 계속 동작합니다.`
  return key.grace_until == null
    ? null
    : "같은 범위에 동작하는 다른 키가 없습니다."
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
    expiringSoon: keys.filter(
      (key) => keyDisplayStatus(key, keys) === "expiring"
    ).length,
    recentlyRevoked: keys.filter(
      (key) =>
        key.status === "revoked" &&
        key.revoked_at !== null &&
        Date.parse(key.revoked_at) >= cutoff
    ).length,
  }
}

/** Whether the key expired after a reissue had kept it working: any other replaced key is
 * superseded, not expired. */
export function isGraceOver(key: Key): boolean {
  return key.status === "expired" && key.superseded_by_kid !== null
}

/** The 만료 column: the date the key ends or ended, and what that date is. */
export type KeyEnd = { at: string | null; note: string }

export function keyEnd(key: Key): KeyEnd {
  switch (key.status) {
    case "active":
      return {
        at: key.expires_at,
        note:
          key.grace_until == null
            ? formatRemaining(key)
            : `${formatTime(key.grace_until)}에 막힘`,
      }
    case "superseded":
      return { at: key.superseded_at, note: "교체된 날" }
    case "revoked":
      return { at: key.revoked_at, note: "폐기한 날" }
    case "expired":
      return {
        at: key.expires_at,
        note: isGraceOver(key) ? "교체 유예 끝남" : "만료된 날",
      }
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

/** A loaded list with this key as an action's answer gives it, before the list is read again. */
export function withKey(list: KeyList, changed: Key): KeyList {
  return {
    ...list,
    keys: list.keys.map((key) =>
      key.kid === changed.kid ? { ...key, ...changed } : key
    ),
  }
}

/** The list with a key just issued first, where the backend puts it: not used yet, and never
 * with its raw value. A list that was read since holds the key already. */
function withNewKey(list: KeyList, issued: IssuedKey): KeyList {
  // eslint-disable-next-line @typescript-eslint/no-unused-vars -- taken out of what is kept
  const { secret, ...added } = issued
  if (list.keys.some((key) => key.kid === added.kid)) return list
  return { ...list, keys: [{ ...added, last_used_at: null }, ...list.keys] }
}

/** A loaded list as a reissue leaves it, before it is read again: the old key as the answer
 * gives it, and the new key. A list that does not hold the old key is left as it is. */
export function withReissued(list: KeyList, reissued: ReissuedKey): KeyList {
  const { replaced_key: replaced, ...issued } = reissued
  if (
    replaced === undefined ||
    !list.keys.some((key) => key.kid === replaced.kid)
  )
    return list
  return withNewKey(withKey(list, replaced), issued)
}

/** A loaded list as an issue leaves it, before it is read again: a replaced key that still works
 * has another key beside it now. Whether the new key belongs in any other list is for the
 * backend to say, by that list's filters. */
export function withIssued(list: KeyList, issued: IssuedKey): KeyList {
  if (otherWorkingKey(issued, list.keys) === undefined) return list
  return withNewKey(list, issued)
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
