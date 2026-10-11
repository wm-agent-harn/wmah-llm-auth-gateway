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
export const AUDIT_PATH = `${API_PREFIX}/audit`
export const USAGE_SUMMARY_PATH = `${API_PREFIX}/usage/summary`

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

// schemas.py CONSOLE_USERNAME_PATTERN.
export const CONSOLE_USERNAME_PATTERN = "^[a-z0-9][a-z0-9._-]{1,31}$"

// audit_pg.py SEARCH_MAX_LIMIT.
export const AUDIT_PAGE_MAX_LIMIT = 200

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
] as const
export const ACTOR_KINDS = [
  "admin_ui",
  "bootstrap_admin_bearer",
  "console_user",
] as const

// --- UI choices -------------------------------------------------------------------------

// An active key with this many days left or fewer is highlighted as about to expire.
export const EXPIRING_SOON_DAYS = 7

export const AUDIT_PAGE_SIZE = 50

// The quick choices that fill a search period. The period itself is always required.
export const PERIOD_PRESETS_HOURS = [24, 24 * 7, 24 * 30] as const

export const TOAST_TIMEOUT_MS = 5000
