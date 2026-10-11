import { QueryClient } from "@tanstack/react-query"

import type { AuditFilters, KeyFilters, Period } from "@/lib/api"
import type { SummaryBy } from "@/lib/api-types"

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
  audit: (period: Period, filters: AuditFilters) =>
    ["audit", period, filters] as const,
  usage: (period: Period, by: SummaryBy) => ["usage", period, by] as const,
}
