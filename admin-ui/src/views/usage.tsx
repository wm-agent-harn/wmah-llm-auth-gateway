import * as React from "react"
import { keepPreviousData, useQuery } from "@tanstack/react-query"
import { SearchIcon, TriangleAlertIcon } from "lucide-react"

import { ErrorAlert } from "@/components/error-alert"
import { NoChartNotice } from "@/components/no-chart-notice"
import { ExportLink, PageHeader, RefreshButton } from "@/components/page-header"
import {
  isPeriodComplete,
  PeriodPicker,
  SEGMENT,
  SEGMENT_TRACK,
  SegmentThumb,
  type PeriodChoice,
} from "@/components/period-fields"
import { KeyTrends } from "@/components/key-trends"
import { UsageTrends } from "@/components/usage-trends"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import {
  Table,
  TableBody,
  TableCell,
  TableFooter,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import {
  EMPTY_KEY_FILTERS,
  usageSummaryExportUrl,
  type Period,
} from "@/lib/api"
import type { SummaryBy, UsageCounts, UsageLatency } from "@/lib/api-types"
import { successRatePercent, usageBucket } from "@/lib/charts"
import {
  KEY_TREND_TOP,
  LOW_SUCCESS_RATE_PERCENT,
  USAGE_OPENING_PERIOD_HOURS,
} from "@/lib/constants"
import { formatCount, formatSeconds } from "@/lib/format"
import { presetChoice } from "@/lib/period"
import { keyListQuery, queryKeys } from "@/lib/query"
import { barPercent, costText } from "@/lib/usage"
import { cn } from "@/lib/utils"
import { browserTimeZone } from "@/lib/time-zone"
import { useApi } from "@/session"

const BY_CHOICES: { value: SummaryBy; label: string; column: string }[] = [
  { value: "kid", label: "키별", column: "키" },
  { value: "owner", label: "소유자별", column: "소유자" },
  { value: "team", label: "팀별", column: "팀" },
  { value: "project", label: "프로젝트별", column: "프로젝트" },
  { value: "model", label: "모델별", column: "모델" },
]

type Search = { period: Period; by: SummaryBy }

/**
 * A count with a bar before it: the share of the column's largest value, in a track as long
 * as that value. The bar repeats the number, so it is hidden from screen readers. A row that
 * adds others up has no `max`: no bar, only its room, so its number stays in line.
 */
function BarCell({
  value,
  max,
  column,
}: {
  value: number
  max?: number
  column: string
}) {
  return (
    <TableCell>
      <div className="flex items-center gap-2.5">
        <div
          aria-hidden="true"
          className={cn(
            "h-2 w-20 shrink-0 overflow-hidden rounded-full",
            max !== undefined && "bg-secondary"
          )}
        >
          {max !== undefined && (
            <div
              className="h-full rounded-full bg-chart-series transition-[width] duration-(--motion-moderate) ease-(--motion-ease-standard) motion-reduce:transition-none"
              style={{
                width: `${barPercent(value, max)}%`,
                minWidth: value > 0 ? 2 : 0,
              }}
            />
          )}
        </div>
        <span data-column={column} className="tabular-nums">
          {formatCount(value)}
        </span>
      </div>
    </TableCell>
  )
}

/** Successes over requests; below LOW_SUCCESS_RATE_PERCENT it says so in words and an icon as
 * well as colour. */
function SuccessCell({ row }: { row: UsageCounts }) {
  const rate = successRatePercent(row)
  const low = rate !== null && rate < LOW_SUCCESS_RATE_PERCENT
  return (
    <TableCell>
      <div
        data-low-success={low || undefined}
        className={cn("flex flex-col", low && "text-status-warn")}
      >
        <span
          className={cn(
            "flex items-center gap-1.5 tabular-nums",
            low && "font-medium"
          )}
        >
          {low && <TriangleAlertIcon aria-hidden="true" className="size-4" />}
          {rate === null ? "—" : `${rate.toFixed(1)}%`}
          {low && <span>낮음</span>}
        </span>
        <span className="text-xs text-muted-foreground tabular-nums">
          성공 <span data-column="successes">{formatCount(row.successes)}</span>
          건
        </span>
      </div>
    </TableCell>
  )
}

/** What the requests cost, by the prices of the models screen. Plain text whatever is left out:
 * that is common, and only the total says why. */
function CostCell({ row, reasons }: { row: UsageCounts; reasons?: boolean }) {
  const { lines, note } = costText(row, { reasons })
  return (
    <TableCell data-column="cost" className="tabular-nums">
      {lines.map((line) => (
        <span key={line} className="block">
          {line}
        </span>
      ))}
      {note !== null && (
        <span className="block text-xs whitespace-normal text-muted-foreground">
          {note}
        </span>
      )}
    </TableCell>
  )
}

/** How long a model took: the median, and the time 95% of its requests came within. */
function LatencyCell({
  row,
  pending,
}: {
  row: UsageLatency["rows"][number] | undefined
  pending: boolean
}) {
  return (
    <TableCell data-column="latency" className="tabular-nums">
      {pending ? (
        <>
          <Skeleton className="h-4 w-14" />
          <span className="sr-only">불러오는 중</span>
        </>
      ) : row === undefined ? (
        "—"
      ) : (
        <>
          {formatSeconds(row.p50_ms)}
          <span className="block text-xs text-muted-foreground">
            95%는 {formatSeconds(row.p95_ms)} 이내
          </span>
        </>
      )}
    </TableCell>
  )
}

/** A row that adds others up. The times of different models do not add up. */
function SumRow({
  name,
  label,
  row,
  showLatency,
}: {
  name: "other" | "total"
  label: string
  row: UsageCounts
  showLatency: boolean
}) {
  return (
    <TableRow data-usage-row={name}>
      <TableCell>{label}</TableCell>
      <BarCell value={row.requests} column="requests" />
      <BarCell value={row.total_tokens} column="total_tokens" />
      <CostCell row={row} reasons={name === "total"} />
      <SuccessCell row={row} />
      {showLatency && <TableCell>—</TableCell>}
    </TableRow>
  )
}

export function UsageView() {
  const api = useApi()
  const [choice, setChoice] = React.useState<PeriodChoice>(() =>
    presetChoice(USAGE_OPENING_PERIOD_HOURS, new Date())
  )
  // The screen opens on the last week, already read (#94): the reads start out applied, so
  // each goes out once, with the first render, and no effect sends it again. A preset or a
  // grouping is read as soon as it is picked; a period typed by hand needs 집계.
  const [applied, setApplied] = React.useState<Search>(() => ({
    period: choice.period,
    by: "kid",
  }))
  // The zone the trend's buckets are aligned in: the browser's own, as the period is.
  const [timeZone] = React.useState(browserTimeZone)
  const summary = useQuery({
    queryKey: queryKeys.usage(applied.period, applied.by),
    queryFn: async () => ({
      ...(await api.usageSummary(applied.period, applied.by)),
      period: applied.period,
    }),
    // A new period or grouping redraws over the last one, dimmed, instead of flashing a
    // skeleton; the charts below do the same.
    placeholderData: keepPreviousData,
  })
  // Null when the period is too long for any bucket, or the browser's zone has no IANA
  // name: then there is no trend to ask for.
  const bucket = timeZone === null ? null : usageBucket(applied.period)
  const trend = useQuery({
    queryKey: queryKeys.usageTimeseries(
      applied.period,
      bucket ?? "day",
      timeZone ?? ""
    ),
    queryFn: async () => ({
      ...(await api.usageTimeseries(applied.period, bucket!, timeZone!)),
      period: applied.period,
    }),
    enabled: bucket !== null,
    placeholderData: keepPreviousData,
  })
  const keyTrend = useQuery({
    queryKey: queryKeys.usageKeySeries(
      applied.period,
      bucket ?? "day",
      timeZone ?? "",
      KEY_TREND_TOP
    ),
    queryFn: () =>
      api.usageKeySeries(applied.period, bucket!, timeZone!, KEY_TREND_TOP),
    enabled: bucket !== null,
    placeholderData: keepPreviousData,
  })

  // A read of its own, so the rows do not wait for it, or go with it when it fails.
  const latency = useQuery({
    queryKey: queryKeys.usageLatency(applied.period),
    queryFn: () => api.usageLatency(applied.period),
    enabled: applied.by === "model",
  })

  // Whose key a kid is, from the list the sidebar already reads for its count: this only looks
  // at that cache entry and never sends the read itself.
  const keyList = useQuery({
    ...keyListQuery(api, EMPTY_KEY_FILTERS),
    enabled: false,
  })

  function pickPeriod(next: PeriodChoice) {
    setChoice(next)
    if (next.preset !== null) setApplied({ ...applied, period: next.period })
  }

  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (isPeriodComplete(choice.period))
      setApplied({ ...applied, period: choice.period })
  }

  function refresh() {
    // A preset runs up to now, not up to when it was picked: a new period is a new read.
    if (choice.preset !== null) {
      const now = presetChoice(choice.preset, new Date())
      if (now.period.until !== applied.period.until) {
        pickPeriod(now)
        return
      }
    }
    void summary.refetch()
    if (applied.by === "model") void latency.refetch()
    if (bucket === null) return
    void trend.refetch()
    void keyTrend.refetch()
  }

  const rows = summary.data?.rows ?? []
  const maxRequests = Math.max(0, ...rows.map((row) => row.requests))
  const maxTokens = Math.max(0, ...rows.map((row) => row.total_tokens))
  const byKid = summary.data?.by === "kid"
  const byModel = summary.data?.by === "model"
  const showLatency = byModel && !latency.isError
  // Not beside another period's rows, still on screen while this one's are read.
  const latencyPending =
    !latency.isSuccess ||
    summary.data?.period.since !== applied.period.since ||
    summary.data.period.until !== applied.period.until
  const latencies = new Map(
    latency.data?.rows.map((row) => [row.model, row]) ?? []
  )
  const holders = new Map(
    byKid
      ? keyList.data?.keys.map((key) => [key.kid, `${key.owner} · ${key.team}`])
      : []
  )
  const shownBy = BY_CHOICES.find((item) => item.value === summary.data?.by)
  return (
    <div className="flex flex-col gap-5">
      <PageHeader title="사용량">
        <RefreshButton
          onRefresh={refresh}
          fetching={
            summary.isFetching ||
            trend.isFetching ||
            keyTrend.isFetching ||
            latency.isFetching
          }
        />
        {/* The summary on screen, every row of it, not the fields being edited. */}
        <ExportLink
          href={usageSummaryExportUrl(applied.period, applied.by)}
          label="CSV 내보내기"
        />
      </PageHeader>
      <form
        onSubmit={submit}
        aria-label="사용량 집계"
        className="flex flex-wrap items-center gap-3"
      >
        <PeriodPicker idPrefix="usage" value={choice} onChange={pickPeriod}>
          {/* How the rows are grouped, not which rows: a group of its own. */}
          <fieldset className={SEGMENT_TRACK}>
            <legend className="sr-only">집계 기준</legend>
            <SegmentThumb chosen={applied.by} />
            {BY_CHOICES.map((item) => (
              <label
                key={item.value}
                data-chosen={applied.by === item.value || undefined}
                className={cn(
                  SEGMENT,
                  "inline-flex items-center has-checked:font-medium has-checked:text-accent-foreground has-focus-visible:ring-2 has-focus-visible:ring-ring"
                )}
              >
                <input
                  type="radio"
                  name="usage-by"
                  value={item.value}
                  checked={applied.by === item.value}
                  onChange={() => setApplied({ ...applied, by: item.value })}
                  className="absolute inset-0 cursor-pointer appearance-none rounded-sm opacity-0"
                />
                {item.label}
              </label>
            ))}
          </fieldset>
        </PeriodPicker>
        {choice.preset === null && (
          <Button
            type="submit"
            disabled={!isPeriodComplete(choice.period)}
            className="ml-auto self-end pointer-coarse:h-11"
          >
            <SearchIcon data-icon="inline-start" />
            집계
          </Button>
        )}
      </form>
      {bucket === null && <NoChartNotice timeZone={timeZone} />}
      {trend.isError && <ErrorAlert error={trend.error} />}
      {bucket !== null && trend.isPending && (
        <Skeleton className="h-64 w-full" />
      )}
      {trend.isSuccess && bucket !== null && (
        <UsageTrends
          data={trend.data}
          fetching={trend.isFetching || trend.isPlaceholderData}
        />
      )}
      {keyTrend.isError && <ErrorAlert error={keyTrend.error} />}
      {keyTrend.isSuccess && bucket !== null && (
        <KeyTrends
          data={keyTrend.data}
          fetching={keyTrend.isFetching || keyTrend.isPlaceholderData}
        />
      )}
      {summary.isPending && <Skeleton className="h-48 w-full" />}
      {summary.isError && <ErrorAlert error={summary.error} />}
      {summary.isSuccess && (
        <>
          <div className="flex flex-wrap justify-between gap-x-3 gap-y-1 text-sm text-muted-foreground">
            <p role="status">
              {shownBy?.label ?? summary.data.by}{" "}
              <span data-testid="usage-row-count">
                {formatCount(
                  rows.filter((row) => row.key !== null).length +
                    (summary.data.other?.folded ?? 0)
                )}
              </span>
              개 · 요청순
            </p>
            {rows.length > 0 && (
              <p>금액은 단가로 계산한 추정치 · 청구액과 다를 수 있음</p>
            )}
          </div>
          {byModel && latency.isError && (
            <ErrorAlert error={latency.error} about="응답 시간 · " />
          )}
          {rows.length > 0 && (
            <div
              className={cn(
                "card-surface transition-opacity duration-(--motion-fast) ease-(--motion-ease-standard) motion-reduce:transition-none",
                (summary.isFetching || summary.isPlaceholderData) &&
                  "opacity-50"
              )}
            >
              <Table scrollLabel="사용량 순위 표">
                <TableHeader>
                  <TableRow>
                    <TableHead>{shownBy?.column ?? summary.data.by}</TableHead>
                    <TableHead>요청</TableHead>
                    <TableHead>토큰</TableHead>
                    <TableHead>금액(추정)</TableHead>
                    <TableHead>
                      성공률{" "}
                      <span className="text-xs font-normal">
                        기준 {LOW_SUCCESS_RATE_PERCENT}%
                      </span>
                    </TableHead>
                    {showLatency && (
                      <TableHead>
                        응답 시간{" "}
                        <span className="text-xs font-normal">중앙값</span>
                      </TableHead>
                    )}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rows.map((row) => (
                    <TableRow
                      key={row.key === null ? "none" : `key ${row.key}`}
                      data-usage-key={row.key ?? undefined}
                      data-usage-row={row.key === null ? "none" : undefined}
                    >
                      <TableCell>
                        {row.key === null ? (
                          <span className="text-muted-foreground">(없음)</span>
                        ) : (
                          // A name may be long: a model's is whatever the caller sent.
                          <div
                            className={cn(
                              "w-max max-w-64 wrap-anywhere whitespace-normal",
                              (byKid || byModel) && "font-mono text-[0.8rem]"
                            )}
                          >
                            {row.key}
                          </div>
                        )}
                        {/* A kid the list does not hold is shown by itself. */}
                        {row.key !== null && holders.has(row.key) && (
                          <span
                            data-column="holder"
                            className="block text-xs text-muted-foreground"
                          >
                            {holders.get(row.key)}
                          </span>
                        )}
                      </TableCell>
                      <BarCell
                        value={row.requests}
                        max={maxRequests}
                        column="requests"
                      />
                      <BarCell
                        value={row.total_tokens}
                        max={maxTokens}
                        column="total_tokens"
                      />
                      <CostCell row={row} />
                      <SuccessCell row={row} />
                      {showLatency && (
                        <LatencyCell
                          row={latencies.get(row.key)}
                          pending={latencyPending}
                        />
                      )}
                    </TableRow>
                  ))}
                  {summary.data.other !== null && (
                    <SumRow
                      name="other"
                      label={`그 밖의 ${formatCount(summary.data.other.folded)}개`}
                      row={summary.data.other}
                      showLatency={showLatency}
                    />
                  )}
                </TableBody>
                <TableFooter>
                  <SumRow
                    name="total"
                    label="합계"
                    row={summary.data.total}
                    showLatency={showLatency}
                  />
                </TableFooter>
              </Table>
            </div>
          )}
        </>
      )}
    </div>
  )
}
