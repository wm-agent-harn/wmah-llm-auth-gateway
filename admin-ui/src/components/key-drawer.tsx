import * as React from "react"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { BanIcon, RefreshCcwIcon } from "lucide-react"

import { ConfirmDialog } from "@/components/confirm-dialog"
import { CopyButton } from "@/components/copy-button"
import { ErrorAlert } from "@/components/error-alert"
import { ReissueKeyDialog } from "@/components/reissue-key-dialog"
import { StatusBadge } from "@/components/status-badge"
import { Button } from "@/components/ui/button"
import {
  Sheet,
  SheetBody,
  SheetCloseButton,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import { Spinner } from "@/components/ui/spinner"
import { toast } from "@/components/ui/toast"
import { EMPTY_AUDIT_FILTERS } from "@/lib/api"
import type { Key, KeyList } from "@/lib/api-types"
import { eventSummary } from "@/lib/audit"
import { KEY_HISTORY_DAYS, KEY_HISTORY_LIMIT } from "@/lib/constants"
import { formatTimestamp, lastHours } from "@/lib/format"
import {
  isGraceOver,
  keyDisplayStatus,
  keyEnd,
  keyLineage,
  revokeNote,
  withKey,
  type LineageLink,
} from "@/lib/keys"
import { queryKeys } from "@/lib/query"
import { cn } from "@/lib/utils"
import { useApi } from "@/session"

type FinalFocus = React.ComponentProps<typeof SheetContent>["finalFocus"]

/**
 * One key, opened from its row: details, lineage, recent history, and the reissue and
 * revoke that used to sit in the row. The reissue and revoke dialogs are nested inside the
 * drawer, so closing them returns to it, not to the page.
 */
export function KeyDrawer({
  open,
  item,
  keys,
  finalFocus,
  onSelect,
  onChanged,
  onClose,
  onClosed,
}: {
  open: boolean
  item: Key | null
  // The loaded list: a lineage neighbour it holds can be opened from here, and it says which
  // other key of the same scope works.
  keys: readonly Key[]
  finalFocus: FinalFocus
  onSelect: (kid: string) => void
  // The key as a revoke or reissue from this drawer left it.
  onChanged: (item: Key) => void
  onClose: () => void
  // The close animation finished: the selection can be dropped.
  onClosed: () => void
}) {
  return (
    <Sheet
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose()
      }}
      onOpenChangeComplete={(next) => {
        if (!next) onClosed()
      }}
    >
      <SheetContent data-testid="key-drawer" finalFocus={finalFocus}>
        {item !== null && (
          <KeyDetails
            item={item}
            keys={keys}
            onSelect={onSelect}
            onChanged={onChanged}
          />
        )}
      </SheetContent>
    </Sheet>
  )
}

