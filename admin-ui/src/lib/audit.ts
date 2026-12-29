// How an audit event is shown: its outcome in the table, a one-line summary in the key
// drawer, and every field in the event drawer. Pure: the event in.

import type { AuditFilters } from "@/lib/api"
import type { AuditEvent } from "@/lib/api-types"
import { PROXY_SUCCESS_RESULT, PROXY_USAGE_KIND } from "@/lib/constants"
import { formatActor, formatTimestamp } from "@/lib/format"
import { ACTION_LABELS, EVENT_KIND_LABELS, labelOf } from "@/lib/labels"

/** Until when a replaced key goes on working, on the event of a reissue that kept it. */
function graceNote(event: AuditEvent): string | null {
  return event.grace_until == null
    ? null
    : `유예 ${formatTimestamp(event.grace_until)}까지`
}

/** The result column: the outcome fields that are set, joined. */
export function eventOutcome(event: AuditEvent): string {
  return (
    [event.result, event.http_status, event.status_after, graceNote(event)]
      .filter((part) => part !== null && part !== "")
      .join(" · ") || "—"
  )
}

/** A proxy call that did not succeed: an outcome whose result is anything but success. The
 * result column marks it (warn, never red); its text is eventOutcome's, unchanged. An attempt
 * carries no result yet, and no other kind of event is a proxy call. */
export function isFailedProxyOutcome(event: AuditEvent): boolean {
  return (
    event.event_kind === PROXY_USAGE_KIND &&
    event.result !== null &&
    event.result !== "" &&
    event.result !== PROXY_SUCCESS_RESULT
  )
}

/** One line for the key drawer's history: what happened, then the outcome and who did it. */
export function eventSummary(event: AuditEvent): string {
  const what = event.action
    ? labelOf(ACTION_LABELS, event.action)
    : (event.route ?? labelOf(EVENT_KIND_LABELS, event.event_kind))
  const detail = [
    event.result,
    event.actor ? formatActor(event.actor) : null,
    graceNote(event),
  ]
    .filter((part): part is string => part !== null && part !== "")
    .join(", ")
  return detail ? `${what} · ${detail}` : what
}

/** Why a search by a request number alone found nothing; null for any other search. Another
 * filter beside it may be what left the request's events out. */
export function noEventsNote(filters: AuditFilters): string | null {
  const set = Object.entries(filters).filter(([, value]) => value !== "")
  return set.length === 1 && set[0][0] === "correlation_id"
    ? "이 기간에 기록이 없는 요청 번호 · 방금 보낸 요청은 1분쯤 뒤에 나옴 · 오래된 요청이면 기간을 넓히세요"
    : null
}

export type EventField = {
  // The backend's own field name; the actor's two parts as actor.kind and actor.id.
  name: string
  value: string | null
  // The search filter this value can be put into, when there is one.
  filter?: keyof AuditFilters
}

/** Every field of an event, in the backend's order, for the event drawer. */
export function eventFields(event: AuditEvent): EventField[] {
  const text = (value: string | number | null): string | null =>
    value === null || value === "" ? null : String(value)
  const json = (value: Record<string, unknown> | null): string | null =>
    value === null ? null : JSON.stringify(value)
  return [
    { name: "stream_entry_id", value: event.stream_entry_id },
    { name: "event_kind", value: event.event_kind },
    { name: "phase", value: text(event.phase) },
    { name: "occurred_at", value: event.occurred_at },
    {
      name: "correlation_id",
      value: text(event.correlation_id),
      filter: "correlation_id",
    },
    { name: "route", value: text(event.route) },
    { name: "kid", value: text(event.kid), filter: "kid" },
    { name: "owner", value: text(event.owner), filter: "owner" },
    { name: "team", value: text(event.team), filter: "team" },
    { name: "project", value: text(event.project) },
    { name: "model", value: text(event.model) },
    { name: "result", value: text(event.result) },
    { name: "http_status", value: text(event.http_status) },
    { name: "error_category", value: text(event.error_category) },
    { name: "provider_status_code", value: text(event.provider_status_code) },
    { name: "provider_usage", value: json(event.provider_usage) },
    { name: "action", value: text(event.action) },
    { name: "actor.kind", value: text(event.actor?.kind ?? null) },
    {
      name: "actor.id",
      value: text(event.actor?.id ?? null),
      filter: "actor_id",
    },
    { name: "status_after", value: text(event.status_after) },
    { name: "label", value: text(event.label) },
    { name: "provider", value: text(event.provider) },
    { name: "changes", value: json(event.changes) },
    { name: "grace_until", value: text(event.grace_until ?? null) },
  ]
}
