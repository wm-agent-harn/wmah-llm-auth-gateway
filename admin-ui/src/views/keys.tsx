import * as React from "react"
import { useQuery } from "@tanstack/react-query"
import { KeyRoundIcon } from "lucide-react"

import { ErrorAlert } from "@/components/error-alert"
import { FilterChips, type FilterField } from "@/components/filter-chips"
import { IssueKeyDialog } from "@/components/issue-key-dialog"
import { KeyDrawer } from "@/components/key-drawer"
import { PageHeader, RefreshButton } from "@/components/page-header"
import { StatusBadge } from "@/components/status-badge"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { EMPTY_KEY_FILTERS, type KeyFilters } from "@/lib/api"
import type { Key } from "@/lib/api-types"
import {
  EXPIRING_SOON_DAYS,
  KEY_STATUSES,
  RECENT_REVOKED_DAYS,
} from "@/lib/constants"
import { formatDate, isExpiringSoon } from "@/lib/format"
import { keyEnd, keyFigures } from "@/lib/keys"
import { KEY_STATUS_LABELS, labelOf } from "@/lib/labels"
import { keyListQuery } from "@/lib/query"
import { cn } from "@/lib/utils"
import { useApi } from "@/session"

const FILTER_FIELDS: FilterField<keyof KeyFilters>[] = [
  {
    name: "status",
    label: "상태",
    kind: "choice",
    choices: KEY_STATUSES,
    choiceLabel: (value) => labelOf(KEY_STATUS_LABELS, value),
  },
  { name: "team", label: "팀", kind: "text" },
  { name: "owner", label: "소유자", kind: "text" },
]

/** The row's own button for a kid — what the drawer hands focus back to. */
function rowTrigger(kid: string): HTMLElement | null {
  return document.querySelector<HTMLElement>(
    `[data-row-trigger="${CSS.escape(kid)}"]`
  )
}

function Figure({
  value,
  label,
  warn = false,
}: {
  value: number
  label: string
  warn?: boolean
}) {
  return (
    // The label first for a screen reader; the figure on top for the eye.
    <div className="flex flex-col-reverse justify-end gap-0.5 rounded-lg border bg-card px-3 py-2.5">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd
        className={cn(
          "text-2xl leading-tight font-semibold tabular-nums",
          warn && value > 0 && "text-status-warn"
        )}
      >
        {value}
      </dd>
    </div>
  )
}

