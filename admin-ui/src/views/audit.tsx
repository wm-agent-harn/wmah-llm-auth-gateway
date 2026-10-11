import * as React from "react"
import { useInfiniteQuery } from "@tanstack/react-query"
import { SearchIcon } from "lucide-react"

import { ChoiceSelect } from "@/components/choice-select"
import { ErrorAlert } from "@/components/error-alert"
import { PageHeader, RefreshButton } from "@/components/page-header"
import { isPeriodComplete, PeriodFields } from "@/components/period-fields"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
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
import {
  ACTIONS,
  ACTOR_KINDS,
  AUDIT_PAGE_SIZE,
  EVENT_KINDS,
} from "@/lib/constants"
import { formatActor, formatTimestamp } from "@/lib/format"
import { queryKeys } from "@/lib/query"
import { useApi } from "@/session"

type Search = { period: Period; filters: AuditFilters }

const TEXT_FIELDS: {
  name: "kid" | "owner" | "team" | "actor_id"
  label: string
}[] = [
  { name: "kid", label: "kid" },
  { name: "owner", label: "owner" },
  { name: "team", label: "team" },
  { name: "actor_id", label: "actor id" },
]

function outcome(event: AuditEvent): string {
  return (
    [event.result, event.http_status, event.status_after]
      .filter((part) => part !== null && part !== "")
      .join(" · ") || "—"
  )
}

export function AuditView() {
  const api = useApi()
  const [period, setPeriod] = React.useState<Period>(EMPTY_PERIOD)
  const [filters, setFilters] =
    React.useState<AuditFilters>(EMPTY_AUDIT_FILTERS)
  // Nothing is searched until the operator submits a complete period.
  const [applied, setApplied] = React.useState<Search | null>(null)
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

  function set(name: keyof AuditFilters, value: string) {
    setFilters((previous) => ({ ...previous, [name]: value }))
  }

  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!isPeriodComplete(period)) return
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
            onRefresh={() => search.refetch()}
            fetching={search.isFetching}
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
            <PeriodFields
              idPrefix="audit"
              period={period}
              onChange={setPeriod}
            />
            <FieldGroup>
              <div className="grid gap-4 md:grid-cols-4">
                <ChoiceSelect
                  id="audit-event-kind"
                  label="event_kind"
                  choices={EVENT_KINDS}
                  anyLabel="전체"
                  value={filters.event_kind}
                  onChange={(value) => set("event_kind", value)}
                />
                <ChoiceSelect
                  id="audit-action"
                  label="action"
                  choices={ACTIONS}
                  anyLabel="전체"
                  value={filters.action}
                  onChange={(value) => set("action", value)}
                />
                <ChoiceSelect
                  id="audit-actor-kind"
                  label="actor kind"
                  choices={ACTOR_KINDS}
                  anyLabel="전체"
                  value={filters.actor_kind}
                  onChange={(value) => set("actor_kind", value)}
                />
                {TEXT_FIELDS.map((field) => (
                  <Field key={field.name}>
                    <FieldLabel htmlFor={`audit-${field.name}`}>
                      {field.label}
                    </FieldLabel>
                    <Input
                      id={`audit-${field.name}`}
                      value={filters[field.name]}
                      onChange={(event) => set(field.name, event.target.value)}
                    />
                  </Field>
                ))}
              </div>
            </FieldGroup>
            <div className="flex justify-end">
              <Button type="submit" disabled={!isPeriodComplete(period)}>
                <SearchIcon data-icon="inline-start" />
                검색
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>
      {applied !== null && search.isPending && (
        <Skeleton className="h-48 w-full" />
      )}
      {search.isError && <ErrorAlert error={search.error} />}
      {search.isSuccess && (
        <>
          <p className="text-sm text-muted-foreground">
            <span data-testid="audit-row-count">{events.length}</span>건 표시
            {search.hasNextPage ? " · 더 있음" : " · 끝"}
          </p>
          {events.length > 0 && (
            <Table scrollLabel="감사 이벤트 표">
              <TableHeader>
                <TableRow>
                  <TableHead>시각</TableHead>
                  <TableHead>event_kind</TableHead>
                  <TableHead>action / phase</TableHead>
                  <TableHead>route</TableHead>
                  <TableHead>kid</TableHead>
                  <TableHead>owner</TableHead>
                  <TableHead>team</TableHead>
                  <TableHead>actor</TableHead>
                  <TableHead>결과</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {events.map((event) => (
                  <TableRow
                    key={event.stream_entry_id}
                    data-entry-id={event.stream_entry_id}
                  >
                    <TableCell className="tabular-nums">
                      {formatTimestamp(event.occurred_at)}
                    </TableCell>
                    <TableCell>{event.event_kind}</TableCell>
                    <TableCell>{event.action ?? event.phase ?? "—"}</TableCell>
                    <TableCell className="font-mono">
                      {event.route ?? "—"}
                    </TableCell>
                    <TableCell className="font-mono">
                      {event.kid ?? "—"}
                    </TableCell>
                    <TableCell>{event.owner ?? "—"}</TableCell>
                    <TableCell>{event.team ?? "—"}</TableCell>
                    <TableCell>{formatActor(event.actor)}</TableCell>
                    <TableCell>{outcome(event)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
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
              </Button>
            </div>
          )}
        </>
      )}
    </div>
  )
}
