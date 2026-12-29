import * as React from "react"
import {
  keepPreviousData,
  useInfiniteQuery,
  useQuery,
} from "@tanstack/react-query"
import { SearchIcon, TriangleAlertIcon } from "lucide-react"

import { AuditEventDrawer } from "@/components/audit-event-drawer"
import { AuditHistogram } from "@/components/audit-histogram"
import { ErrorAlert } from "@/components/error-alert"
import { NoChartNotice } from "@/components/no-chart-notice"
import { FilterChips, type FilterField } from "@/components/filter-chips"
import { ExportLink, PageHeader, RefreshButton } from "@/components/page-header"
import { StatusLabel } from "@/components/status-badge"
import {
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
  auditExportUrl,
  EMPTY_AUDIT_FILTERS,
  type AuditFilters,
  type Period,
} from "@/lib/api"
import type { AuditEvent } from "@/lib/api-types"
import { eventOutcome, isFailedProxyOutcome, noEventsNote } from "@/lib/audit"
import { histogramBucket } from "@/lib/charts"
import {
  ACTIONS,
  ACTOR_KINDS,
  AUDIT_OPENING_PERIOD_HOURS,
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
import { presetChoice } from "@/lib/period"
import { queryKeys } from "@/lib/query"
import { browserTimeZone } from "@/lib/time-zone"
import { cn } from "@/lib/utils"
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
  { name: "correlation_id", label: "요청 번호", kind: "text" },
]

function rowTrigger(entryId: string): HTMLElement | null {
  return document.querySelector<HTMLElement>(
    `[data-row-trigger="${CSS.escape(entryId)}"]`
  )
}

