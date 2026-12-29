import { describe, expect, it } from "vitest"

import type { IssuedKey, Key, KeyList, ReissuedKey } from "@/lib/api-types"
import { EXPIRING_SOON_DAYS, RECENT_REVOKED_DAYS } from "@/lib/constants"
import { formatTimestamp } from "@/lib/format"
import {
  keyDisplayStatus,
  keyEnd,
  keyFigures,
  keyLastUsed,
  keyLineage,
  revokeNote,
  withIssued,
  withKey,
  withReissued,
} from "@/lib/keys"

const NOW = new Date("2026-12-03T12:00:00Z")
const DAY_MS = 86_400_000

function daysAgo(days: number): string {
  return new Date(NOW.getTime() - days * DAY_MS).toISOString()
}

function key(overrides: Partial<Key>): Key {
  return {
    kid: "k-1",
    owner: "minji",
    team: "core",
    project: null,
    label: null,
    status: "active",
    created_at: daysAgo(10),
    expires_at: daysAgo(-20),
    remaining_days: 20,
    revoked_at: null,
    superseded_at: null,
    superseded_by_kid: null,
    supersedes_kid: null,
    grace_until: null,
    ...overrides,
  }
}

describe("keyDisplayStatus", () => {
  it("sets an active key near its end apart", () => {
    expect(
      keyDisplayStatus(key({ remaining_days: EXPIRING_SOON_DAYS }), [])
    ).toBe("expiring")
    expect(
      keyDisplayStatus(key({ remaining_days: EXPIRING_SOON_DAYS + 1 }), [])
    ).toBe("active")
  })

  it.each(["revoked", "expired", "superseded"] as const)(
    "a %s key shows its status",
    (status) => {
      expect(keyDisplayStatus(key({ status, remaining_days: null }), [])).toBe(
        status
      )
    }
  )
})

describe("keyFigures", () => {
  it("counts the active, the expiring and the recently revoked keys of the list", () => {
    const keys = [
      key({ kid: "a", remaining_days: 20 }),
      key({ kid: "b", remaining_days: 3 }),
      key({
        kid: "c",
        status: "revoked",
        remaining_days: null,
        revoked_at: daysAgo(RECENT_REVOKED_DAYS - 1),
      }),
      key({
        kid: "d",
        status: "revoked",
        remaining_days: null,
        revoked_at: daysAgo(RECENT_REVOKED_DAYS + 1),
      }),
      key({ kid: "e", status: "superseded", remaining_days: null }),
    ]
    expect(keyFigures(keys, NOW)).toEqual({
      active: 2,
      expiringSoon: 1,
      recentlyRevoked: 1,
    })
  })

  it("is all zero for an empty list", () => {
    expect(keyFigures([], NOW)).toEqual({
      active: 0,
      expiringSoon: 0,
      recentlyRevoked: 0,
    })
  })
})

describe("keyEnd", () => {
  it("an active key: when it expires and the days left", () => {
    const active = key({ remaining_days: 12 })
    expect(keyEnd(active)).toEqual({ at: active.expires_at, note: "12일 남음" })
    expect(keyEnd(key({ remaining_days: 0 })).note).toBe("오늘 만료")
  })

  it("an ended key: the day it ended, and how", () => {
    const at = daysAgo(2)
    expect(
      keyEnd(
        key({ status: "superseded", superseded_at: at, remaining_days: null })
      )
    ).toEqual({ at, note: "교체된 날" })
    expect(
      keyEnd(key({ status: "revoked", revoked_at: at, remaining_days: null }))
    ).toEqual({ at, note: "폐기한 날" })
    const expired = key({
      status: "expired",
      expires_at: at,
      remaining_days: null,
    })
    expect(keyEnd(expired)).toEqual({ at, note: "만료된 날" })
  })

  it("a missing end date stays missing rather than borrowing the expiry", () => {
    expect(
      keyEnd(key({ status: "revoked", revoked_at: null, remaining_days: null }))
        .at
    ).toBeNull()
  })
})

