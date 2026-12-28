// The PostgreSQL audit rows the lane starts with, and what the specs expect of them.
//
// Nothing copies the Redis stream into PostgreSQL during the lane (that is wmah-data's
// sink, not part of this app), so the audit and usage screens read exactly these rows — the
// same approach as the backend's audit_pg_harness.py. Times are relative to the
// INSERT's now(), so every figure for "the last 24 hours" is fixed.

export const SEED = {
  owner: "seed-owner",
  otherOwner: "seed-other",
  kid: "k-seed-1",
  otherKid: "k-seed-2",
  // proxy_usage outcomes inside the last 24 hours, per owner.
  requests24h: { "seed-owner": 4, "seed-other": 1 },
  successes24h: { "seed-owner": 3, "seed-other": 1 },
  tokens24h: { "seed-owner": 300, "seed-other": 50 },
  // admin_ui events by alice inside the last 24 hours, and how many of them are on `kid`.
  aliceAdminEvents24h: 2,
  aliceAdminEventsOnKid24h: 1,
} as const

type Row = {
  id: string
  kind: string
  agoMinutes: number
  // How long before `agoMinutes` ago the row is, in seconds: an attempt, before its outcome.
  secondsBefore?: number
  correlationId?: string
  route: string
  kid: string | null
  owner: string | null
  team: string | null
  project?: string
  model?: string
  phase?: string
  action?: string
  actor?: { kind: string; id: string }
  result?: string
  providerStatusCode?: number
  tokens?: number
  usage?: Record<string, unknown>
  statusAfter?: string
}

const { owner, otherOwner, kid, otherKid } = SEED
const ALICE = { kind: "admin_ui", id: "alice" }
const BEARER = { kind: "bootstrap_admin_bearer", id: "bootstrap_admin" }

const proxy = (
  id: string,
  agoMinutes: number,
  rowKid: string,
  rowOwner: string,
  result: string,
  tokens: number
): Row => ({
  id,
  kind: "proxy_usage",
  agoMinutes,
  route: "/v1/chat/completions",
  kid: rowKid,
  owner: rowOwner,
  team: "seed-team",
  phase: "outcome",
  result,
  providerStatusCode: result === "success" ? 200 : undefined,
  tokens,
})

const ROWS: Row[] = [
  {
    id: "s-issue-1",
    kind: "admin_lifecycle",
    agoMinutes: 50,
    route: "/api/keys",
    kid,
    owner,
    team: "seed-team",
    action: "issue",
    actor: ALICE,
    statusAfter: "active",
  },
  {
    id: "s-create-1",
    kind: "console_lifecycle",
    agoMinutes: 55,
    route: "/api/accounts",
    kid: null,
    owner,
    team: "seed-team",
    action: "create",
    actor: ALICE,
  },
  {
    id: "s-revoke-bearer",
    kind: "admin_lifecycle",
    agoMinutes: 60,
    route: `/admin/secrets/${otherKid}/revoke`,
    kid: otherKid,
    owner: otherOwner,
    team: "seed-team",
    action: "revoke",
    actor: BEARER,
    statusAfter: "revoked",
  },
  proxy("s-proxy-1", 10, kid, owner, "success", 100),
  proxy("s-proxy-2", 20, kid, owner, "success", 100),
  proxy("s-proxy-3", 30, kid, owner, "success", 100),
  proxy("s-proxy-4", 40, kid, owner, "provider_error", 0),
  proxy("s-proxy-5", 45, otherKid, otherOwner, "success", 50),
  // Outside the last 24 hours: counted by a wider period only.
  proxy("s-proxy-old", 3 * 24 * 60, kid, owner, "success", 1000),
]

function quote(value: string | null | undefined): string {
  return value === null || value === undefined
    ? "null"
    : `'${value.replaceAll("'", "''")}'`
}

function json(value: unknown): string {
  return value === undefined ? "null" : `${quote(JSON.stringify(value))}::jsonb`
}

