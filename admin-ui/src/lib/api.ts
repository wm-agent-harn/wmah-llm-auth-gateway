// The one way the UI talks to the backend.
//
// Three methods and no others: GET for reads, POST for state changes, and DELETE for the
// one route that is a deletion (a console account). Every request but a GET carries the
// session's CSRF token.

import type {
  AccountList,
  AccountWithPassword,
  AuditHistogram,
  AuditPage,
  HistogramBucket,
  IssuedKey,
  Key,
  KeyList,
  KeyStatus,
  OffboardResult,
  Session,
  SummaryBy,
  UsageBucket,
  UsageKeySeries,
  UsageSummary,
  UsageTimeseries,
} from "@/lib/api-types"
import {
  ACCOUNTS_PATH,
  AUDIT_EXPORT_PATH,
  AUDIT_HISTOGRAM_PATH,
  AUDIT_PATH,
  CSRF_HEADER_NAME,
  JSON_MEDIA_TYPE,
  KEYS_PATH,
  LOGIN_PATH,
  LOGOUT_PATH,
  SESSION_PATH,
  USAGE_SUMMARY_EXPORT_PATH,
  USAGE_SUMMARY_PATH,
  USAGE_TIMESERIES_PATH,
} from "@/lib/constants"

export type Method = "GET" | "POST" | "DELETE"

// --- errors ---------------------------------------------------------------------------

export const NETWORK_ERROR_CODE = "network_error"

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  // The rest of the error body: `detail` on a 422, the key lists of an incomplete offboard.
  readonly body: Record<string, unknown>

  constructor(
    status: number,
    code: string,
    body: Record<string, unknown> = {}
  ) {
    super(`${status} ${code}`)
    this.name = "ApiError"
    this.status = status
    this.code = code
    this.body = body
  }
}

export type ErrorKind =
  | "unauthenticated"
  | "invalid_credentials"
  | "locked"
  | "csrf"
  | "not_found"
  | "conflict"
  | "invalid"
  | "busy"
  | "unavailable"
  | "timeout"
  | "incomplete"
  | "network"
  | "server"

export type ErrorDescription = {
  kind: ErrorKind
  title: string
  detail: string
}

function stringList(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string")
    : []
}

/** A 422's `detail`: where and what, never the submitted value (the backend drops it). */
export function validationDetail(body: Record<string, unknown>): string {
  const detail = Array.isArray(body.detail) ? body.detail : []
  const lines = detail.flatMap((item: unknown) => {
    if (!item || typeof item !== "object") return []
    const { loc, msg } = item as { loc?: unknown; msg?: unknown }
    const where = Array.isArray(loc)
      ? loc.filter((part) => part !== "body").join(".")
      : ""
    return typeof msg === "string" ? [where ? `${where}: ${msg}` : msg] : []
  })
  return lines.join(" · ")
}

