// Every path, header name, limit and timing the UI depends on, in one place.
//
// The first group restates the backend's contract (src/llm_auth_gateway/admin_app/app.py,
// vault.py, schemas.py); the E2E lane runs against that backend, so a drift between the two
// goes red there.

import type { KeyStatus } from "./api-types.ts"

// --- the backend's contract ---------------------------------------------------------------

// The backend serves this build at the root of its own origin (app.py mounts it at "/").
export const BASE_PATH = ""
export const API_PREFIX = "/api"
export const AUTH_PREFIX = "/auth"
export const LOGIN_PATH = `${AUTH_PREFIX}/login`
export const SESSION_PATH = `${AUTH_PREFIX}/session`
export const LOGOUT_PATH = `${AUTH_PREFIX}/logout`
export const KEYS_PATH = `${API_PREFIX}/keys`
export const ACCOUNTS_PATH = `${API_PREFIX}/accounts`
// A model's name goes in the body, never in the path: it may hold a slash (#127).
export const MODELS_PATH = `${API_PREFIX}/models`
export const MODELS_EDIT_PATH = `${MODELS_PATH}/edit`
export const MODELS_STOP_PATH = `${MODELS_PATH}/stop`
export const MODELS_RESUME_PATH = `${MODELS_PATH}/resume`
export const MODELS_EXPORT_PATH = `${MODELS_PATH}/export`
export const MODELS_IMPORT_PATH = `${MODELS_PATH}/import`
export const AUDIT_PATH = `${API_PREFIX}/audit`
export const USAGE_SUMMARY_PATH = `${API_PREFIX}/usage/summary`
export const USAGE_LATENCY_PATH = `${API_PREFIX}/usage/latency`
export const USAGE_TIMESERIES_PATH = `${API_PREFIX}/usage/timeseries`
export const AUDIT_HISTOGRAM_PATH = `${AUDIT_PATH}/histogram`
// The CSV exports (#95): the search's period and filters, every row, as a file.
export const AUDIT_EXPORT_PATH = `${AUDIT_PATH}/export`
export const USAGE_SUMMARY_EXPORT_PATH = `${USAGE_SUMMARY_PATH}/export`

// The one Content-Type a sign-in is accepted with (anything else is a 415).
export const JSON_MEDIA_TYPE = "application/json"
// Sent on every state-changing request; the token comes from the session body.
export const CSRF_HEADER_NAME = "x-csrf-token"

// Recorded as the actor kind of every event this app causes.
export const ADMIN_ACTOR_KIND = "admin_ui"

// vault.py: a key lives 1 to 365 days; issued without ttl_days it gets 30, and a reissue
// without one gets the lifetime the replaced key was issued with, counted from now.
export const MIN_TTL_DAYS = 1
export const MAX_TTL_DAYS = 365
export const DEFAULT_TTL_DAYS = 30

// vault.py REISSUE_GRACE: how long a reissue can keep the old key working.
// tests/unit/test_admin_app_buckets.py reads this line and fails when the two differ.
export const REISSUE_GRACE_HOURS = 24

// schemas.py CONSOLE_USERNAME_PATTERN.
export const CONSOLE_USERNAME_PATTERN = "^[a-z0-9][a-z0-9._-]{1,31}$"

// audit_pg.py SEARCH_MAX_LIMIT.
export const AUDIT_PAGE_MAX_LIMIT = 200

// audit_pg.py MAX_BUCKETS: the most buckets one chart read returns; more is a 400.
// tests/unit/test_admin_app_buckets.py reads this line and fails when the two differ.
export const MAX_CHART_BUCKETS = 31 * 24

// The values the backend writes into these fields (usage.py, schemas.py).
export const KEY_STATUSES = [
  "active",
  "revoked",
  "expired",
  "superseded",
] as const satisfies readonly KeyStatus[]
export const EVENT_KINDS = [
  "proxy_usage",
  "admin_lifecycle",
  "console_lifecycle",
  "model_lifecycle",
  "ledger_gap",
] as const
export const ACTIONS = [
  "issue",
  "revoke",
  "supersede",
  "create",
  "reset",
  "delete",
  "offboard",
  "add",
  "update",
  "stop",
  "resume",
  "import",
] as const
export const ACTOR_KINDS = [
  "admin_ui",
  "bootstrap_admin_bearer",
  "console_user",
  "gateway_start",
] as const
// The proxy_usage event kind, and the result its outcome carries when the provider answered
// below 400 (routers/openai.py). Every other result of an outcome — provider_error,
// auth_failure, unsupported_stream, a provider failure's category — is a call that failed.
export const PROXY_USAGE_KIND =
  "proxy_usage" satisfies (typeof EVENT_KINDS)[number]
export const PROXY_SUCCESS_RESULT = "success"

// --- UI choices -------------------------------------------------------------------------

// The locale every date, time, number and time-zone name is written in.
export const UI_LOCALE = "ko-KR"

// An active key with this many days left or fewer is highlighted as about to expire.
export const EXPIRING_SOON_DAYS = 7

// The key screen's "recently revoked" figure counts keys revoked this many days back.
export const RECENT_REVOKED_DAYS = 30

// The key drawer's recent history: the audit events of the key over this many days, at most
// this many of them.
export const KEY_HISTORY_DAYS = 30
export const KEY_HISTORY_LIMIT = 10

export const AUDIT_PAGE_SIZE = 50

// What a new price's currency field starts out with.
export const DEFAULT_CURRENCY = "USD"

// A usage row whose success rate is below this is marked 낮음 (warn colour and icon).
export const LOW_SUCCESS_RATE_PERCENT = 95

// Chart buckets by the length of the period: hours up to two days; the audit histogram then
// six-hour buckets up to two weeks; days beyond.
export const HOURLY_BUCKET_MAX_HOURS = 48
export const SIX_HOUR_BUCKET_MAX_DAYS = 14

// The per-key request trend draws this many kids one by one, the rest as one "other" line —
// as many as there are categorical chart colours (index.css --chart-key-*).
export const KEY_TREND_TOP = 3

// Below this width a chart labels fewer x ticks.
export const CHART_NARROW_WIDTH_PX = 520

// The quick choices that fill a search period. The period itself is always required.
export const PERIOD_PRESETS_HOURS = [24, 24 * 7, 24 * 30] as const

// The period each screen opens with, already searched (#94): the last day of audit, the last
// week of usage. Each is one of the presets, so the screen shows that preset as chosen.
export const AUDIT_OPENING_PERIOD_HOURS = 24
export const USAGE_OPENING_PERIOD_HOURS = 24 * 7

export const TOAST_TIMEOUT_MS = 5000
