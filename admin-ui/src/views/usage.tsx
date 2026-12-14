import * as React from "react"
import { keepPreviousData, useQuery } from "@tanstack/react-query"
import { SearchIcon, TriangleAlertIcon } from "lucide-react"

import { ErrorAlert } from "@/components/error-alert"
import { NoChartNotice } from "@/components/no-chart-notice"
import { ExportLink, PageHeader, RefreshButton } from "@/components/page-header"
import {
  isPeriodComplete,
  PeriodPicker,
  type PeriodChoice,
} from "@/components/period-fields"
import { KeyTrends } from "@/components/key-trends"
import { UsageTrends } from "@/components/usage-trends"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { usageSummaryExportUrl, type Period } from "@/lib/api"
import type { SummaryBy, UsageSummary } from "@/lib/api-types"
import { successRatePercent, usageBucket } from "@/lib/charts"
import {
  KEY_TREND_TOP,
  LOW_SUCCESS_RATE_PERCENT,
  USAGE_OPENING_PERIOD_HOURS,
} from "@/lib/constants"
import { formatCount } from "@/lib/format"
import { presetChoice, searchPeriod } from "@/lib/period"
import { queryKeys } from "@/lib/query"
import { barPercent } from "@/lib/usage"
import { cn } from "@/lib/utils"
import { browserTimeZone } from "@/lib/time-zone"
import { useApi } from "@/session"

const BY_CHOICES: { value: SummaryBy; label: string; column: string }[] = [
  { value: "kid", label: "키별", column: "키" },
  { value: "owner", label: "소유자별", column: "소유자" },
]

type Search = { period: Period; by: SummaryBy }

/**
 * A count drawn as a bar in its own track: the bar is the share of the column's largest
 * value, and the number sits just past its tip, outside it — the track keeps room on the
 * right for that number, so no bar is shortened to fit its label. 12px thick, rounded at
 * the data end only. The bar repeats the number, so it is hidden from screen readers.
 */
function BarCell({
  value,
  max,
  column,
}: {
  value: number
  max: number
  column: string
}) {
  const percent = barPercent(value, max)
  return (
    <TableCell className="min-w-44">
      <div className="relative mr-20 h-6">
        <div
          aria-hidden="true"
          className="absolute top-1.5 left-0 h-3 rounded-r-[4px] bg-chart-series"
          style={{ width: `${percent}%`, minWidth: value > 0 ? 2 : 0 }}
        />
        <span
          data-column={column}
          className="absolute top-0.5 ml-1.5 text-xs whitespace-nowrap tabular-nums"
          style={{ left: `${percent}%` }}
        >
          {formatCount(value)}
        </span>
      </div>
    </TableCell>
  )
}

/** Successes over requests, with a thin meter; below LOW_SUCCESS_RATE_PERCENT it says so
 * in words and an icon as well as colour. */
function SuccessCell({ row }: { row: UsageSummary["rows"][number] }) {
  const rate = successRatePercent(row)
  const low = rate !== null && rate < LOW_SUCCESS_RATE_PERCENT
  return (
    <TableCell className="min-w-32">
      <div
        data-low-success={low || undefined}
        className={cn("flex flex-col gap-1", low && "text-status-warn")}
      >
        <span className="flex items-center gap-1 font-medium tabular-nums">
          {low && <TriangleAlertIcon aria-hidden="true" className="size-3.5" />}
          {rate === null ? "—" : `${rate.toFixed(1)}%`}
          {low && <span>낮음</span>}
        </span>
        <div
          aria-hidden="true"
          className={cn(
            "h-1.5 w-full max-w-28 overflow-hidden rounded-full",
            low ? "bg-status-warn/20" : "bg-chart-series/15"
          )}
        >
          <div
            className={cn(
              "h-full rounded-full",
              low ? "bg-status-warn" : "bg-chart-series"
            )}
            style={{ width: `${rate ?? 0}%` }}
          />
        </div>
        <span className="text-xs text-muted-foreground tabular-nums">
          성공 <span data-column="successes">{formatCount(row.successes)}</span>
          건
        </span>
      </div>
    </TableCell>
  )
}