function KeyDetails({
  item,
  keys,
  onSelect,
  onChanged,
}: {
  item: Key
  keys: readonly Key[]
  onSelect: (kid: string) => void
  onChanged: (item: Key) => void
}) {
  const api = useApi()
  const queryClient = useQueryClient()
  const lineageId = React.useId()
  const historyId = React.useId()
  const [reissuing, setReissuing] = React.useState(false)
  const [revoking, setRevoking] = React.useState(false)
  const titleRef = React.useRef<HTMLHeadingElement>(null)
  const reissueRef = React.useRef<HTMLButtonElement>(null)
  const revokeRef = React.useRef<HTMLButtonElement>(null)

  // Back to the button that opened the dialog — or, when the action removed it (the key is
  // no longer active), to the drawer's title, so focus never drops out of the drawer.
  function focusAfterReissue() {
    const button = reissueRef.current
    return button?.isConnected ? button : titleRef.current
  }
  function focusAfterRevoke() {
    const button = revokeRef.current
    return button?.isConnected ? button : titleRef.current
  }

  async function revoke() {
    const result = await api.revokeKey(item.kid)
    // The revoke's answer is the key as it now is — shown even when the list, filtered
    // by status, no longer holds it.
    onChanged(result)
    // In the lists as well, which may fail to be read again: the revoke dialog of the other key
    // of this scope would go on saying that this one works.
    queryClient.setQueriesData<KeyList>(
      { queryKey: queryKeys.keys },
      (list) => list && withKey(list, result)
    )
    toast.add({ title: `${result.kid} 폐기됨`, type: "success" })
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: queryKeys.keys }),
      queryClient.invalidateQueries({ queryKey: queryKeys.keyHistories }),
    ])
  }

  // A replaced key that still works was reissued already.
  const canReissue = item.status === "active" && item.grace_until === null
  const canRevoke = item.status === "active" || item.status === "expired"
  const stillWorks = revokeNote(item, keys)
  return (
    <>
      <SheetHeader>
        <div className="flex min-w-0 flex-1 flex-col gap-2">
          <SheetDescription>키 상세</SheetDescription>
          <SheetTitle
            ref={titleRef}
            tabIndex={-1}
            className="font-mono wrap-anywhere outline-none"
          >
            {item.kid}
          </SheetTitle>
          <div className="flex flex-wrap items-center gap-2">
            <StatusBadge status={keyDisplayStatus(item, keys)} />
            <CopyButton value={item.kid} label="kid 복사" />
          </div>
        </div>
        <SheetCloseButton />
      </SheetHeader>
      <SheetBody>
        <dl className="grid grid-cols-[5.5rem_minmax(0,1fr)] gap-x-3 gap-y-2">
          <dt className="text-muted-foreground">소유자·팀</dt>
          <dd className="wrap-anywhere">
            {item.owner} · {item.team}
          </dd>
          <dt className="text-muted-foreground">프로젝트</dt>
          <dd className="wrap-anywhere">{item.project ?? "—"}</dd>
          <dt className="text-muted-foreground">라벨</dt>
          <dd className="wrap-anywhere">{item.label ?? "—"}</dd>
          <dt className="text-muted-foreground">생성</dt>
          <dd className="tabular-nums">{formatTimestamp(item.created_at)}</dd>
          <dt className="text-muted-foreground">만료</dt>
          <dd className="tabular-nums">
            {formatTimestamp(item.expires_at)}
            {item.grace_until !== null
              ? "에 막힘"
              : (item.status === "active" || isGraceOver(item)) && (
                  <>, {keyEnd(item).note}</>
                )}
          </dd>
          {item.superseded_at !== null && (
            <>
              <dt className="text-muted-foreground">교체</dt>
              <dd className="tabular-nums">
                {formatTimestamp(item.superseded_at)}
              </dd>
            </>
          )}
          {item.revoked_at !== null && (
            <>
              <dt className="text-muted-foreground">폐기</dt>
              <dd className="tabular-nums">
                {formatTimestamp(item.revoked_at)}
              </dd>
            </>
          )}
        </dl>
        <section aria-labelledby={lineageId} className="flex flex-col gap-2">
          <h3
            id={lineageId}
            className="text-xs font-semibold text-muted-foreground"
          >
            계보
          </h3>
          <Lineage item={item} keys={keys} onSelect={onSelect} />
        </section>
        <section aria-labelledby={historyId} className="flex flex-col gap-2">
          <h3
            id={historyId}
            className="text-xs font-semibold text-muted-foreground"
          >
            최근 기록{" "}
            <span className="font-normal">
              {KEY_HISTORY_DAYS}일 · 최대 {KEY_HISTORY_LIMIT}건
            </span>
          </h3>
          <KeyHistory key={item.kid} kid={item.kid} />
        </section>
      </SheetBody>
      {(canReissue || canRevoke) && (
        <SheetFooter>
          {canReissue && (
            <Button
              ref={reissueRef}
              size="lg"
              aria-label={`${item.kid} 재발급`}
              onClick={() => setReissuing(true)}
            >
              <RefreshCcwIcon data-icon="inline-start" />
              재발급
            </Button>
          )}
          {canRevoke && (
            <Button
              ref={revokeRef}
              size="lg"
              variant="destructive-outline"
              aria-label={`${item.kid} 폐기`}
              onClick={() => setRevoking(true)}
            >
              <BanIcon data-icon="inline-start" />
              폐기
            </Button>
          )}
        </SheetFooter>
      )}
      <ReissueKeyDialog
        target={reissuing ? item : null}
        finalFocus={focusAfterReissue}
        onReissued={onChanged}
        onClose={() => setReissuing(false)}
      />
      <ConfirmDialog
        open={revoking}
        title="키 폐기"
        description={
          <>
            <span className="font-mono wrap-anywhere">{item.kid}</span> (
            {item.owner} · {item.team}) 키를 폐기합니다. 즉시 차단되며 되돌릴 수
            없습니다.
            {stillWorks !== null && (
              <p className="mt-2 font-medium wrap-anywhere text-foreground">
                {stillWorks}
              </p>
            )}
          </>
        }
        confirmLabel="키 폐기"
        finalFocus={focusAfterRevoke}
        onConfirm={revoke}
        onClose={() => setRevoking(false)}
      />
    </>
  )
}

