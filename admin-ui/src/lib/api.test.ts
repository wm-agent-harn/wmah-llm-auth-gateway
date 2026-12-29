import { describe, expect, it } from "vitest"

import {
  ApiError,
  auditExportUrl,
  auditSearchParams,
  buildRequestInit,
  describeApiError,
  EMPTY_AUDIT_FILTERS,
  issueKeyBody,
  keyListParams,
  localInputToIso,
  NETWORK_ERROR_CODE,
  parseTtlDays,
  periodParams,
  reissueKeyBody,
  validationDetail,
  usageSummaryExportUrl,
  type ErrorKind,
} from "@/lib/api"
import {
  AUDIT_EXPORT_PATH,
  CSRF_HEADER_NAME,
  JSON_MEDIA_TYPE,
  USAGE_SUMMARY_EXPORT_PATH,
} from "@/lib/constants"
import { formatTimestamp } from "@/lib/format"

describe("describeApiError", () => {
  // Every {status, error} pair the backend emits (src/llm_auth_gateway/admin_app/app.py).
  const emitted: [number, string, ErrorKind][] = [
    [400, "host_not_allowed", "invalid"],
    [400, "period_needs_utc_offset", "invalid"],
    [400, "period_empty", "invalid"],
    [400, "invalid_filter", "invalid"],
    [400, "invalid_cursor", "invalid"],
    [401, "unauthenticated", "unauthenticated"],
    [401, "invalid_credentials", "invalid_credentials"],
    [403, "csrf_token_invalid", "csrf"],
    [404, "key_not_found", "not_found"],
    [404, "account_not_found", "not_found"],
    [409, "active_secret_exists", "conflict"],
    [409, "revoked_key", "conflict"],
    [409, "expired_key", "conflict"],
    [409, "superseded_key", "conflict"],
    [409, "previous_key_still_valid", "conflict"],
    [409, "account_exists", "conflict"],
    [404, "model_not_found", "not_found"],
    [409, "model_exists", "conflict"],
    [409, "model_changed", "conflict"],
    [409, "price_already_applied", "conflict"],
    [409, "model_unreadable", "conflict"],
    [409, "model_table_not_empty", "conflict"],
    [422, "invalid_model", "invalid"],
    [415, "json_required", "invalid"],
    [422, "invalid_request", "invalid"],
    [429, "locked", "locked"],
    [500, "offboard_incomplete", "incomplete"],
    [503, "busy", "busy"],
    [503, "redis_unavailable", "unavailable"],
    [503, "audit_database_unavailable", "unavailable"],
    [503, "audit_reads_busy", "busy"],
    [504, "audit_query_timeout", "timeout"],
    [0, NETWORK_ERROR_CODE, "network"],
  ]

  it.each(emitted)("%i %s is described as %s", (status, code, kind) => {
    const description = describeApiError(new ApiError(status, code))
    expect(description.kind).toBe(kind)
    expect(description.title).not.toBe("")
  })

  it("names which keys an incomplete offboard revoked and which remain", () => {
    const description = describeApiError(
      new ApiError(500, "offboard_incomplete", {
        revoked_kids: ["k1"],
        remaining_kids: ["k2", "k3"],
        account_deleted: true,
      })
    )
    expect(description.detail).toContain("폐기됨: k1")
    expect(description.detail).toContain("남음: k2, k3")
    expect(description.detail).toContain("계정은 삭제됐습니다")
  })

  it("says to retry when an incomplete offboard left the account in place", () => {
    const description = describeApiError(
      new ApiError(500, "offboard_incomplete", {
        revoked_kids: [],
        remaining_kids: ["k2"],
        account_deleted: false,
      })
    )
    expect(description.detail).toContain("다시 시도")
  })

  it("a scope that has a working key: reissue or revoke that one, and not while a replaced key is kept", () => {
    expect(
      describeApiError(new ApiError(409, "active_secret_exists")).detail
    ).toBe(
      "그 키를 재발급하거나 폐기하세요. 교체 유예 중이면 재발급할 수 없습니다."
    )
  })

  it("a reissue refused while the replaced key still works names that key, its time and both ways on", () => {
    const until = "2026-12-04T09:05:00+00:00"
    const description = describeApiError(
      new ApiError(409, "previous_key_still_valid", {
        kid: "k-old",
        grace_until: until,
      })
    )
    expect(description.title).toBe("교체 유예 중에는 재발급할 수 없습니다")
    expect(description.detail).toBe(
      `기존 키 k-old가 ${formatTimestamp(until)}까지 동작합니다. ` +
        "서비스가 아직 기존 키를 쓰면 새 키를 폐기하고 새로 발급하세요(기간과 라벨은 다시 입력). " +
        "기존 키를 폐기하면 재발급할 수 있지만, 그 키를 쓰는 서비스는 바로 끊깁니다."
    )
  })

  it("an unusable audit database is not described as unreachable alone", () => {
    // The 503 also answers a database the app reaches but cannot use: its role may not read
    // lag_audit (42501), or the table is not there (42P01). The notice names all three.
    const description = describeApiError(
      new ApiError(503, "audit_database_unavailable")
    )
    expect(description.title).toBe("감사 DB 를 읽을 수 없습니다")
    expect(description.detail).toBe(
      "DB 연결, 읽기 권한, 테이블을 확인하세요. 원인은 관리 앱 로그에 있습니다."
    )
  })

  it("a read cancelled by the statement timeout says to shorten the period", () => {
    const description = describeApiError(
      new ApiError(504, "audit_query_timeout")
    )
    expect(description.title).toContain("시간이 초과")
    expect(description.detail).toContain("기간을 줄여")
    // Not the database-outage notice: the database answered.
    expect(description.title).not.toBe(
      describeApiError(new ApiError(503, "audit_database_unavailable")).title
    )
  })

  it("a chart read refused past the concurrency cap says to retry shortly", () => {
    const description = describeApiError(new ApiError(503, "audit_reads_busy"))
    expect(description.title).toContain("그래프 조회")
    expect(description.detail).toContain("잠시 후 새로고침")
    // Not the password-hashing notice the other 503 busy gets.
    expect(description.title).not.toBe(
      describeApiError(new ApiError(503, "busy")).title
    )
  })

  it("an unknown 500 is a server error, not a guess", () => {
    expect(describeApiError(new ApiError(500, "http_500")).kind).toBe("server")
  })
})