/** What to tell the operator about a refused request. Pure: status, code and body in. */
export function describeApiError(error: ApiError): ErrorDescription {
  const { status, code, body } = error
  const make = (
    kind: ErrorKind,
    title: string,
    detail: string
  ): ErrorDescription => ({ kind, title, detail })
  switch (code) {
    case NETWORK_ERROR_CODE:
      return make(
        "network",
        "서버에 연결할 수 없습니다",
        "관리 앱 프로세스와 앞단 프록시 경로를 확인하세요."
      )
    case "unauthenticated":
      return make(
        "unauthenticated",
        "로그인이 필요합니다",
        "세션이 없거나 만료되었습니다."
      )
    case "invalid_credentials":
      return make(
        "invalid_credentials",
        "로그인 실패",
        "운영자 이름 또는 비밀번호가 틀렸습니다."
      )
    case "locked":
      return make(
        "locked",
        "로그인이 잠겼습니다",
        "이 이름으로 실패가 많아 잠시 잠겼습니다. 기다리는 동안에도 bearer /admin/* 로 업무를 계속할 수 있습니다."
      )
    case "csrf_token_invalid":
      return make(
        "csrf",
        "보안 토큰이 맞지 않아 요청이 거부되었습니다",
        "다른 탭에서 다시 로그인했을 수 있습니다. 세션을 다시 읽어 토큰을 갱신했으니 같은 작업을 다시 시도하세요."
      )
    case "busy":
      return make(
        "busy",
        "비밀번호 처리가 몰려 있습니다",
        "잠시 후 다시 시도하세요. 아무것도 바뀌지 않았습니다."
      )
    case "redis_unavailable":
      return make(
        "unavailable",
        "Redis 에 연결할 수 없습니다",
        "확인된 Redis master 가 없습니다. 잠시 후 다시 시도하세요."
      )
    case "audit_database_unavailable":
      return make(
        "unavailable",
        "감사 DB 를 읽을 수 없습니다",
        "연결 실패, 관리 앱 DB role 의 읽기 권한 없음, 테이블 없음 등으로 PostgreSQL lag_audit 을 읽지 못했습니다. 관리 앱 로그에서 원인을 확인하세요."
      )
    case "audit_reads_busy":
      return make(
        "busy",
        "그래프 조회가 몰려 있습니다",
        "감사 DB 에 동시에 실행 중인 그래프 조회가 많습니다. 잠시 후 다시 조회하세요. 표 조회는 이 제한을 받지 않습니다."
      )
    case "audit_query_timeout":
      return make(
        "timeout",
        "조회가 제한 시간 안에 끝나지 않았습니다",
        "PostgreSQL 이 이 기간을 다 읽기 전에 조회를 취소했습니다. 기간을 줄여 다시 조회하세요."
      )
    case "key_not_found":
      return make(
        "not_found",
        "키를 찾을 수 없습니다",
        "목록을 새로고침하세요."
      )
    case "account_not_found":
      return make(
        "not_found",
        "계정을 찾을 수 없습니다",
        "목록을 새로고침하세요."
      )
    case "active_secret_exists":
      return make(
        "conflict",
        "같은 범위에 활성 키가 이미 있습니다",
        "owner·team·project 가 같은 활성 키는 하나뿐입니다. 기존 키를 재발급하거나 폐기하세요."
      )
    case "revoked_key":
    case "expired_key":
    case "superseded_key":
      return make(
        "conflict",
        "활성 키만 재발급할 수 있습니다",
        `이 키의 상태는 ${code.replace(/_key$/, "")} 입니다. 목록을 새로고침하세요.`
      )
    case "account_exists":
      return make(
        "conflict",
        "같은 이름의 계정이 이미 있습니다",
        "다른 사용자명을 고르세요."
      )
    case "json_required":
      return make(
        "invalid",
        "지원하지 않는 요청 형식 (415)",
        `로그인은 ${JSON_MEDIA_TYPE} 로 보내야 합니다. UI 버그이니 보고하세요.`
      )
    case "host_not_allowed":
      return make(
        "invalid",
        "이 주소로는 관리 앱에 닿을 수 없습니다",
        "nginx 가 Host 를 관리 앱의 루프백 주소로 바꿔 전달해야 합니다."
      )
    case "period_needs_utc_offset":
    case "period_empty":
      return make(
        "invalid",
        "기간이 올바르지 않습니다",
        "시작이 끝보다 앞서야 합니다."
      )
    case "offboard_incomplete": {
      const revoked = stringList(body.revoked_kids)
      const remaining = stringList(body.remaining_kids)
      const next =
        body.account_deleted === true
          ? "계정은 삭제됐습니다. 남은 키는 직접 폐기하세요."
          : "계정은 남아 있습니다. 오프보딩을 다시 시도하세요."
      return make(
        "incomplete",
        "오프보딩이 끝나지 않았습니다",
        `폐기됨: ${revoked.join(", ") || "없음"} · 남음: ${remaining.join(", ") || "없음"} · ${next}`
      )
    }
  }
  if (status === 422 || status === 400) {
    return make(
      "invalid",
      "입력이 거부되었습니다",
      validationDetail(body) || code
    )
  }
  if (status === 503)
    return make("unavailable", "일시적으로 사용할 수 없습니다", code)
  return make("server", `서버 오류 (${status})`, "서버 로그를 확인하세요.")
}

// --- requests -------------------------------------------------------------------------

/** The fetch options for one request. Every non-GET carries the CSRF token. */
export function buildRequestInit(
  method: Method,
  options: { body?: unknown; csrf: string | null }
): RequestInit {
  const headers: Record<string, string> = { accept: JSON_MEDIA_TYPE }
  if (method !== "GET" && options.csrf !== null) {
    headers[CSRF_HEADER_NAME] = options.csrf
  }
  const init: RequestInit = {
    method,
    headers,
    credentials: "same-origin",
    cache: "no-store",
  }
  if (options.body !== undefined) {
    headers["content-type"] = JSON_MEDIA_TYPE
    init.body = JSON.stringify(options.body)
  }
  return init
}

export type KeyFilters = {
  owner: string
  team: string
  status: KeyStatus | ""
}

export const EMPTY_KEY_FILTERS: KeyFilters = { owner: "", team: "", status: "" }

export function keyListParams(filters: KeyFilters): URLSearchParams {
  const params = new URLSearchParams()
  for (const name of ["owner", "team", "status"] as const) {
    const value = filters[name].trim()
    if (value) params.set(name, value)
  }
  return params
}

export type IssueKeyInput = {
  owner: string
  team: string
  project: string
  label: string
  // Empty means the backend's default lifetime.
  ttlDays: string
}

