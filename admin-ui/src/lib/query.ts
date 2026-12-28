import { QueryClient, queryOptions } from "@tanstack/react-query"

import type { ApiClient, AuditFilters, KeyFilters, Period } from "@/lib/api"
import type { HistogramBucket, SummaryBy, UsageBucket } from "@/lib/api-types"

// A screen reads when it is opened and when the operator presses a refresh button or runs
// a search — nothing re-reads on its own. Raw keys and temporary passwords never pass
// through this cache: they come from plain calls in the dialogs that show them.
export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        refetchOnWindowFocus: false,
        refetchOnReconnect: false,
        refetchInterval: false,
        retry: false,
      },
    },
  })
}

export const queryKeys = {
  keys: ["keys"] as const,
  keyList: (filters: KeyFilters) => ["keys", filters] as const,
  accounts: ["accounts"] as const,
  models: ["models"] as const,
  audit: (period: Period, filters: AuditFilters) =>
    ["audit", period, filters] as const,
  // One page of a key's events for its drawer — not the audit screen's paged search, whose
  // cache entries hold pages. `keyHistories` is every such entry, for an invalidation.
  keyHistories: ["key-history"] as const,
  keyHistory: (kid: string, period: Period) =>
    ["key-history", kid, period] as const,
  usage: (period: Period, by: SummaryBy) => ["usage", period, by] as const,
  usageLatency: (period: Period) => ["usage-latency", period] as const,
  usageTimeseries: (period: Period, bucket: UsageBucket, timeZone: string) =>
    ["usage-timeseries", period, bucket, timeZone] as const,
  usageKeySeries: (
    period: Period,
    bucket: UsageBucket,
    timeZone: string,
    top: number
  ) => ["usage-key-series", period, bucket, timeZone, top] as const,
  auditHistogram: (
    period: Period,
    filters: AuditFilters,
    bucket: HistogramBucket,
    timeZone: string
  ) => ["audit-histogram", period, filters, bucket, timeZone] as const,
}

// The two lists the sidebar counts and the screens show: one definition each, so both read
// the same cache entry and send one request between them.
export function keyListQuery(api: ApiClient, filters: KeyFilters) {
  return queryOptions({
    queryKey: queryKeys.keyList(filters),
    queryFn: () => api.keys(filters),
  })
}

export function accountsQuery(api: ApiClient) {
  return queryOptions({
    queryKey: queryKeys.accounts,
    queryFn: () => api.accounts(),
  })
}