describe("keyLineage", () => {
  it("names both neighbours and whether the list holds them", () => {
    const middle = key({
      kid: "mid",
      supersedes_kid: "old",
      superseded_by_kid: "new",
    })
    const list = [middle, key({ kid: "new" })]
    expect(keyLineage(middle, list)).toEqual({
      previous: { kid: "old", listed: false },
      next: { kid: "new", listed: true },
    })
  })

  it("a key with no lineage has neither", () => {
    expect(keyLineage(key({}), [])).toEqual({ previous: null, next: null })
  })
})

// A reissue that keeps the old key for 24 hours (#130): `old` is replaced by `fresh`; `third` is
// issued in the same scope once `fresh` is revoked.
describe("while a replaced key goes on working", () => {
  // Local time, as the screen writes it.
  const BLOCKED_AT = new Date(2026, 11, 4, 18, 5).toISOString()
  const old = key({
    kid: "old",
    expires_at: BLOCKED_AT,
    grace_until: BLOCKED_AT,
    remaining_days: 1,
    superseded_by_kid: "fresh",
  })
  const fresh = key({ kid: "fresh", supersedes_kid: "old" })
  const third = key({ kid: "third" })
  const revoked = (item: Key) =>
    key({
      ...item,
      status: "revoked",
      remaining_days: null,
      revoked_at: daysAgo(0),
      grace_until: null,
    })
  const graceOver = key({
    ...old,
    status: "expired",
    remaining_days: null,
    grace_until: null,
  })
  // Other scopes, each one part away, and a key of this scope that no longer works.
  const others = [
    key({ kid: "other-owner", owner: "jun" }),
    key({ kid: "other-team", team: "data" }),
    key({ kid: "other-project", project: "batch" }),
    key({ kid: "earlier", status: "superseded", remaining_days: null }),
  ]
  const worksOn = (item: Key) =>
    `같은 범위의 키 ${item.kid}는 ${formatTimestamp(item.expires_at)}까지 계속 동작합니다.`
  const NOTHING_ELSE = "같은 범위에 동작하는 다른 키가 없습니다."

  const states: {
    state: string
    keys: Key[]
    old: {
      status: string
      end: string
      expiringSoon: number
      note: string | null
    }
    // The scope's other key, and what its revoke dialog adds.
    other: { key: Key; note: string | null }
  }[] = [
    {
      state: "just reissued",
      keys: [old, fresh],
      old: {
        status: "grace",
        end: "18:05에 막힘",
        expiringSoon: 0,
        note: worksOn(fresh),
      },
      other: { key: fresh, note: worksOn(old) },
    },
    {
      state: "the new key revoked",
      keys: [old, revoked(fresh)],
      old: {
        status: "expiring",
        end: "18:05에 막힘",
        expiringSoon: 1,
        note: NOTHING_ELSE,
      },
      other: { key: revoked(fresh), note: null },
    },
    {
      state: "the new key revoked and a third one issued",
      keys: [old, revoked(fresh), third],
      old: {
        status: "grace",
        end: "18:05에 막힘",
        expiringSoon: 0,
        note: worksOn(third),
      },
      other: { key: third, note: worksOn(old) },
    },
    {
      state: "the old key revoked",
      keys: [revoked(old), fresh],
      old: { status: "revoked", end: "폐기한 날", expiringSoon: 0, note: null },
      other: { key: fresh, note: null },
    },
    {
      state: "the 24 hours over",
      keys: [graceOver, fresh],
      old: {
        status: "expired",
        end: "교체 유예 끝남",
        expiringSoon: 0,
        note: null,
      },
      other: { key: fresh, note: null },
    },
    {
      state: "both revoked",
      keys: [revoked(old), revoked(fresh)],
      old: { status: "revoked", end: "폐기한 날", expiringSoon: 0, note: null },
      other: { key: revoked(fresh), note: null },
    },
    {
      state: "the new key revoked and the 24 hours over",
      keys: [graceOver, revoked(fresh)],
      old: {
        status: "expired",
        end: "교체 유예 끝남",
        expiringSoon: 0,
        note: null,
      },
      other: { key: revoked(fresh), note: null },
    },
  ]

  it.each(states)("$state", ({ keys, old: expected, other }) => {
    const list = [...others, ...keys]
    const item = keys[0]
    expect(keyDisplayStatus(item, list)).toBe(expected.status)
    expect(keyEnd(item).note).toBe(expected.end)
    expect(keyFigures(list, NOW).expiringSoon).toBe(expected.expiringSoon)
    expect(revokeNote(item, list)).toBe(expected.note)
    expect(revokeNote(other.key, list)).toBe(other.note)
  })

  it("a backend older than this screen names no grace: the key is a plain active one", () => {
    const older = key({ remaining_days: 20 })
    delete older.grace_until
    const list = [older, fresh]
    expect(keyDisplayStatus(older, list)).toBe("active")
    expect(keyEnd(older).note).toBe("20일 남음")
    expect(revokeNote(older, [older])).toBeNull()
  })

  it("both keys count as active", () => {
    expect(keyFigures([old, fresh], NOW).active).toBe(2)
  })

  it("the 만료 column gives the time the old key is blocked", () => {
    expect(keyEnd(old).at).toBe(BLOCKED_AT)
  })
})

