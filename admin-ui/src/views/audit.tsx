import * as React from "react"
import {
  keepPreviousData,
  useInfiniteQuery,
  useQuery,
} from "@tanstack/react-query"
import { SearchIcon } from "lucide-react"

import { AuditEventDrawer } from "@/components/audit-event-drawer"
import { AuditHistogram } from "@/components/audit-histogram"
import { ErrorAlert } from "@/components/error-alert"
import { NoChartNotice } from "@/components/no-chart-notice"
import { FilterChips, type FilterField } from "@/components/filter-chips"
import { PageHeader, RefreshButton } from "@/components/page-header"
import {
  EMPTY_PERIOD_CHOICE,
  isPeriodComplete,
  PeriodPicker,
  type PeriodChoice,
} from "@/components/period-fields"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import { Spinner } from "@/components/ui/spinner"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import {
  EMPTY_AUDIT_FILTERS,
  EMPTY_PERIOD,
  type AuditFilters,
  type Period,
} from "@/lib/api"
import type { AuditEvent } from "@/lib/api-types"
import { eventOutcome } from "@/lib/audit"
import { histogramBucket } from "@/lib/charts"
import {
  ACTIONS,
  ACTOR_KINDS,
  AUDIT_PAGE_SIZE,
  EVENT_KINDS,
} from "@/lib/constants"
import { formatActor, formatTimestamp } from "@/lib/format"
import {
  ACTION_LABELS,
  ACTOR_KIND_LABELS,
  EVENT_KIND_LABELS,
  labelOf,
} from "@/lib/labels"
import { searchPeriod } from "@/lib/period"
import { queryKeys } from "@/lib/query"
import { browserTimeZone } from "@/lib/time-zone"
import { useApi } from "@/session"

type Search = { period: Period; filters: AuditFilters }

const FILTER_FIELDS: FilterField<keyof AuditFilters>[] = [
  {
    name: "event_kind",
    label: "종류",
    kind: "choice",
    choices: EVENT_KINDS,
    choiceLabel: (value) => labelOf(EVENT_KIND_LABELS, value),
  },
  {
    name: "action",
    label: "동작",
    kind: "choice",
    choices: ACTIONS,
    choiceLabel: (value) => labelOf(ACTION_LABELS, value),
  },
  { name: "kid", label: "키", kind: "text" },
  { name: "owner", label: "소유자", kind: "text" },
  { name: "team", label: "팀", kind: "text" },
  {
    name: "actor_kind",
    label: "행위자 종류",
    kind: "choice",
    choices: ACTOR_KINDS,
    choiceLabel: (value) => labelOf(ACTOR_KIND_LABELS, value),
  },
  { name: "actor_id", label: "행위자 ID", kind: "text" },
]

function rowTrigger(entryId: string): HTMLElement | null {
  return document.querySelector<HTMLElement>(
    `[data-row-trigger="${CSS.escape(entryId)}"]`
  )
}

