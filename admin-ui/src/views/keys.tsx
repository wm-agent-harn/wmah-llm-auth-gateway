import * as React from "react"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { KeyRoundIcon, SearchIcon } from "lucide-react"

import { ChoiceSelect } from "@/components/choice-select"
import { ConfirmDialog } from "@/components/confirm-dialog"
import { ErrorAlert } from "@/components/error-alert"
import { IssueKeyDialog } from "@/components/issue-key-dialog"
import { PageHeader, RefreshButton } from "@/components/page-header"
import { ReissueKeyDialog } from "@/components/reissue-key-dialog"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Field, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Skeleton } from "@/components/ui/skeleton"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { toast } from "@/components/ui/toast"
import { EMPTY_KEY_FILTERS, type KeyFilters } from "@/lib/api"
import type { Key, KeyStatus } from "@/lib/api-types"
import { EXPIRING_SOON_DAYS, KEY_STATUSES } from "@/lib/constants"
import { formatRemaining, formatTimestamp, isExpiringSoon } from "@/lib/format"
import { queryKeys } from "@/lib/query"
import { useApi } from "@/session"

const STATUS_VARIANT: Record<
  KeyStatus,
  "default" | "secondary" | "destructive" | "outline"
> = {
  active: "default",
  superseded: "secondary",
  expired: "outline",
  revoked: "destructive",
}

function RemainingCell({ item }: { item: Key }) {
  const text = formatRemaining(item)
  if (!isExpiringSoon(item)) return <span className="tabular-nums">{text}</span>
  return (
    <Badge variant="destructive" data-testid="expiring-badge">
      {text} · 만료 임박
    </Badge>
  )
}

function Lineage({ item }: { item: Key }) {
  if (!item.supersedes_kid && !item.superseded_by_kid) return <>—</>
  return (
    <span className="flex flex-col font-mono text-xs">
      {item.supersedes_kid && <span>← {item.supersedes_kid}</span>}
      {item.superseded_by_kid && <span>→ {item.superseded_by_kid}</span>}
    </span>
  )
}