function Lineage({
  item,
  keys,
  onSelect,
}: {
  item: Key
  keys: readonly Key[]
  onSelect: (kid: string) => void
}) {
  const { previous, next } = keyLineage(item, keys)
  if (previous === null && next === null) {
    return <p className="text-sm text-muted-foreground">재발급 이력 없음</p>
  }
  return (
    <ol className="flex flex-col">
      {previous !== null && (
        <LineageStep
          link={previous}
          note="이 키가 교체한 키"
          onSelect={onSelect}
        />
      )}
      <LineageStep current note="이 키">
        <code className="font-mono text-xs wrap-anywhere">{item.kid}</code>
      </LineageStep>
      {next !== null && (
        <LineageStep link={next} note="이 키를 교체한 키" onSelect={onSelect} />
      )}
    </ol>
  )
}

function LineageStep({
  link,
  note,
  current = false,
  onSelect,
  children,
}: {
  link?: LineageLink
  note: string
  current?: boolean
  onSelect?: (kid: string) => void
  children?: React.ReactNode
}) {
  return (
    <li
      aria-current={current ? "true" : undefined}
      className={cn(
        "relative flex min-h-9 flex-wrap items-center gap-x-2 py-1 pl-6",
        "before:absolute before:top-0 before:bottom-0 before:left-[5px] before:border-l-2 before:border-border",
        "after:absolute after:top-1/2 after:left-0 after:size-3 after:-translate-y-1/2 after:rounded-full after:border-2",
        current
          ? "after:border-primary after:bg-primary"
          : "after:border-status-off after:bg-popover"
      )}
    >
      {children}
      {link !== undefined &&
        (link.listed && onSelect ? (
          <button
            type="button"
            aria-label={`${link.kid} 상세`}
            onClick={() => onSelect(link.kid)}
            className="min-h-6 rounded-sm font-mono text-xs wrap-anywhere text-link underline-offset-4 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring"
          >
            {link.kid}
          </button>
        ) : (
          <code className="font-mono text-xs wrap-anywhere">{link.kid}</code>
        ))}
      <span className="text-xs text-muted-foreground">
        {note}
        {link !== undefined && !link.listed && " · 지금 목록에 없음"}
      </span>
    </li>
  )
}

function KeyHistory({ kid }: { kid: string }) {
  const api = useApi()
  // Fixed when the key is opened, so the query stays one cache entry while it is shown.
  const [period] = React.useState(() =>
    lastHours(KEY_HISTORY_DAYS * 24, new Date())
  )
  const history = useQuery({
    queryKey: queryKeys.keyHistory(kid, period),
    queryFn: () =>
      api.audit(
        period,
        { ...EMPTY_AUDIT_FILTERS, kid },
        { limit: KEY_HISTORY_LIMIT, cursor: null }
      ),
  })

  if (history.isPending) {
    return (
      <p
        role="status"
        className="flex items-center gap-2 text-sm text-muted-foreground"
      >
        <Spinner aria-hidden="true" />
        불러오는 중
      </p>
    )
  }
  if (history.isError) return <ErrorAlert error={history.error} />
  const events = history.data.events
  if (events.length === 0) {
    return (
      <p role="status" className="text-sm text-muted-foreground">
        기록 없음
      </p>
    )
  }
  return (
    <>
      <ul className="flex flex-col text-xs">
        {events.map((event) => (
          <li
            key={event.stream_entry_id}
            className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 border-b py-1.5 last:border-b-0"
          >
            <time
              dateTime={event.occurred_at}
              className="text-muted-foreground tabular-nums"
            >
              {formatTimestamp(event.occurred_at)}
            </time>
            <span className="wrap-anywhere">{eventSummary(event)}</span>
          </li>
        ))}
      </ul>
      {history.data.next_cursor !== null && (
        <p className="text-xs text-muted-foreground">이전 기록: 감사 화면</p>
      )}
    </>
  )
}