export function KeysView() {
  const api = useApi()
  // Every chip change is a new search: the server filters by exact match.
  const [filters, setFilters] = React.useState<KeyFilters>(EMPTY_KEY_FILTERS)
  const [issuing, setIssuing] = React.useState(false)
  // The key in the drawer, as it was when chosen or as a revoke or reissue in the drawer
  // left it; the list's fresher copy wins below. A key the list no longer holds (filtered
  // out by its new status) is shown as that action left it. It outlives `drawerOpen` by the
  // close animation.
  const [selected, setSelected] = React.useState<Key | null>(null)
  const [drawerOpen, setDrawerOpen] = React.useState(false)
  const list = useQuery(keyListQuery(api, filters))

  const keys = list.data?.keys ?? []
  const current =
    selected === null
      ? null
      : (keys.find((item) => item.kid === selected.kid) ?? selected)

  function openKey(item: Key) {
    setSelected(item)
    setDrawerOpen(true)
  }

  function selectKid(kid: string) {
    const next = keys.find((item) => item.kid === kid)
    if (next) setSelected(next)
  }

  const figuresId = React.useId()
  const filtered = Object.values(filters).some((value) => value !== "")
  const figures = keyFigures(keys, new Date())
  return (
    <div className="flex flex-col gap-4">
      <PageHeader title="키">
        <RefreshButton
          onRefresh={() => list.refetch()}
          fetching={list.isFetching}
        />
        <Button size="lg" onClick={() => setIssuing(true)}>
          <KeyRoundIcon data-icon="inline-start" />키 발급
        </Button>
      </PageHeader>
      <FilterChips
        label="키 필터"
        fields={FILTER_FIELDS}
        values={filters}
        onChange={(name, value) =>
          setFilters((previous) => ({ ...previous, [name]: value }))
        }
      />
      {list.isPending && <Skeleton className="h-48 w-full" />}
      {list.isError && <ErrorAlert error={list.error} />}
      {list.isSuccess && (
        <>
          <section aria-labelledby={figuresId} className="flex flex-col gap-2">
            <p id={figuresId} className="text-xs text-muted-foreground">
              {filtered ? "필터를 적용한 목록" : "전체 목록"}{" "}
              <span data-testid="key-count">{keys.length}</span>개 기준
            </p>
            <dl className="grid grid-cols-3 gap-2 sm:max-w-xl">
              <Figure value={figures.active} label="활성" />
              <Figure
                value={figures.expiringSoon}
                label={`${EXPIRING_SOON_DAYS}일 안에 만료`}
                warn
              />
              <Figure
                value={figures.recentlyRevoked}
                label={`최근 ${RECENT_REVOKED_DAYS}일 폐기`}
              />
            </dl>
          </section>
          {keys.length === 0 ? (
            <p role="status" className="text-sm text-muted-foreground">
              {filtered ? "필터에 맞는 키가 없습니다." : "키가 없습니다."}
            </p>
          ) : (
            <div className="rounded-lg border bg-card">
              <Table scrollLabel="키 표">
                <TableHeader>
                  <TableRow>
                    <TableHead>키</TableHead>
                    <TableHead>소유자</TableHead>
                    <TableHead>프로젝트</TableHead>
                    <TableHead>상태</TableHead>
                    <TableHead>만료</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {keys.map((item) => (
                    <KeyRow
                      key={item.kid}
                      item={item}
                      selected={drawerOpen && current?.kid === item.kid}
                      onOpen={() => openKey(item)}
                    />
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </>
      )}
      <IssueKeyDialog open={issuing} onClose={() => setIssuing(false)} />
      <KeyDrawer
        open={drawerOpen}
        item={current}
        keys={keys}
        finalFocus={() => (current === null ? null : rowTrigger(current.kid))}
        onSelect={selectKid}
        onChanged={setSelected}
        onClose={() => setDrawerOpen(false)}
        onClosed={() => setSelected(null)}
      />
    </div>
  )
}

function KeyRow({
  item,
  selected,
  onOpen,
}: {
  item: Key
  selected: boolean
  onOpen: () => void
}) {
  const end = keyEnd(item)
  return (
    <TableRow
      data-kid={item.kid}
      data-status={item.status}
      data-expiring={isExpiringSoon(item) || undefined}
      data-selected={selected || undefined}
      onClick={onOpen}
      className="cursor-pointer data-selected:bg-primary/7 data-selected:[&>td:first-child]:shadow-[inset_3px_0_0_var(--color-primary)]"
    >
      <TableCell>
        {/* The row's keyboard way in; a click anywhere on the row does the same. */}
        <button
          type="button"
          data-row-trigger={item.kid}
          aria-label={`${item.kid} 상세`}
          onClick={(event) => {
            event.stopPropagation()
            onOpen()
          }}
          className="min-h-6 rounded-sm text-left font-mono text-[0.8rem] underline-offset-4 outline-none hover:underline focus-visible:ring-3 focus-visible:ring-ring/50"
        >
          {item.kid}
        </button>
        <span className="block text-xs text-muted-foreground">
          {item.label ?? "라벨 없음"}
        </span>
      </TableCell>
      <TableCell>
        {item.owner}
        <span className="block text-xs text-muted-foreground">{item.team}</span>
      </TableCell>
      <TableCell>{item.project ?? "—"}</TableCell>
      <TableCell>
        <StatusBadge item={item} />
      </TableCell>
      <TableCell className="tabular-nums">
        {formatDate(end.at)}
        <span
          data-testid="key-end-note"
          className="block text-xs text-muted-foreground"
        >
          {end.note}
        </span>
      </TableCell>
    </TableRow>
  )
}