describe("withKey", () => {
  const old = key({
    kid: "old",
    grace_until: daysAgo(-1),
    expires_at: daysAgo(-1),
    remaining_days: 1,
    superseded_by_kid: "new",
  })
  const fresh = key({ kid: "new", supersedes_kid: "old" })
  const revoked = key({
    ...fresh,
    status: "revoked",
    revoked_at: daysAgo(0),
    remaining_days: null,
  })
  const loaded: KeyList = {
    keys: [old, fresh].map((item) => ({ ...item, last_used_at: daysAgo(1) })),
    last_used_available: true,
  }

  it("the list holds the key as the answer gives it, and when it was last used", () => {
    expect(withKey(loaded, revoked)).toEqual({
      keys: [
        { ...old, last_used_at: daysAgo(1) },
        { ...revoked, last_used_at: daysAgo(1) },
      ],
      last_used_available: true,
    })
  })

  it("the new key just revoked is not said to go on working", () => {
    const { keys } = withKey(loaded, revoked)
    expect(revokeNote(keys[0], keys)).toBe(
      "같은 범위에 동작하는 다른 키가 없습니다."
    )
    expect(keyDisplayStatus(keys[0], keys)).toBe("expiring")
  })
})

describe("withReissued", () => {
  const SECRET = "raw-value-shown-once"
  const old = key({ kid: "old", label: "batch" })
  const list = (...keys: Key[]): KeyList => ({
    keys: keys.map((item) => ({ ...item, last_used_at: daysAgo(1) })),
    last_used_available: true,
  })
  const answer = (replaced: Partial<Key>): ReissuedKey => ({
    ...key({ kid: "new", label: "batch", supersedes_kid: "old" }),
    secret: SECRET,
    replaced_key: { ...old, superseded_by_kid: "new", ...replaced },
  })
  const kept = answer({
    grace_until: daysAgo(-1),
    expires_at: daysAgo(-1),
    remaining_days: 1,
  })
  const blocked = answer({
    status: "superseded",
    superseded_at: daysAgo(0),
    remaining_days: null,
  })

  it.each([
    ["kept", kept],
    ["blocked", blocked],
  ])("the old key %s: no raw value in the list", (_, reissued) => {
    const result = withReissued(list(old), reissued)
    expect(JSON.stringify(result)).not.toContain(SECRET)
    for (const item of result.keys) {
      expect(item).not.toHaveProperty("secret")
      expect(item).not.toHaveProperty("replaced_key")
    }
  })

  it("the list holds the new key first, not used yet, and the old key as the answer gives it", () => {
    const bystander = key({ kid: "bystander" })
    const before = list(old, bystander)
    const result = withReissued(before, kept)
    expect(result.keys).toEqual([
      {
        ...key({ kid: "new", label: "batch", supersedes_kid: "old" }),
        last_used_at: null,
      },
      { ...kept.replaced_key, last_used_at: daysAgo(1) },
      { ...bystander, last_used_at: daysAgo(1) },
    ])
    // The list it was is left as it was.
    expect(before).toEqual(list(old, bystander))
  })

  it("right after it, the two keys name each other", () => {
    const { keys } = withReissued(list(old), kept)
    const [fresh, replaced] = keys
    expect(keyDisplayStatus(replaced, keys)).toBe("grace")
    expect(revokeNote(replaced, keys)).toContain("같은 범위의 키 new는")
    expect(revokeNote(fresh, keys)).toContain("같은 범위의 키 old는")
  })

  it("an old key blocked at once is superseded, and its lineage leads to the new one", () => {
    const { keys } = withReissued(list(old), blocked)
    const [fresh, replaced] = keys
    expect(keyDisplayStatus(replaced, keys)).toBe("superseded")
    expect(keyLineage(replaced, keys).next).toEqual({
      kid: "new",
      listed: true,
    })
    expect(revokeNote(fresh, keys)).toBeNull()
  })

  it("a list that does not hold the old key is left as it is", () => {
    const other = list(key({ kid: "other", status: "expired" }))
    expect(withReissued(other, kept)).toBe(other)
  })

  it("an answer without the old key, from an older backend, leaves the list as it is", () => {
    const before = list(old)
    const older = { ...kept }
    delete older.replaced_key
    expect(withReissued(before, older)).toBe(before)
  })

  it("a list that holds the new key already does not hold it twice", () => {
    const before = list(key({ kid: "new" }), old)
    expect(withReissued(before, kept).keys.map((item) => item.kid)).toEqual([
      "new",
      "old",
    ])
  })
})