export function KeysView() {
  const api = useApi()
  const queryClient = useQueryClient()
  const [draft, setDraft] = React.useState<KeyFilters>(EMPTY_KEY_FILTERS)
  const [applied, setApplied] = React.useState<KeyFilters>(EMPTY_KEY_FILTERS)
  const [issuing, setIssuing] = React.useState(false)
  const [reissuing, setReissuing] = React.useState<Key | null>(null)
  const [revoking, setRevoking] = React.useState<Key | null>(null)
  const list = useQuery({
    queryKey: queryKeys.keyList(applied),
    queryFn: () => api.keys(applied),
  })

  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setApplied(draft)
  }

  async function revoke() {
    if (revoking === null) return
    const result = await api.revokeKey(revoking.kid)
    toast.add({ title: `${result.kid} 폐기됨`, type: "success" })
    await queryClient.invalidateQueries({ queryKey: queryKeys.keys })
  }

  const keys = list.data?.keys ?? []
  const expiring = keys.filter(isExpiringSoon).length
  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="키"
        description={`게이트웨이 키 전체. 남은 일수가 ${EXPIRING_SOON_DAYS}일 이하인 활성 키는 강조됩니다.`}
      >
        <RefreshButton
          onRefresh={() => list.refetch()}
          fetching={list.isFetching}
        />
        <Button size="sm" onClick={() => setIssuing(true)}>
          <KeyRoundIcon data-icon="inline-start" />키 발급
        </Button>
      </PageHeader>
      <Card>
        <CardContent>
          <form
            onSubmit={submit}
            aria-label="키 필터"
            className="grid items-end gap-4 md:grid-cols-4"
          >
            <Field>
              <FieldLabel htmlFor="keys-owner">owner</FieldLabel>
              <Input
                id="keys-owner"
                value={draft.owner}
                onChange={(event) =>
                  setDraft({ ...draft, owner: event.target.value })
                }
              />
            </Field>
            <Field>
              <FieldLabel htmlFor="keys-team">team</FieldLabel>
              <Input
                id="keys-team"
                value={draft.team}
                onChange={(event) =>
                  setDraft({ ...draft, team: event.target.value })
                }
              />
            </Field>
            <ChoiceSelect
              id="keys-status"
              label="상태"
              choices={KEY_STATUSES}
              anyLabel="전체"
              value={draft.status}
              onChange={(status) =>
                setDraft({ ...draft, status: status as KeyFilters["status"] })
              }
            />
            <Button type="submit" variant="outline">
              <SearchIcon data-icon="inline-start" />
              적용
            </Button>
          </form>
        </CardContent>
      </Card>
      {list.isPending && <Skeleton className="h-48 w-full" />}
      {list.isError && <ErrorAlert error={list.error} />}
      {list.isSuccess && (
        <>
          <p className="text-sm text-muted-foreground">
            <span data-testid="key-count">{keys.length}</span>개
            {expiring > 0 && (
              <>
                {" "}
                · 만료 임박{" "}
                <span className="font-medium text-destructive">{expiring}</span>
                개
              </>
            )}
          </p>
          {keys.length > 0 && (
            <Table scrollLabel="키 표">
              <TableHeader>
                <TableRow>
                  <TableHead>kid</TableHead>
                  <TableHead>owner</TableHead>
                  <TableHead>team</TableHead>
                  <TableHead>project</TableHead>
                  <TableHead>label</TableHead>
                  <TableHead>상태</TableHead>
                  <TableHead>남은 일수</TableHead>
                  <TableHead>만료</TableHead>
                  <TableHead>생성</TableHead>
                  <TableHead>계보</TableHead>
                  <TableHead>작업</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {keys.map((item) => (
                  <TableRow
                    key={item.kid}
                    data-kid={item.kid}
                    data-status={item.status}
                    data-expiring={isExpiringSoon(item) || undefined}
                    className="data-[expiring=true]:bg-destructive/5"
                  >
                    <TableCell className="font-mono">{item.kid}</TableCell>
                    <TableCell>{item.owner}</TableCell>
                    <TableCell>{item.team}</TableCell>
                    <TableCell>{item.project ?? "—"}</TableCell>
                    <TableCell>{item.label ?? "—"}</TableCell>
                    <TableCell>
                      <Badge variant={STATUS_VARIANT[item.status]}>
                        {item.status}
                      </Badge>
                    </TableCell>
                    <TableCell>
                      <RemainingCell item={item} />
                    </TableCell>
                    <TableCell className="tabular-nums">
                      {formatTimestamp(item.expires_at)}
                    </TableCell>
                    <TableCell className="tabular-nums">
                      {formatTimestamp(item.created_at)}
                    </TableCell>
                    <TableCell>
                      <Lineage item={item} />
                    </TableCell>
                    <TableCell>
                      <div className="flex gap-1">
                        {item.status === "active" && (
                          <Button
                            size="xs"
                            variant="outline"
                            aria-label={`${item.kid} 재발급`}
                            onClick={() => setReissuing(item)}
                          >
                            재발급
                          </Button>
                        )}
                        {(item.status === "active" ||
                          item.status === "expired") && (
                          <Button
                            size="xs"
                            variant="destructive"
                            aria-label={`${item.kid} 폐기`}
                            onClick={() => setRevoking(item)}
                          >
                            폐기
                          </Button>
                        )}
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </>
      )}
      <IssueKeyDialog open={issuing} onClose={() => setIssuing(false)} />
      <ReissueKeyDialog target={reissuing} onClose={() => setReissuing(null)} />
      <ConfirmDialog
        open={revoking !== null}
        title="키 폐기"
        description={
          <>
            <span className="font-mono">{revoking?.kid}</span> (
            {revoking?.owner} · {revoking?.team}) 를 폐기합니다. 폐기한 키는
            되돌릴 수 없고 즉시 인증에 실패합니다.
          </>
        }
        confirmLabel="폐기 확인"
        onConfirm={revoke}
        onClose={() => setRevoking(null)}
      />
    </div>
  )
}
