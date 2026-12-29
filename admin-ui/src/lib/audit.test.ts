import { describe, expect, it } from "vitest"

import { EMPTY_AUDIT_FILTERS } from "@/lib/api"
import type { AuditEvent } from "@/lib/api-types"
import { formatTimestamp } from "@/lib/format"
import {
  eventFields,
  eventOutcome,
  eventSummary,
  isFailedProxyOutcome,
  noEventsNote,
} from "@/lib/audit"

function event(overrides: Partial<AuditEvent>): AuditEvent {
  return {
    stream_entry_id: "1-0",
    event_kind: "proxy_usage",
    phase: null,
    occurred_at: "2026-12-03T00:00:00+00:00",
    correlation_id: null,
    route: null,
    kid: null,
    owner: null,
    team: null,
    project: null,
    model: null,
    result: null,
    http_status: null,
    error_category: null,
    provider_status_code: null,
    provider_usage: null,
    action: null,
    actor: null,
    status_after: null,
    label: null,
    provider: null,
    changes: null,
    grace_until: null,
    ...overrides,
  }
}

// A reissue that kept the old key for a while (#130).
const KEPT = {
  event_kind: "admin_lifecycle",
  action: "supersede",
  status_after: "superseded",
  grace_until: "2026-12-04T09:05:00+00:00",
}

describe("eventOutcome", () => {
  it("joins the outcome fields that are set", () => {
    expect(eventOutcome(event({ result: "success", http_status: 200 }))).toBe(
      "success · 200"
    )
    expect(eventOutcome(event({ status_after: "revoked" }))).toBe("revoked")
    expect(eventOutcome(event({ result: "" }))).toBe("—")
  })

  it("a replaced key that goes on working says until when", () => {
    expect(eventOutcome(event(KEPT))).toBe(
      `superseded · 유예 ${formatTimestamp(KEPT.grace_until)}까지`
    )
  })
})

describe("an event from a backend older than this screen", () => {
  it("says nothing of a grace it does not name", () => {
    const older = event({ ...KEPT })
    delete older.grace_until
    expect(eventOutcome(older)).toBe("superseded")
    expect(eventSummary(older)).toBe("교체")
    expect(
      eventFields(older).find((field) => field.name === "grace_until")?.value
    ).toBeNull()
  })
})

describe("isFailedProxyOutcome", () => {
  const outcome = (result: string | null) =>
    event({ event_kind: "proxy_usage", phase: "outcome", result })

  it("marks a proxy outcome whose result is not success", () => {
    for (const result of [
      "provider_error",
      "auth_failure",
      "unsupported_stream",
      "upstream_timeout",
    ]) {
      expect(isFailedProxyOutcome(outcome(result)), result).toBe(true)
    }
  })

  it("leaves a success, an attempt with no result yet and every other kind plain", () => {
    expect(isFailedProxyOutcome(outcome("success"))).toBe(false)
    expect(isFailedProxyOutcome(outcome(null))).toBe(false)
    expect(isFailedProxyOutcome(outcome(""))).toBe(false)
    expect(
      isFailedProxyOutcome(
        event({ event_kind: "proxy_usage", phase: "attempt", result: null })
      )
    ).toBe(false)
    for (const kind of ["admin_lifecycle", "console_lifecycle", "ledger_gap"]) {
      expect(
        isFailedProxyOutcome(event({ event_kind: kind, result: "failed" })),
        kind
      ).toBe(false)
    }
  })

  it("does not change the text the result column shows", () => {
    const failed = outcome("provider_error")
    expect(eventOutcome({ ...failed, http_status: 502 })).toBe(
      "provider_error · 502"
    )
  })
})

describe("eventSummary", () => {
  it("an admin action: what was done and by whom", () => {
    expect(
      eventSummary(
        event({
          event_kind: "admin_lifecycle",
          action: "issue",
          actor: { kind: "admin_ui", id: "alice" },
        })
      )
    ).toBe("발급 · admin_ui · alice")
  })

  it("a proxy call: the route and its result", () => {
    expect(
      eventSummary(
        event({ route: "/v1/chat/completions", result: "provider_error" })
      )
    ).toBe("/v1/chat/completions · provider_error")
  })

  it("a replaced key that goes on working: until when, after who replaced it", () => {
    expect(
      eventSummary(event({ ...KEPT, actor: { kind: "admin_ui", id: "alice" } }))
    ).toBe(
      `교체 · admin_ui · alice, 유예 ${formatTimestamp(KEPT.grace_until)}까지`
    )
  })

  it("with nothing else known, the kind", () => {
    expect(eventSummary(event({ event_kind: "ledger_gap" }))).toBe("기록 누락")
  })
})

describe("eventFields", () => {
  it("lists every field once, by the backend's name", () => {
    const names = eventFields(event({})).map((field) => field.name)
    expect(new Set(names).size).toBe(names.length)
    const backendFields = Object.keys(event({})).filter(
      (name) => name !== "actor"
    )
    expect(names).toEqual(expect.arrayContaining(backendFields))
    expect(names).toEqual(expect.arrayContaining(["actor.kind", "actor.id"]))
  })

  it("offers the request number, kid, owner, team and actor id as filters, and shows empty values as missing", () => {
    const fields = eventFields(
      event({
        correlation_id: "r-1",
        kid: "k-1",
        owner: "",
        http_status: 429,
        actor: { kind: "admin_ui", id: "alice" },
        provider_usage: { total_tokens: 12 },
        provider: "demo",
        changes: { offered: [true, false] },
      })
    )
    const byName = Object.fromEntries(
      fields.map((field) => [field.name, field])
    )
    expect(byName.correlation_id).toEqual({
      name: "correlation_id",
      value: "r-1",
      filter: "correlation_id",
    })
    expect(byName.kid).toEqual({ name: "kid", value: "k-1", filter: "kid" })
    expect(byName.owner.value).toBeNull()
    expect(byName["actor.id"]).toEqual({
      name: "actor.id",
      value: "alice",
      filter: "actor_id",
    })
    expect(byName.http_status.value).toBe("429")
    expect(byName.provider_usage.value).toBe('{"total_tokens":12}')
    expect(byName.provider.value).toBe("demo")
    expect(byName.changes.value).toBe('{"offered":[true,false]}')
    expect(
      fields.filter((field) => field.filter).map((field) => field.filter)
    ).toEqual(["correlation_id", "kid", "owner", "team", "actor_id"])
  })
})

describe("noEventsNote", () => {
  it("says why a request number may have no events", () => {
    expect(
      noEventsNote({ ...EMPTY_AUDIT_FILTERS, correlation_id: "r-1" })
    ).toBe(
      "이 기간에 기록이 없는 요청 번호 · 방금 보낸 요청은 1분쯤 뒤에 나옴 · 오래된 요청이면 기간을 넓히세요"
    )
  })

  it("says nothing of the number when there is none, or when another filter may have left its events out", () => {
    expect(noEventsNote(EMPTY_AUDIT_FILTERS)).toBeNull()
    expect(noEventsNote({ ...EMPTY_AUDIT_FILTERS, kid: "k-1" })).toBeNull()
    expect(
      noEventsNote({
        ...EMPTY_AUDIT_FILTERS,
        correlation_id: "r-1",
        kid: "k-1",
      })
    ).toBeNull()
  })
})