describe("withIssued", () => {
  const SECRET = "raw-value-shown-once"
  const issued: IssuedKey = { ...key({ kid: "third" }), secret: SECRET }
  const list = (...keys: Key[]): KeyList => ({
    keys: keys.map((item) => ({ ...item, last_used_at: daysAgo(1) })),
    last_used_available: true,
  })
  const old = key({
    kid: "old",
    grace_until: daysAgo(-1),
    expires_at: daysAgo(-1),
    remaining_days: 1,
    superseded_by_kid: "new",
  })
  const revoked = key({
    kid: "new",
    status: "revoked",
    revoked_at: daysAgo(0),
    remaining_days: null,
    supersedes_kid: "old",
  })

  it("issued where only the replaced key works: first in the list, without its raw value, and the two name each other", () => {
    const before = list(revoked, old)
    expect(keyDisplayStatus(before.keys[1], before.keys)).toBe("expiring")

    const result = withIssued(before, issued)
    expect(result.keys).toEqual([
      { ...key({ kid: "third" }), last_used_at: null },
      ...before.keys,
    ])
    expect(JSON.stringify(result)).not.toContain(SECRET)
    expect(result.keys[0]).not.toHaveProperty("secret")
    const [third, , replaced] = result.keys
    expect(keyDisplayStatus(replaced, result.keys)).toBe("grace")
    expect(revokeNote(replaced, result.keys)).toContain(
      "같은 범위의 키 third는"
    )
    expect(revokeNote(third, result.keys)).toContain("같은 범위의 키 old는")
  })

  it("a list that holds the new key already does not hold it twice", () => {
    const before = list(key({ kid: "third" }), revoked, old)
    expect(withIssued(before, issued)).toBe(before)
  })

  it("a list where no key of its owner, team and project works is left as it is", () => {
    const other = list(revoked, key({ kid: "other", project: "batch" }))
    expect(withIssued(other, issued)).toBe(other)
  })
})

describe("keyLastUsed", () => {
  it("a used key: how long ago, with the time itself", () => {
    const at = daysAgo(1)
    expect(keyLastUsed({ last_used_at: at }, true, NOW)).toEqual({
      at,
      text: "1일 전",
    })
  })

  it("a key with no record says so", () => {
    expect(keyLastUsed({ last_used_at: null }, true, NOW)).toEqual({
      at: null,
      text: "기록 없음",
    })
  })

  it("times that could not be read are not 'no record'", () => {
    expect(keyLastUsed({ last_used_at: null }, false, NOW)).toEqual({
      at: null,
      text: "읽지 못함",
    })
  })
})
