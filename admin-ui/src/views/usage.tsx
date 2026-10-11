import * as React from "react"
import { useQuery } from "@tanstack/react-query"
import { SearchIcon } from "lucide-react"

import { ChoiceSelect } from "@/components/choice-select"
import { ErrorAlert } from "@/components/error-alert"
import { PageHeader, RefreshButton } from "@/components/page-header"
import { isPeriodComplete, PeriodFields } from "@/components/period-fields"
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
import { EMPTY_PERIOD, type Period } from "@/lib/api"
import type { SummaryBy } from "@/lib/api-types"
import { queryKeys } from "@/lib/query"
import { useApi } from "@/session"

const BY_CHOICES = ["kid", "owner"] as const

type Search = { period: Period; by: SummaryBy }

export function UsageView() {
  const api = useApi()
  const [period, setPeriod] = React.useState<Period>(EMPTY_PERIOD)
  const [by, setBy] = React.useState<SummaryBy>("kid")
  // Nothing is read until the operator submits a complete period.
  const [applied, setApplied] = React.useState<Search | null>(null)
  const summary = useQuery({
    queryKey: queryKeys.usage(
      applied?.period ?? EMPTY_PERIOD,
      applied?.by ?? "kid"
    ),
    queryFn: () => api.usageSummary(applied!.period, applied!.by),
    enabled: applied !== null,
  })

  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!isPeriodComplete(period)) return
    setApplied({ period, by })
  }

  const rows = summary.data?.rows ?? []
  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="사용량"
        description="프록시 결과(proxy_usage · outcome)를 키 또는 owner 별로 셉니다 — 기간 필수."
      >
        {applied !== null && (
          <RefreshButton
            onRefresh={() => summary.refetch()}
            fetching={summary.isFetching}
          />
        )}
      </PageHeader>
      <Card>
        <CardContent>
          <form
            onSubmit={submit}
            aria-label="사용량 집계"
            className="flex flex-col gap-4"
          >
            <PeriodFields
              idPrefix="usage"
              period={period}
              onChange={setPeriod}
            />
            <div className="grid items-end gap-4 md:grid-cols-4">
              <ChoiceSelect
                id="usage-by"
                label="집계 기준"
                choices={BY_CHOICES}
                value={by}
                onChange={(value) => setBy(value as SummaryBy)}
              />
              <Button type="submit" disabled={!isPeriodComplete(period)}>
                <SearchIcon data-icon="inline-start" />
                집계
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>
      {applied !== null && summary.isPending && (
        <Skeleton className="h-48 w-full" />
      )}
      {summary.isError && <ErrorAlert error={summary.error} />}
      {summary.isSuccess && (
        <>
          <p className="text-sm text-muted-foreground">
            {summary.data.by} 별{" "}
            <span data-testid="usage-row-count">{rows.length}</span>개
          </p>
          {rows.length > 0 && (
            <Table scrollLabel="사용량 집계 표">
              <TableHeader>
                <TableRow>
                  <TableHead>{summary.data.by}</TableHead>
                  <TableHead className="text-right">요청</TableHead>
                  <TableHead className="text-right">성공</TableHead>
                  <TableHead className="text-right">total_tokens</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((row) => (
                  <TableRow key={row.key} data-usage-key={row.key}>
                    <TableCell className="font-mono">{row.key}</TableCell>
                    <TableCell
                      className="text-right tabular-nums"
                      data-column="requests"
                    >
                      {row.requests}
                    </TableCell>
                    <TableCell
                      className="text-right tabular-nums"
                      data-column="successes"
                    >
                      {row.successes}
                    </TableCell>
                    <TableCell
                      className="text-right tabular-nums"
                      data-column="total_tokens"
                    >
                      {row.total_tokens}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </>
      )}
    </div>
  )
}