export function UsageView() {
  const api = useApi()
  const [choice, setChoice] = React.useState<PeriodChoice>(() =>
    presetChoice(USAGE_OPENING_PERIOD_HOURS, new Date())
  )
  const [by, setBy] = React.useState<SummaryBy>("kid")
  // The screen opens on the last week, already read (#94): the reads start out applied, so
  // each goes out once, with the first render, and no effect sends it again. A new period or
  // grouping needs 집계.
  const [applied, setApplied] = React.useState<Search>(() => ({
    period: choice.period,
    by,
  }))
  // The zone the trend's buckets are aligned in: the browser's own, as the period is.
  const [timeZone] = React.useState(browserTimeZone)
  const summary = useQuery({
    queryKey: queryKeys.usage(applied.period, applied.by),
    queryFn: () => api.usageSummary(applied.period, applied.by),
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
    queryFn: () => api.usageTimeseries(applied.period, bucket!, timeZone!),
    enabled: bucket !== null,
    // A new period redraws over the last one, dimmed, instead of flashing a skeleton.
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

  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!isPeriodComplete(choice.period)) return
    // A preset runs up to now, not up to when it was picked.
    const period = searchPeriod(choice, new Date())
    setChoice({ ...choice, period })
    setApplied({ period, by })
  }

  const rows = summary.data?.rows ?? []
  const maxRequests = Math.max(0, ...rows.map((row) => row.requests))
  const maxTokens = Math.max(0, ...rows.map((row) => row.total_tokens))
  const shownBy = BY_CHOICES.find((item) => item.value === summary.data?.by)
  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="사용량"
        description="요청 결과를 키별 또는 소유자별로 셉니다."
      >
        <RefreshButton
          onRefresh={() => {
            void summary.refetch()
            if (bucket === null) return
            void trend.refetch()
            void keyTrend.refetch()
          }}
          fetching={
            summary.isFetching || trend.isFetching || keyTrend.isFetching
          }
        />
        {/* The summary on screen, every row of it, not the fields being edited. */}
        <ExportLink href={usageSummaryExportUrl(applied.period, applied.by)} />
      </PageHeader>
      <Card>
        <CardContent>
          <form
            onSubmit={submit}
            aria-label="사용량 집계"
            className="flex flex-col gap-4"
          >
            <PeriodPicker
              idPrefix="usage"
              value={choice}
              onChange={setChoice}
            />
            {/* How the rows are grouped, not which rows: kept apart from the period. */}
            <div className="flex flex-col gap-3 border-t pt-4 sm:flex-row sm:items-end sm:justify-between">
              <fieldset className="flex flex-col gap-2">
                <legend className="mb-2 text-sm font-medium">집계 기준</legend>
                <div className="inline-flex w-fit gap-0.5 rounded-lg border bg-background p-0.5">
                  {BY_CHOICES.map((item) => (
                    <label
                      key={item.value}
                      className="relative inline-flex h-8 items-center rounded-md px-3 text-sm text-muted-foreground has-checked:bg-muted has-checked:font-semibold has-checked:text-foreground has-focus-visible:ring-3 has-focus-visible:ring-ring/50 pointer-coarse:h-10"
                    >
                      <input
                        type="radio"
                        name="usage-by"
                        value={item.value}
                        checked={by === item.value}
                        onChange={() => setBy(item.value)}
                        className="absolute inset-0 cursor-pointer appearance-none rounded-md opacity-0"
                      />
                      {item.label}
                    </label>
                  ))}
                </div>
              </fieldset>
              <Button
                type="submit"
                size="lg"
                disabled={!isPeriodComplete(choice.period)}
                className="self-start sm:self-auto"
              >
                <SearchIcon data-icon="inline-start" />
                집계
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>
      {bucket === null && <NoChartNotice timeZone={timeZone} />}
      {trend.isError && <ErrorAlert error={trend.error} />}
      {bucket !== null && trend.isPending && (
        <Skeleton className="h-80 w-full" />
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
          <p role="status" className="text-sm text-muted-foreground">
            {shownBy?.label ?? summary.data.by}{" "}
            <span data-testid="usage-row-count">{rows.length}</span>개 · 요청
            많은 순 · 성공률 {LOW_SUCCESS_RATE_PERCENT}% 미만은 낮음
          </p>
          {rows.length > 0 && (
            <div className="rounded-lg border bg-card">
              <Table scrollLabel="사용량 순위 표">
                <TableHeader>
                  <TableRow>
                    <TableHead>{shownBy?.column ?? summary.data.by}</TableHead>
                    <TableHead>요청</TableHead>
                    <TableHead>토큰 (total_tokens)</TableHead>
                    <TableHead>성공률</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rows.map((row) => (
                    <TableRow key={row.key} data-usage-key={row.key}>
                      <TableCell className="font-mono text-xs">
                        {row.key}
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
                      <SuccessCell row={row} />
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </>
      )}
    </div>
  )
}