/** The issue body: optional fields that are blank are left out, not sent empty. */
export function issueKeyBody(input: IssueKeyInput): Record<string, unknown> {
  const body: Record<string, unknown> = {
    owner: input.owner.trim(),
    team: input.team.trim(),
  }
  if (input.project.trim()) body.project = input.project.trim()
  if (input.label.trim()) body.label = input.label.trim()
  const ttlDays = parseTtlDays(input.ttlDays)
  if (ttlDays !== null) body.ttl_days = ttlDays
  return body
}

/** A whole number of days, or null when the field is blank. */
export function parseTtlDays(text: string): number | null {
  const trimmed = text.trim()
  if (trimmed === "") return null
  if (!/^\d+$/.test(trimmed))
    throw new RangeError("ttl_days 는 일 단위 정수여야 합니다")
  return Number(trimmed)
}

// `<input type="datetime-local">` values: local wall-clock time, no offset.
export type Period = { since: string; until: string }

/** A datetime-local value as an instant with an explicit offset — the backend refuses a
 * time without one. */
export function localInputToIso(value: string): string {
  const instant = new Date(value)
  if (value.trim() === "" || Number.isNaN(instant.getTime())) {
    throw new RangeError("기간의 시작과 끝을 모두 입력하세요")
  }
  return instant.toISOString()
}

/** The period every audit and usage query is bounded by. Both ends are required. */
export function periodParams(period: Period): URLSearchParams {
  return new URLSearchParams({
    since: localInputToIso(period.since),
    until: localInputToIso(period.until),
  })
}

export type AuditFilters = {
  event_kind: string
  action: string
  kid: string
  owner: string
  team: string
  actor_kind: string
  actor_id: string
}

export const EMPTY_AUDIT_FILTERS: AuditFilters = {
  event_kind: "",
  action: "",
  kid: "",
  owner: "",
  team: "",
  actor_kind: "",
  actor_id: "",
}

function setFilters(params: URLSearchParams, filters: AuditFilters) {
  for (const [name, raw] of Object.entries(filters)) {
    const value = raw.trim()
    if (value) params.set(name, value)
  }
}

/** What an audit search is about: its period and its filters, never its page. */
export function auditFilterParams(
  period: Period,
  filters: AuditFilters
): URLSearchParams {
  const params = periodParams(period)
  setFilters(params, filters)
  return params
}

export function auditSearchParams(
  period: Period,
  filters: AuditFilters,
  page: { limit: number; cursor: string | null }
): URLSearchParams {
  const params = auditFilterParams(period, filters)
  params.set("limit", String(page.limit))
  if (page.cursor !== null) params.set("cursor", page.cursor)
  return params
}

export function usageSummaryParams(
  period: Period,
  by: SummaryBy
): URLSearchParams {
  const params = periodParams(period)
  params.set("by", by)
  return params
}

/** The CSV of an audit search: every row of its period and filters, from the parameters the
 * search itself sends. */
export function auditExportUrl(period: Period, filters: AuditFilters): string {
  return `${AUDIT_EXPORT_PATH}?${auditFilterParams(period, filters)}`
}

/** The CSV of a usage summary: every row of its period and grouping, past the summary's cap. */
export function usageSummaryExportUrl(period: Period, by: SummaryBy): string {
  return `${USAGE_SUMMARY_EXPORT_PATH}?${usageSummaryParams(period, by)}`
}

/** A chart read: the period, the bucket and the zone the buckets are aligned in. */
export function bucketParams(
  period: Period,
  bucket: UsageBucket | HistogramBucket,
  timeZone: string
): URLSearchParams {
  const params = periodParams(period)
  params.set("bucket", bucket)
  params.set("tz", timeZone)
  return params
}

/** The histogram of a search: exactly the search's filters, never its page. */
export function auditHistogramParams(
  period: Period,
  filters: AuditFilters,
  bucket: HistogramBucket,
  timeZone: string
): URLSearchParams {
  const params = bucketParams(period, bucket, timeZone)
  setFilters(params, filters)
  return params
}

function segment(value: string): string {
  return encodeURIComponent(value)
}

export type ApiHooks = {
  csrf: () => string | null
  // A request came back 401 unauthenticated: the session is gone.
  onUnauthenticated: () => void
  // A state change came back 403 csrf_token_invalid: re-read the session for a fresh token.
  onCsrfRejected: () => Promise<void>
}

async function errorFromResponse(response: Response): Promise<ApiError> {
  let code = `http_${response.status}`
  let body: Record<string, unknown> = {}
  const text = await response.text()
  try {
    const parsed: unknown = JSON.parse(text)
    if (parsed && typeof parsed === "object") {
      body = parsed as Record<string, unknown>
      if (typeof body.error === "string") code = body.error
    }
  } catch (parseError) {
    // Not JSON (a proxy page, an empty body): the status alone describes it.
    if (!(parseError instanceof SyntaxError)) throw parseError
  }
  return new ApiError(response.status, code, body)
}