describe("validationDetail", () => {
  it("lists where and what, without the body prefix", () => {
    expect(
      validationDetail({
        error: "invalid_request",
        detail: [
          {
            type: "string_pattern_mismatch",
            loc: ["body", "username"],
            msg: "bad",
          },
          { type: "missing", loc: ["query", "since"], msg: "Field required" },
        ],
      })
    ).toBe("username: bad · query.since: Field required")
  })

  it("is empty when there is no detail list", () => {
    expect(validationDetail({ error: "invalid_request" })).toBe("")
  })
})

describe("buildRequestInit", () => {
  it("a GET carries no CSRF token and no body", () => {
    const init = buildRequestInit("GET", { csrf: "token" })
    expect(init.headers).toEqual({ accept: JSON_MEDIA_TYPE })
    expect(init.body).toBeUndefined()
    expect(init.cache).toBe("no-store")
    expect(init.credentials).toBe("same-origin")
  })

  it.each(["POST", "DELETE"] as const)(
    "a %s carries the CSRF token",
    (method) => {
      const init = buildRequestInit(method, { csrf: "token" })
      expect((init.headers as Record<string, string>)[CSRF_HEADER_NAME]).toBe(
        "token"
      )
    }
  )

  it("a body is JSON with its content type", () => {
    const init = buildRequestInit("POST", { csrf: "t", body: { a: 1 } })
    expect((init.headers as Record<string, string>)["content-type"]).toBe(
      JSON_MEDIA_TYPE
    )
    expect(init.body).toBe('{"a":1}')
  })
})

describe("a file's body", () => {
  it("is sent as the bytes it holds, not as JSON of them", () => {
    const body = new TextEncoder().encode('{"version": 1}').buffer
    const init = buildRequestInit("POST", { csrf: "t", body })
    expect(init.body).toBe(body)
    expect(init.headers).toMatchObject({ "content-type": JSON_MEDIA_TYPE })
  })
})