export function AuditView() {
  const api = useApi()
  const [choice, setChoice] = React.useState<PeriodChoice>(EMPTY_PERIOD_CHOICE)
  const [filters, setFilters] =
    React.useState<AuditFilters>(EMPTY_AUDIT_FILTERS)
  // Nothing is searched until the operator submits a complete period. After that, a filter
  // chip re-runs the search over the period on screen; a new period needs 검색.
  const [applied, setApplied] = React.useState<Search | null>(null)
  const [selected, setSelected] = React.useState<AuditEvent | null>(null)
  const [drawerOpen, setDrawerOpen] = React.useState(false)
  // The results line: where focus lands when the drawer closes on "이 값으로 거르기",
  // whose new search replaces the row that opened it.
  const resultsRef = React.useRef<HTMLParagraphElement>(null)
  const focusResults = React.useRef(false)
  // The zone the histogram's buckets are aligned in: the browser's own, as the period is.
  const [timeZone] = React.useState(browserTimeZone)
  const search = useInfiniteQuery({
    queryKey: queryKeys.audit(
      applied?.period ?? EMPTY_PERIOD,
      applied?.filters ?? EMPTY_AUDIT_FILTERS
    ),
    queryFn: ({ pageParam }) =>
      api.audit(applied!.period, applied!.filters, {
        limit: AUDIT_PAGE_SIZE,
        cursor: pageParam,
      }),
    initialPageParam: null as string | null,
    getNextPageParam: (lastPage) => lastPage.next_cursor,
    enabled: applied !== null,
  })
  // Null when the period is too long for any bucket, or the browser's zone has no IANA
  // name: then there is no histogram to ask for.
  const bucket =
    applied === null || timeZone === null
      ? null
      : histogramBucket(applied.period)
  const histogram = useQuery({
    queryKey: queryKeys.auditHistogram(
      applied?.period ?? EMPTY_PERIOD,
      applied?.filters ?? EMPTY_AUDIT_FILTERS,
      bucket ?? "day",
      timeZone ?? ""
    ),
    queryFn: () =>
      api.auditHistogram(applied!.period, applied!.filters, bucket!, timeZone!),
    enabled: applied !== null && bucket !== null,
    // A new search redraws over the last one, dimmed, instead of flashing a skeleton.
    placeholderData: keepPreviousData,
  })

  /** A histogram column: search again over just its bucket, under the same filters. */
  function narrowTo(period: Period) {
    if (applied === null) return
    setChoice({ period, preset: null })
    setApplied({ period, filters: applied.filters })
  }

  function setFilter(name: keyof AuditFilters, value: string) {
    const next = { ...filters, [name]: value }
    setFilters(next)
    if (applied !== null) setApplied({ period: applied.period, filters: next })
  }

  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!isPeriodComplete(choice.period)) return
    // A preset runs up to now, not up to when it was picked.
    const period = searchPeriod(choice, new Date())
    setChoice({ ...choice, period })
    setApplied({ period, filters })
  }

  const events = search.data?.pages.flatMap((page) => page.events) ?? []
  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="감사"
        description="PostgreSQL lag_audit.usage_events — 최신순, 기간 필수. Redis 스트림은 7일, 이 표는 그 이후의 유일한 사본입니다."
      >
        {applied !== null && (
          <RefreshButton
            onRefresh={() => {
              void search.refetch()
              if (bucket !== null) void histogram.refetch()
            }}
            fetching={search.isFetching || histogram.isFetching}
          />
        )}
      </PageHeader>
      <Card>
        <CardContent>
          <form
            onSubmit={submit}
            aria-label="감사 검색"
            className="flex flex-col gap-4"
          >
            <PeriodPicker
              idPrefix="audit"
              value={choice}
              onChange={setChoice}
            />
            <div className="flex flex-col gap-3 border-t pt-4 md:flex-row md:items-start md:justify-between">
              <FilterChips
                label="감사 필터"
                fields={FILTER_FIELDS}
                values={filters}
                onChange={setFilter}
              />
              <Button
                type="submit"
                size="lg"
                disabled={!isPeriodComplete(choice.period)}
                className="self-start"
              >
                <SearchIcon data-icon="inline-start" />
                검색
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>
      {applied !== null && bucket === null && (
        <NoChartNotice timeZone={timeZone} />
      )}
      {histogram.isError && <ErrorAlert error={histogram.error} />}
      {histogram.isSuccess && bucket !== null && applied !== null && (
        <AuditHistogram
          data={histogram.data}
          period={applied.period}
          fetching={histogram.isFetching || histogram.isPlaceholderData}
          stale={histogram.isPlaceholderData}
          onNarrow={narrowTo}
        />
      )}
      {applied !== null && search.isPending && (
        <Skeleton className="h-48 w-full" />
      )}
      {search.isError && <ErrorAlert error={search.error} />}
      {/* Mounted for as long as there is a search, so a new count is announced. */}
      {applied !== null && (
        <p
          ref={resultsRef}
          role="status"
          tabIndex={-1}
          className="text-sm text-muted-foreground outline-none"
        >
          {search.isPending && "검색 중…"}
          {search.isSuccess && (
            <>
              <span data-testid="audit-row-count">{events.length}</span>건 표시
              {search.hasNextPage ? " · 더 있음" : " · 끝"}
            </>
          )}
        </p>
      )}
      {search.isSuccess && (
        <>
          {events.length > 0 && (
            <div className="rounded-lg border bg-card">
              <Table scrollLabel="감사 이벤트 표">
                <TableHeader>
                  <TableRow>
                    <TableHead>시각</TableHead>
                    <TableHead>종류</TableHead>
                    <TableHead>동작</TableHead>
                    <TableHead>경로</TableHead>
                    <TableHead>키</TableHead>
                    <TableHead>행위자</TableHead>
                    <TableHead>결과</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {events.map((event) => {
                    const isSelected =
                      drawerOpen &&
                      selected?.stream_entry_id === event.stream_entry_id
                    const open = () => {
                      setSelected(event)
                      setDrawerOpen(true)
                    }
                    return (
                      <TableRow
                        key={event.stream_entry_id}
                        data-entry-id={event.stream_entry_id}
                        data-selected={isSelected || undefined}
                        onClick={open}
                        className="cursor-pointer data-selected:bg-primary/7 data-selected:[&>td:first-child]:shadow-[inset_3px_0_0_var(--color-primary)]"
                      >
                        <TableCell className="tabular-nums">
                          <button
                            type="button"
                            data-row-trigger={event.stream_entry_id}
                            aria-label={`${formatTimestamp(event.occurred_at)} 이벤트 상세`}
                            onClick={(click) => {
                              click.stopPropagation()
                              open()
                            }}
                            className="min-h-6 rounded-sm text-left underline-offset-4 outline-none hover:underline focus-visible:ring-3 focus-visible:ring-ring/50"
                          >
                            {formatTimestamp(event.occurred_at)}
                          </button>
                        </TableCell>
                        <TableCell>
                          {labelOf(EVENT_KIND_LABELS, event.event_kind)}
                        </TableCell>
                        <TableCell>
                          {event.action
                            ? labelOf(ACTION_LABELS, event.action)
                            : (event.phase ?? "—")}
                        </TableCell>
                        <TableCell className="font-mono text-xs">
                          {event.route ?? "—"}
                        </TableCell>
                        <TableCell className="font-mono text-xs">
                          {event.kid ?? "—"}
                        </TableCell>
                        <TableCell>{formatActor(event.actor)}</TableCell>
                        <TableCell className="tabular-nums">
                          {eventOutcome(event)}
                        </TableCell>
                      </TableRow>
                    )
                  })}
                </TableBody>
              </Table>
            </div>
          )}
          {search.hasNextPage && (
            <div className="flex justify-center">
              <Button
                variant="outline"
                onClick={() => search.fetchNextPage()}
                disabled={search.isFetchingNextPage}
              >
                {search.isFetchingNextPage && (
                  <Spinner data-icon="inline-start" />
                )}
                더 보기
                <span className="text-muted-foreground">
                  (다음 {AUDIT_PAGE_SIZE}건)
                </span>
              </Button>
            </div>
          )}
        </>
      )}
      <AuditEventDrawer
        open={drawerOpen}
        event={selected}
        finalFocus={() => {
          if (focusResults.current) {
            focusResults.current = false
            return resultsRef.current
          }
          return selected === null ? null : rowTrigger(selected.stream_entry_id)
        }}
        onFilter={(name, value) => {
          focusResults.current = true
          setFilter(name, value)
          setDrawerOpen(false)
        }}
        onClose={() => setDrawerOpen(false)}
        onClosed={() => setSelected(null)}
      />
    </div>
  )
}
