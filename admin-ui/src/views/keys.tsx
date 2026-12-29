import * as React from "react"
import { useQuery } from "@tanstack/react-query"
import { KeyRoundIcon, TriangleAlertIcon } from "lucide-react"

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
import type { Key, ListedKey } from "@/lib/api-types"
import {
  EXPIRING_SOON_DAYS,
  KEY_STATUSES,
  RECENT_REVOKED_DAYS,
} from "@/lib/constants"
import { formatDate, formatTimestamp } from "@/lib/format"
import {
  keyDisplayStatus,
  keyEnd,
  keyFigures,
  keyLastUsed,
  type KeyDisplayStatus,
} from "@/lib/keys"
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
  // Null until the list is read: the figure keeps its place, so nothing below it jumps.
  value: number | null
  label: string
  warn?: boolean
}) {
  return (
    // The label first for a screen reader; the figure on top for the eye.
    <div className="flex flex-col-reverse justify-end gap-0.5 card-surface px-4.5 py-3.5">
      <dt className="text-[0.8rem] text-muted-foreground">{label}</dt>
      <dd
        className={cn(
          "text-[1.625rem] leading-8 font-semibold",
          warn && value !== null && value > 0 && "text-status-warn"
        )}
      >
        {value ?? "—"}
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
  const now = new Date()
  const figures = list.isSuccess ? keyFigures(keys, now) : null
  // False when the audit database could not be read: then no key's last use is known, which
  // is not the same as "never used".
  const lastUsedAvailable = list.data?.last_used_available ?? true
  return (
    <div className="flex flex-col gap-5">
      <PageHeader title="키">
        <RefreshButton
          onRefresh={() => list.refetch()}
          fetching={list.isFetching}
        />
        <Button
          className="pointer-coarse:h-11"
          onClick={() => setIssuing(true)}
        >
          <KeyRoundIcon data-icon="inline-start" />키 발급
        </Button>
      </PageHeader>
      <dl aria-describedby={figuresId} className="grid grid-cols-3 gap-4">
        <Figure value={figures?.active ?? null} label="활성" />
        <Figure
          value={figures?.expiringSoon ?? null}
          label={`${EXPIRING_SOON_DAYS}일 내 만료`}
          warn
        />
        <Figure
          value={figures?.recentlyRevoked ?? null}
          label={`최근 ${RECENT_REVOKED_DAYS}일 폐기`}
        />
      </dl>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <FilterChips
          label="키 필터"
          fields={FILTER_FIELDS}
          values={filters}
          onChange={(name, value) =>
            setFilters((previous) => ({ ...previous, [name]: value }))
          }
        />
        {/* What the figures above and the table below both count. */}
        {list.isSuccess && (
          <p id={figuresId} className="text-[0.8rem] text-muted-foreground">
            {filtered ? "필터 결과" : "전체"}{" "}
            <span data-testid="key-count">{keys.length}</span>개
          </p>
        )}
      </div>
      {list.isPending && <Skeleton className="h-48 w-full" />}
      {list.isError && <ErrorAlert error={list.error} />}
      {list.isSuccess && (
        <>
          {keys.length > 0 && !lastUsedAvailable && (
            <p
              data-testid="last-used-unavailable"
              className="flex items-center gap-1.5 text-sm text-status-warn"
            >
              <TriangleAlertIcon aria-hidden="true" className="size-4" />
              마지막 사용 조회 실패(감사 DB) · 키 목록은 정상 · 원인은 관리 앱
              로그
            </p>
          )}
          {keys.length === 0 ? (
            <p role="status" className="text-sm text-muted-foreground">
              {filtered ? "일치하는 키 없음" : "키 없음"}
            </p>
          ) : (
            <>
              <div className="card-surface">
                <Table scrollLabel="키 표">
                  <TableHeader>
                    <TableRow>
                      <TableHead>키</TableHead>
                      <TableHead>소유자</TableHead>
                      <TableHead>프로젝트</TableHead>
                      <TableHead>상태</TableHead>
                      <TableHead>만료</TableHead>
                      <TableHead>마지막 사용</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {keys.map((item) => (
                      <KeyRow
                        key={item.kid}
                        item={item}
                        displayStatus={keyDisplayStatus(item, keys)}
                        lastUsedAvailable={lastUsedAvailable}
                        now={now}
                        selected={drawerOpen && current?.kid === item.kid}
                        onOpen={() => openKey(item)}
                      />
                    ))}
                  </TableBody>
                </Table>
              </div>
              {/* The two limits of 마지막 사용, said once, under the column they are about. */}
              <p
                data-testid="last-used-limits"
                className="text-xs text-muted-foreground"
              >
                마지막 사용: 수 분 지연 · 감사 DB 도입 전 사용은 기록 없음
              </p>
            </>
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
  displayStatus,
  lastUsedAvailable,
  now,
  selected,
  onOpen,
}: {
  item: ListedKey
  displayStatus: KeyDisplayStatus
  lastUsedAvailable: boolean
  now: Date
  selected: boolean
  onOpen: () => void
}) {
  const end = keyEnd(item)
  const lastUsed = keyLastUsed(item, lastUsedAvailable, now)
  return (
    <TableRow
      data-kid={item.kid}
      data-status={item.status}
      data-expiring={displayStatus === "expiring" || undefined}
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
          className="min-h-6 rounded-sm text-left font-mono text-[0.8rem] underline-offset-4 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring"
        >
          {item.kid}
        </button>
        {item.label !== null && (
          <span className="block text-xs text-muted-foreground">
            {item.label}
          </span>
        )}
      </TableCell>
      <TableCell>
        {item.owner}
        <span className="block text-xs text-muted-foreground">{item.team}</span>
      </TableCell>
      <TableCell>{item.project ?? "—"}</TableCell>
      <TableCell>
        <StatusBadge status={displayStatus} />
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
      <TableCell
        data-testid="key-last-used"
        className={cn(
          "tabular-nums",
          lastUsed.at === null && "text-muted-foreground"
        )}
      >
        {lastUsed.at === null ? (
          lastUsed.text
        ) : (
          <>
            <time dateTime={lastUsed.at}>{lastUsed.text}</time>
            <span className="block text-xs text-muted-foreground">
              {formatTimestamp(lastUsed.at)}
            </span>
          </>
        )}
      </TableCell>
    </TableRow>
  )
}