export function AuditView() {
  const api = useApi()
  const [choice, setChoice] = React.useState<PeriodChoice>(() =>
    presetChoice(AUDIT_OPENING_PERIOD_HOURS, new Date())
  )
  const [filters, setFilters] =
    React.useState<AuditFilters>(EMPTY_AUDIT_FILTERS)
  // The screen opens on the last day, already searched (#94): the search starts out applied,
  // so it goes out once, with the first render, and no effect sends it again. A preset runs
  // the search as soon as it is picked, and a filter chip re-runs it over the period on
  // screen; a period typed by hand needs 검색.
  const [applied, setApplied] = React.useState<Search>(() => ({
    period: choice.period,
    filters,
  }))
  const [selected, setSelected] = React.useState<AuditEvent | null>(null)
  const [drawerOpen, setDrawerOpen] = React.useState(false)
  // The results line: where focus lands when the drawer closes on "이 값으로 필터",
  // whose new search replaces the row that opened it.
  const resultsRef = React.useRef<HTMLParagraphElement>(null)
  const focusResults = React.useRef(false)
  // The zone the histogram's buckets are aligned in: the browser's own, as the period is.
  const [timeZone] = React.useState(browserTimeZone)
  const search = useInfiniteQuery({
    queryKey: queryKeys.audit(applied.period, applied.filters),
    queryFn: ({ pageParam }) =>
      api.audit(applied.period, applied.filters, {
        limit: AUDIT_PAGE_SIZE,
        cursor: pageParam,
      }),
    initialPageParam: null as string | null,
    getNextPageParam: (lastPage) => lastPage.next_cursor,
    // A new search redraws over the last one, dimmed, as the histogram does.
    placeholderData: keepPreviousData,
  })
  // Null when the period is too long for any bucket, or the browser's zone has no IANA
  // name: then there is no histogram to ask for.
  const bucket = timeZone === null ? null : histogramBucket(applied.period)
  const histogram = useQuery({
    queryKey: queryKeys.auditHistogram(
      applied.period,
      applied.filters,
      bucket ?? "day",
      timeZone ?? ""
    ),
    queryFn: () =>
      api.auditHistogram(applied.period, applied.filters, bucket!, timeZone!),
    enabled: bucket !== null,
    // A new search redraws over the last one, dimmed, instead of flashing a skeleton.
    placeholderData: keepPreviousData,
  })

  /** A histogram column: search again over just its bucket, under the same filters. */
  function narrowTo(period: Period) {
    setChoice({ period, preset: null })
    setApplied({ period, filters: applied.filters })
  }

  function pickPeriod(next: PeriodChoice) {
    setChoice(next)
    if (next.preset !== null) setApplied({ period: next.period, filters })
  }

  function setFilter(name: keyof AuditFilters, value: string) {
    const next = { ...filters, [name]: value }
    setFilters(next)
    setApplied({ period: applied.period, filters: next })
  }

  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (isPeriodComplete(choice.period))
      setApplied({ period: choice.period, filters })
  }

  function refresh() {
    // A preset runs up to now, not up to when it was picked: a new period is a new search.
    if (choice.preset !== null) {
      const now = presetChoice(choice.preset, new Date())
      if (now.period.until !== applied.period.until) {
        pickPeriod(now)
        return
      }
    }
    void search.refetch()
    if (bucket !== null) void histogram.refetch()
  }

  const events = search.data?.pages.flatMap((page) => page.events) ?? []
  const emptyNote = events.length === 0 ? noEventsNote(applied.filters) : null
  return (
    <div className="flex flex-col gap-5">
      <PageHeader title="감사">
        <RefreshButton
          onRefresh={refresh}
          fetching={search.isFetching || histogram.isFetching}
        />
        {/* The search on screen, not the fields being edited. */}
        <ExportLink
          href={auditExportUrl(applied.period, applied.filters)}
          label="CSV 내보내기"
        />
      </PageHeader>
      <Card>
        <CardContent>
          <form
            onSubmit={submit}
            aria-label="감사 검색"
            className="flex flex-col gap-4"
          >
            <div className="flex flex-wrap items-center gap-3">
              <PeriodPicker
                idPrefix="audit"
                value={choice}
                onChange={pickPeriod}
              />
            </div>
            <div className="flex flex-col gap-3 border-t pt-4 md:flex-row md:items-start md:justify-between">
              <FilterChips
                label="감사 필터"
                fields={FILTER_FIELDS}
                values={filters}
                onChange={setFilter}
              />
              {choice.preset === null && (
                <Button
                  type="submit"
                  disabled={!isPeriodComplete(choice.period)}
                  className="self-start pointer-coarse:h-11"
                >
                  <SearchIcon data-icon="inline-start" />
                  검색
                </Button>
              )}
            </div>
          </form>
        </CardContent>
      </Card>
      {bucket === null && <NoChartNotice timeZone={timeZone} />}
      {histogram.isError && <ErrorAlert error={histogram.error} />}
      {histogram.isSuccess && bucket !== null && (
        <AuditHistogram
          data={histogram.data}
          period={applied.period}
          fetching={histogram.isFetching || histogram.isPlaceholderData}
          stale={histogram.isPlaceholderData}
          onNarrow={narrowTo}
        />
      )}
      {search.isPending && <Skeleton className="h-48 w-full" />}
      {search.isError && <ErrorAlert error={search.error} />}
      {/* Always mounted — there is always a search — so a new count is announced. */}
      <p
        ref={resultsRef}
        role="status"
        tabIndex={-1}
        className="text-sm text-muted-foreground outline-none"
      >
        {(search.isPending || search.isPlaceholderData) && "검색 중…"}
        {search.isSuccess && !search.isPlaceholderData && (
          <>
            <span data-testid="audit-row-count">{events.length}</span>건
            {search.hasNextPage && " · 더 있음"}
            {emptyNote !== null && ` · ${emptyNote}`}
          </>
        )}
      </p>
      {search.isSuccess && (
        <>
          {events.length > 0 && (
            <div
              className={cn(
                "card-surface transition-opacity duration-(--motion-fast) ease-(--motion-ease-standard) motion-reduce:transition-none",
                (search.isPlaceholderData ||
                  (search.isFetching && !search.isFetchingNextPage)) &&
                  "opacity-50"
              )}
            >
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
                            className="min-h-6 rounded-sm text-left underline-offset-4 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring"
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
                          {/* A failed proxy call in the warn tone, with an icon and its
                              words: colour never says it alone, and red stays on the
                              destructive buttons. */}
                          {isFailedProxyOutcome(event) ? (
                            <StatusLabel
                              tone="warn"
                              icon={TriangleAlertIcon}
                              data-testid="failed-outcome"
                            >
                              {eventOutcome(event)}
                            </StatusLabel>
                          ) : (
                            eventOutcome(event)
                          )}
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
          // A new search may have replaced the row while its drawer was open.
          return (
            (selected && rowTrigger(selected.stream_entry_id)) ??
            resultsRef.current
          )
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