describe("issueKeyBody", () => {
  it("leaves blank optional fields out instead of sending them empty", () => {
    expect(
      issueKeyBody({
        owner: " a ",
        team: "t",
        project: " ",
        label: "",
        ttlDays: "",
      })
    ).toEqual({ owner: "a", team: "t" })
  })

  it("sends ttl_days as a number", () => {
    expect(
      issueKeyBody({
        owner: "a",
        team: "t",
        project: "p",
        label: "l",
        ttlDays: "90",
      })
    ).toEqual({ owner: "a", team: "t", project: "p", label: "l", ttl_days: 90 })
  })
})

describe("reissueKeyBody", () => {
  it("nothing chosen sends no body, so the old key is blocked at once", () => {
    expect(reissueKeyBody(null, false)).toBeUndefined()
  })

  it("sends only what was chosen", () => {
    expect(reissueKeyBody(90, false)).toEqual({ ttl_days: 90 })
    expect(reissueKeyBody(null, true)).toEqual({ keep_old_key: true })
    expect(reissueKeyBody(90, true)).toEqual({
      ttl_days: 90,
      keep_old_key: true,
    })
  })
})

describe("parseTtlDays", () => {
  it("blank is null — the backend's default, or the replaced key's lifetime", () => {
    expect(parseTtlDays("  ")).toBeNull()
  })

  it.each(["1.5", "-3", "abc", "1e2"])("refuses %s", (text) => {
    expect(() => parseTtlDays(text)).toThrow(RangeError)
  })
})

describe("keyListParams", () => {
  it("sends only the filters that are set", () => {
    expect(
      keyListParams({ owner: " o ", team: "", status: "active" }).toString()
    ).toBe("owner=o&status=active")
  })
})

describe("periods", () => {
  it("a datetime-local value becomes an instant with an offset", () => {
    expect(localInputToIso("2026-10-10T09:30")).toMatch(
      /^2026-10-1\dT\d\d:30:00\.000Z$/
    )
  })

  it.each([
    { since: "", until: "2026-10-10T09:30" },
    { since: "2026-10-10T09:30", until: "" },
  ])("a period with an end missing is refused before any request", (period) => {
    expect(() => periodParams(period)).toThrow(RangeError)
  })

  it("the audit search carries the period, the set filters, the limit and the cursor", () => {
    const params = auditSearchParams(
      { since: "2026-10-10T00:00", until: "2026-10-11T00:00" },
      { ...EMPTY_AUDIT_FILTERS, actor_kind: "admin_ui", kid: " " },
      { limit: 50, cursor: "abc" }
    )
    expect([...params.keys()]).toEqual([
      "since",
      "until",
      "actor_kind",
      "limit",
      "cursor",
    ])
    expect(params.get("actor_kind")).toBe("admin_ui")
  })
})

describe("CSV export links", () => {
  const period = { since: "2026-10-10T00:00", until: "2026-10-11T00:00" }
  const base = "https://admin.example"

  it("an audit export asks for exactly what the search asks for, its page aside", () => {
    const filters = {
      ...EMPTY_AUDIT_FILTERS,
      event_kind: "proxy_usage",
      owner: " 김민지 ",
      kid: " ",
      correlation_id: " r-1 ",
    }
    const url = new URL(auditExportUrl(period, filters), base)
    const search = auditSearchParams(period, filters, {
      limit: 50,
      cursor: "abc",
    })
    search.delete("limit")
    search.delete("cursor")

    expect(url.pathname).toBe(AUDIT_EXPORT_PATH)
    expect([...url.searchParams]).toEqual([...search])
    expect(url.searchParams.get("owner")).toBe("김민지")
    expect(url.searchParams.get("correlation_id")).toBe("r-1")
    expect(url.searchParams.has("kid")).toBe(false)
  })

  it.each(["kid", "owner", "team", "project", "model"] as const)(
    "a usage export asks for the summary's period and grouping: %s",
    (by) => {
      const url = new URL(usageSummaryExportUrl(period, by), base)

      expect(url.pathname).toBe(USAGE_SUMMARY_EXPORT_PATH)
      expect([...url.searchParams.keys()]).toEqual(["since", "until", "by"])
      expect(url.searchParams.get("since")).toBe(localInputToIso(period.since))
      expect(url.searchParams.get("until")).toBe(localInputToIso(period.until))
      expect(url.searchParams.get("by")).toBe(by)
    }
  )

  it("a period with an end missing makes no link at all", () => {
    expect(() =>
      auditExportUrl({ ...period, until: "" }, EMPTY_AUDIT_FILTERS)
    ).toThrow(RangeError)
  })
})
