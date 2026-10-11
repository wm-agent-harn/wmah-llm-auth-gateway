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

export type KeyList = { keys: Key[] }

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

// audit_pg.py _EVENT_COLUMNS; empty values arrive as null.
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

export type UsageSummary = {
  by: SummaryBy
  rows: {
    key: string
    requests: number
    successes: number
    total_tokens: number
  }[]
}