export class ApiClient {
  private readonly hooks: ApiHooks

  constructor(hooks: ApiHooks) {
    this.hooks = hooks
  }

  private async send<T>(
    method: Method,
    url: string,
    body?: unknown
  ): Promise<T> {
    let response: Response
    try {
      response = await fetch(
        url,
        buildRequestInit(method, { body, csrf: this.hooks.csrf() })
      )
    } catch (networkError) {
      if (!(networkError instanceof TypeError)) throw networkError
      throw new ApiError(0, NETWORK_ERROR_CODE)
    }
    if (!response.ok) {
      const error = await errorFromResponse(response)
      if (error.code === "unauthenticated") this.hooks.onUnauthenticated()
      if (error.code === "csrf_token_invalid") await this.hooks.onCsrfRejected()
      throw error
    }
    if (response.status === 204) return undefined as T
    return (await response.json()) as T
  }

  // --- auth ---

  signIn(username: string, password: string): Promise<Session> {
    return this.send("POST", LOGIN_PATH, { username, password })
  }

  readSession(): Promise<Session> {
    return this.send("GET", SESSION_PATH)
  }

  signOut(): Promise<void> {
    return this.send("POST", LOGOUT_PATH)
  }

  // --- keys ---

  keys(filters: KeyFilters): Promise<KeyList> {
    const query = keyListParams(filters).toString()
    return this.send("GET", query ? `${KEYS_PATH}?${query}` : KEYS_PATH)
  }

  issueKey(input: IssueKeyInput): Promise<IssuedKey> {
    return this.send("POST", KEYS_PATH, issueKeyBody(input))
  }

  /** `ttlDays` null gives the new key the lifetime the old one was issued with. */
  reissueKey(kid: string, ttlDays: number | null): Promise<IssuedKey> {
    return this.send(
      "POST",
      `${KEYS_PATH}/${segment(kid)}/reissue`,
      ttlDays === null ? undefined : { ttl_days: ttlDays }
    )
  }

  revokeKey(kid: string): Promise<Key> {
    return this.send("POST", `${KEYS_PATH}/${segment(kid)}/revoke`)
  }

  // --- console accounts ---

  accounts(): Promise<AccountList> {
    return this.send("GET", ACCOUNTS_PATH)
  }

  createAccount(username: string, team: string): Promise<AccountWithPassword> {
    return this.send("POST", ACCOUNTS_PATH, {
      username: username.trim(),
      team: team.trim(),
    })
  }

  resetPassword(username: string): Promise<AccountWithPassword> {
    return this.send("POST", `${ACCOUNTS_PATH}/${segment(username)}/reset`)
  }

  deleteAccount(username: string): Promise<void> {
    return this.send("DELETE", `${ACCOUNTS_PATH}/${segment(username)}`)
  }

  offboard(username: string): Promise<OffboardResult> {
    return this.send("POST", `${ACCOUNTS_PATH}/${segment(username)}/offboard`)
  }

  // --- audit and usage (PostgreSQL) ---

  audit(
    period: Period,
    filters: AuditFilters,
    page: { limit: number; cursor: string | null }
  ): Promise<AuditPage> {
    return this.send(
      "GET",
      `${AUDIT_PATH}?${auditSearchParams(period, filters, page)}`
    )
  }

  usageSummary(period: Period, by: SummaryBy): Promise<UsageSummary> {
    return this.send(
      "GET",
      `${USAGE_SUMMARY_PATH}?${usageSummaryParams(period, by)}`
    )
  }

  usageTimeseries(
    period: Period,
    bucket: UsageBucket,
    timeZone: string
  ): Promise<UsageTimeseries> {
    return this.send(
      "GET",
      `${USAGE_TIMESERIES_PATH}?${bucketParams(period, bucket, timeZone)}`
    )
  }

  /** The leading `top` kids' series over the period, and one for every other kid. */
  usageKeySeries(
    period: Period,
    bucket: UsageBucket,
    timeZone: string,
    top: number
  ): Promise<UsageKeySeries> {
    const params = bucketParams(period, bucket, timeZone)
    params.set("group_by", "kid")
    params.set("top", String(top))
    return this.send("GET", `${USAGE_TIMESERIES_PATH}?${params}`)
  }

  auditHistogram(
    period: Period,
    filters: AuditFilters,
    bucket: HistogramBucket,
    timeZone: string
  ): Promise<AuditHistogram> {
    return this.send(
      "GET",
      `${AUDIT_HISTOGRAM_PATH}?${auditHistogramParams(period, filters, bucket, timeZone)}`
    )
  }
}
