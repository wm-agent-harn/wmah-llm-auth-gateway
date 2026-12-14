// Response shapes of the LAG admin API (src/llm_auth_gateway/admin_app/app.py, audit_pg.py).

export type Session = {
  username: string
  csrf_token: string
}

// vault.py SecretStatus.
export type KeyStatus = "active" | "revoked" | "expired" | "superseded"

// app.py _key: the public projection of a key record. Never the secret or its verifier.
export type Key = {
  kid: string
  owner: string
  team: string
  project: string | null
  label: string | null
  status: KeyStatus
  created_at: string
  expires_at: string
  // Whole days left, rounded up; null unless the key is active.
  remaining_days: number | null
  revoked_at: string | null
  superseded_at: string | null
  superseded_by_kid: string | null
  supersedes_kid: string | null
}

// The one response that carries a raw key: an issue or a reissue. Shown once.
export type IssuedKey = Key & { secret: string }

// A key as the list gives it (#95): with when it last served a proxy call, from the audit
// database (audit_pg.py last_used) — null when it has no such record, or when the times could
// not be read at all, which `last_used_available` false says for the whole list.
export type ListedKey = Key & { last_used_at: string | null }

export type KeyList = { keys: ListedKey[]; last_used_available: boolean }

export type Account = {
  username: string
  team: string
  created_at: string
  password_changed_at: string
}

// A create or a reset: the one response that carries the temporary password. Shown once.
export type AccountWithPassword = Account & { temporary_password: string }

export type AccountList = { accounts: Account[] }

export type OffboardResult = {
  username: string
  team: string
  revoked_kids: string[]
}

export type AuditActor = { kind?: string; id?: string }

// audit_pg.py EVENT_COLUMNS; empty values arrive as null.
export type AuditEvent = {
  stream_entry_id: string
  event_kind: string
  phase: string | null
  occurred_at: string
  correlation_id: string | null
  route: string | null
  kid: string | null
  owner: string | null
  team: string | null
  project: string | null
  model: string | null
  result: string | null
  http_status: number | null
  error_category: string | null
  provider_status_code: number | null
  provider_usage: Record<string, unknown> | null
  action: string | null
  actor: AuditActor | null
  status_after: string | null
  label: string | null
}

export type AuditPage = {
  events: AuditEvent[]
  next_cursor: string | null
}

export type SummaryBy = "kid" | "owner"

// audit_pg.py BUCKET_SQL: a chart bucket, aligned in the `tz` the request named.
export type UsageBucket = "hour" | "day"
export type HistogramBucket = "hour" | "6h" | "day"

export type UsagePoint = {
  // ISO, with the offset of the zone the buckets are aligned in.
  start: string
  requests: number
  successes: number
  total_tokens: number
}

export type UsageTimeseries = {
  bucket: UsageBucket
  tz: string
  points: UsagePoint[]
}

// A per-key series of a group_by=kid read: a leading kid, or every other kid folded into
// one (`other`, with how many it folded). Leaders come first, by requests over the period.
export type UsageSeries =
  | { key: string; other: false; points: UsagePoint[] }
  | { key: null; other: true; folded: number; points: UsagePoint[] }

export type UsageKeySeries = {
  bucket: UsageBucket
  tz: string
  group_by: "kid"
  top: number
  series: UsageSeries[]
}

export type HistogramPoint = { start: string; count: number }

export type AuditHistogram = {
  bucket: HistogramBucket
  tz: string
  points: HistogramPoint[]
}

export type UsageSummary = {
  by: SummaryBy
  rows: {
    key: string
    requests: number
    successes: number
    total_tokens: number
  }[]
}