function rowSql(row: Row): string {
  return `(${[
    quote(row.id),
    quote(row.kind),
    quote(row.phase),
    `now() - interval '${row.agoMinutes} minutes ${row.secondsBefore ?? 0} seconds'`,
    quote(row.correlationId),
    quote(row.route),
    quote(row.kid),
    quote(row.owner),
    quote(row.team),
    quote(row.project),
    quote(row.model),
    quote(row.action),
    json(row.actor),
    quote(row.result),
    String(row.providerStatusCode ?? null),
    json(
      row.tokens === undefined
        ? undefined
        : { total_tokens: row.tokens, ...row.usage }
    ),
    quote(row.statusAfter),
    "'{}'::jsonb",
  ].join(", ")})`
}

/** One statement, so every row shares one now(). */
function insertSql(rows: readonly Row[]): string {
  return (
    "insert into lag_audit.usage_events (stream_entry_id, event_kind, phase, occurred_at, " +
    "correlation_id, route, kid, owner, team, project, model, action, actor, result, " +
    "provider_status_code, provider_usage, status_after, raw) " +
    `values ${rows.map(rowSql).join(", ")};`
  )
}

export function seedSql(): string {
  return insertSql(ROWS)
}

// Older than the periods the specs count in (the last day or week): the counts in SEED and the
// specs' own counts stay what they are whichever spec runs first. A longer period is read only
// for a kind of event the seed has none of, or by a value only the spec's own rows hold.
export const BEYOND_SPEC_PERIODS_MINUTES = 8 * 24 * 60

/** The stream id of the attempt written with the outcome `id`. */
export function attemptId(id: string): string {
  return `${id}-attempt`
}

export type ProxyOutcome = {
  id: string
  kid: string
  owner: string
  // The seed's own team when left out; null is a request that named none.
  team?: string | null
  project?: string
  model?: string
  result: string
  agoMinutes: number
  tokens?: number
  // What the provider's usage says besides the total: without it, no amount can be worked out.
  usage?: Record<string, unknown>
  // With it the request's attempt is written too, this long before its outcome.
  tookSeconds?: number
}

/** proxy_usage outcomes a spec brings itself — for keys it issued, whose kids are known only
 * then, or over a period of its own — as the lane's own rows are written. An outcome's `id` is
 * its request's number as well. Each must be at least BEYOND_SPEC_PERIODS_MINUTES old. */
export function proxyOutcomesSql(outcomes: readonly ProxyOutcome[]): string {
  for (const outcome of outcomes) {
    if (outcome.agoMinutes < BEYOND_SPEC_PERIODS_MINUTES)
      throw new RangeError(
        `${outcome.id} would land inside a period a spec reads`
      )
  }
  return insertSql(
    outcomes.flatMap((outcome) => {
      const row: Row = {
        ...proxy(
          outcome.id,
          outcome.agoMinutes,
          outcome.kid,
          outcome.owner,
          outcome.result,
          outcome.tokens ?? 0
        ),
        correlationId: outcome.id,
        project: outcome.project,
        model: outcome.model,
        usage: outcome.usage,
      }
      if (outcome.team !== undefined) row.team = outcome.team
      if (outcome.tookSeconds === undefined) return [row]
      const attempt: Row = {
        ...row,
        id: attemptId(outcome.id),
        phase: "attempt",
        secondsBefore: outcome.tookSeconds,
        result: undefined,
        providerStatusCode: undefined,
        tokens: undefined,
      }
      return [attempt, row]
    })
  )
}

/** A stream entry of a model change much as wmah-data's sink copies it: every field, as the text
 * it is, in `raw`, and those the specs look at in their columns as well. Its time is
 * `agoMinutes` ago instead of its own. */
export function modelEventSql(
  entry: { id: string; fields: Record<string, string> },
  agoMinutes: number
): string {
  if (agoMinutes < BEYOND_SPEC_PERIODS_MINUTES)
    throw new RangeError(`${entry.id} would land inside a period a spec reads`)
  return (
    "insert into lag_audit.usage_events " +
    "(stream_entry_id, event_kind, occurred_at, route, action, actor, model, raw) " +
    `select id, raw->>'event_kind', now() - interval '${agoMinutes} minutes', raw->>'route', ` +
    "raw->>'action', (raw->>'actor')::jsonb, raw->>'model', raw " +
    `from (values (${quote(entry.id)}, ${json(entry.fields)})) as entry (id, raw);`
  )
}
