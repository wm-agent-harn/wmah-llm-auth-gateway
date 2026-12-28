import type { UsageCounts } from "@/lib/api-types"
import { formatCount, formatMoney } from "@/lib/format"

/** A bar's length: `value` as a share of the column's largest value, in percent. */
export function barPercent(value: number, max: number): number {
  if (max <= 0 || value <= 0) return 0
  return Math.min(100, (value / max) * 100)
}

/** What an amount cell says: a line per currency, or why there is none, and under them how many
 * requests they leave out. With `reasons`, for the whole period, why each was left out too. */
export function costText(
  { cost, unpriced_requests, unmeasured_requests }: UsageCounts,
  { reasons = false } = {}
): { lines: string[]; note: string | null } {
  const missing = [
    { reason: "단가 없음", requests: unpriced_requests },
    { reason: "토큰 기록 없음", requests: unmeasured_requests },
  ].filter(({ requests }) => requests > 0)
  const lines =
    cost.length > 0 ? cost.map(formatMoney) : [missing[0]?.reason ?? "—"]
  if (missing.length === 0 || (cost.length === 0 && !reasons))
    return { lines, note: null }
  // A narrow cell wraps between the reasons, not inside one.
  const why = missing
    .map(({ reason, requests }) =>
      `${reason} ${formatCount(requests)}`.replaceAll(" ", "\u00a0")
    )
    .join(", ")
  const left = `${formatCount(unpriced_requests + unmeasured_requests)}건 제외`
  return { lines, note: reasons ? `${left}: ${why}` : left }
}
