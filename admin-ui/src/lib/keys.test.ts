import { describe, expect, it } from "vitest"

import type { Key } from "@/lib/api-types"
import { EXPIRING_SOON_DAYS, RECENT_REVOKED_DAYS } from "@/lib/constants"
import {
  keyDisplayStatus,
  keyEnd,
  keyFigures,
  keyLastUsed,
  keyLineage,
  supersededBy,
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
    ...overrides,
  }
}

describe("keyDisplayStatus", () => {
  it("sets an active key near its end apart", () => {
    expect(
      keyDisplayStatus({ status: "active", remaining_days: EXPIRING_SOON_DAYS })
    ).toBe("expiring")
    expect(
      keyDisplayStatus({
        status: "active",
        remaining_days: EXPIRING_SOON_DAYS + 1,
      })
    ).toBe("active")
  })

  it.each(["revoked", "expired", "superseded"] as const)(
    "a %s key shows its status",
    (status) => {
      expect(keyDisplayStatus({ status, remaining_days: null })).toBe(status)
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

describe("supersededBy", () => {
  it("a reissued key is superseded by the new kid and no longer active", () => {
    const old = key({ kid: "k-old" })
    const replaced = supersededBy(old, "k-new")
    expect(replaced).toMatchObject({
      kid: "k-old",
      status: "superseded",
      remaining_days: null,
      superseded_by_kid: "k-new",
    })
    expect(keyDisplayStatus(replaced)).toBe("superseded")
    expect(keyLineage(replaced, []).next).toEqual({
      kid: "k-new",
      listed: false,
    })
    // The key it was is left as it was.
    expect(old.status).toBe("active")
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
