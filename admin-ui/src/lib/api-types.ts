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
  // When a replaced key that a reissue kept working is blocked (#130); null for every other key.
  // A backend rolled back under an open screen leaves this out, and the two fields below as well.
  grace_until?: string | null
}

// The one response that carries a raw key: an issue or a reissue. Shown once.
export type IssuedKey = Key & { secret: string }

// A reissue's answer: the new key, and the key it replaced as it now is.
export type ReissuedKey = IssuedKey & { replaced_key?: Key }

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

// A price per 1,000,000 tokens, from 00:00 UTC on `effective_from` (YYYY-MM-DD) to the next
// row's date. Amounts are decimal text, so that nothing rounds them.
export type ModelPrice = {
  effective_from: string
  currency: string
  input_per_1m: string
  cached_input_per_1m: string
  // Left out when the model has none: a request that wrote to the cache then has no price.
  cache_write_per_1m?: string
  output_per_1m: string
}

// model_table.py ModelEntry (#127), and whether callers can use it now: `offered` (not stopped)
// and its provider connected.
export type Model = {
  name: string
  provider: string
  provider_model: string
  max_output_tokens: number | null
  features: string[] | null
  prices: ModelPrice[]
  offered: boolean
  revision: number
  served: boolean
}

// The table, and what a model in it may name. `providers` is what the last gateway to start is
// connected to, empty until one has; `unreadable` names the entries the backend cannot read.
export type ModelList = {
  providers: string[]
  features: string[]
  models: Model[]
  unreadable: string[]
}

// What an add states. A limit that is no number goes as it was typed.
export type ModelDefinition = {
  name: string
  provider: string
  provider_model: string
  max_output_tokens?: number | string
  features?: string[]
  price?: ModelPrice
}

// The whole definition again, and the revision it is based on.
export type ModelEdit = ModelDefinition & {
  revision: number
  correct_price?: true
}

export type ModelImport = { imported: number; not_served: string[] }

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
  // On the outcome of a request that was sent to a provider.
  provider: string | null
  // On a change to a model: {field: [before, after]}.
  changes: Record<string, unknown> | null
  // On the supersede of a key that was kept working: when it is blocked.
  grace_until?: string | null
}

export type AuditPage = {
  events: AuditEvent[]
  next_cursor: string | null
}

export type SummaryBy = "kid" | "owner" | "team" | "project" | "model"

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

// Decimal text, so that nothing rounds it.
export type Money = { currency: string; amount: string }

export type UsageCounts = {
  requests: number
  successes: number
  total_tokens: number
  // One per currency; empty when no request has an amount.
  cost: Money[]
  // Requests `cost` leaves out: their tokens are known but not the price that day, and the
  // provider may have charged for them but their tokens are not known.
  unpriced_requests: number
  unmeasured_requests: number
}

export type UsageSummary = {
  by: SummaryBy
  // The leading named groups, and the requests that name none (`key` null), whatever its rank.
  rows: (UsageCounts & { key: string | null })[]
  // Every named group past those, `folded` of them, in one.
  other: (UsageCounts & { folded: number }) | null
  // `rows` and `other` together: the whole period.
  total: UsageCounts
}

// How long the provider took over the requests it answered or timed out on, per model.
export type UsageLatency = {
  rows: {
    model: string | null
    answers: number
    p50_ms: number
    p95_ms: number
  }[]
}
