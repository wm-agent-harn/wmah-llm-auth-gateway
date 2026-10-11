import * as React from "react"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { CircleCheckIcon, UserPlusIcon } from "lucide-react"

import { ConfirmDialog } from "@/components/confirm-dialog"
import { CreateAccountDialog } from "@/components/create-account-dialog"
import { ErrorAlert } from "@/components/error-alert"
import { PageHeader, RefreshButton } from "@/components/page-header"
import { ResetPasswordDialog } from "@/components/reset-password-dialog"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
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
import { toast } from "@/components/ui/toast"
import type { Account, OffboardResult } from "@/lib/api-types"
import { formatTimestamp } from "@/lib/format"
import { queryKeys } from "@/lib/query"
import { useApi } from "@/session"

export function AccountsView() {
  const api = useApi()
  const queryClient = useQueryClient()
  const [creating, setCreating] = React.useState(false)
  const [resetting, setResetting] = React.useState<Account | null>(null)
  const [deleting, setDeleting] = React.useState<Account | null>(null)
  const [offboarding, setOffboarding] = React.useState<Account | null>(null)
  const [offboarded, setOffboarded] = React.useState<OffboardResult | null>(
    null
  )
  const list = useQuery({
    queryKey: queryKeys.accounts,
    queryFn: () => api.accounts(),
  })

  async function remove() {
    if (deleting === null) return
    await api.deleteAccount(deleting.username)
    toast.add({ title: `${deleting.username} 삭제됨`, type: "success" })
    await queryClient.invalidateQueries({ queryKey: queryKeys.accounts })
  }

  async function offboard() {
    if (offboarding === null) return
    const result = await api.offboard(offboarding.username)
    setOffboarded(result)
    // Revoked keys show on the key screen, the removed account here.
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: queryKeys.accounts }),
      queryClient.invalidateQueries({ queryKey: queryKeys.keys }),
    ])
  }

  const accounts = list.data?.accounts ?? []
  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="콘솔 계정"
        description="개발자 콘솔(/console) 사용자. 퇴사·이동은 삭제가 아니라 오프보딩으로 — 그 사람의 활성 키까지 폐기합니다."
      >
        <RefreshButton
          onRefresh={() => list.refetch()}
          fetching={list.isFetching}
        />
        <Button size="sm" onClick={() => setCreating(true)}>
          <UserPlusIcon data-icon="inline-start" />
          계정 생성
        </Button>
      </PageHeader>
      {offboarded && (
        <Alert data-testid="offboard-result">
          <CircleCheckIcon />
          <AlertTitle>{offboarded.username} 오프보딩 완료</AlertTitle>
          <AlertDescription>
            계정을 삭제했고, 활성 키{" "}
            <span data-testid="offboard-revoked-count">
              {offboarded.revoked_kids.length}
            </span>
            개를 폐기했습니다
            {offboarded.revoked_kids.length > 0 && (
              <>
                :{" "}
                <span className="font-mono">
                  {offboarded.revoked_kids.join(", ")}
                </span>
              </>
            )}
            . 키 화면에서 owner {offboarded.username} 의 활성 키가 0개인지
            확인하세요.
          </AlertDescription>
        </Alert>
      )}
      {list.isPending && <Skeleton className="h-48 w-full" />}
      {list.isError && <ErrorAlert error={list.error} />}
      {list.isSuccess && (
        <>
          <p className="text-sm text-muted-foreground">
            <span data-testid="account-count">{accounts.length}</span>개
          </p>
          {accounts.length > 0 && (
            <Table scrollLabel="콘솔 계정 표">
              <TableHeader>
                <TableRow>
                  <TableHead>사용자명</TableHead>
                  <TableHead>team</TableHead>
                  <TableHead>생성</TableHead>
                  <TableHead>비밀번호 변경</TableHead>
                  <TableHead>작업</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {accounts.map((account) => (
                  <TableRow
                    key={account.username}
                    data-username={account.username}
                  >
                    <TableCell className="font-mono">
                      {account.username}
                    </TableCell>
                    <TableCell>{account.team}</TableCell>
                    <TableCell className="tabular-nums">
                      {formatTimestamp(account.created_at)}
                    </TableCell>
                    <TableCell className="tabular-nums">
                      {formatTimestamp(account.password_changed_at)}
                    </TableCell>
                    <TableCell>
                      <div className="flex gap-1">
                        <Button
                          size="xs"
                          variant="outline"
                          aria-label={`${account.username} 비밀번호 리셋`}
                          onClick={() => setResetting(account)}
                        >
                          리셋
                        </Button>
                        <Button
                          size="xs"
                          variant="destructive"
                          aria-label={`${account.username} 오프보딩`}
                          onClick={() => setOffboarding(account)}
                        >
                          오프보딩
                        </Button>
                        <Button
                          size="xs"
                          variant="ghost"
                          aria-label={`${account.username} 삭제`}
                          onClick={() => setDeleting(account)}
                        >
                          삭제
                        </Button>
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </>
      )}
      <CreateAccountDialog open={creating} onClose={() => setCreating(false)} />
      <ResetPasswordDialog
        target={resetting}
        onClose={() => setResetting(null)}
      />
      <ConfirmDialog
        open={offboarding !== null}
        title="오프보딩"
        description={
          <>
            <span className="font-mono">{offboarding?.username}</span> (
            {offboarding?.team}) 이 owner 인 활성 키를 모두 폐기하고 계정을
            삭제합니다. 되돌릴 수 없습니다.
          </>
        }
        confirmLabel="오프보딩 확인"
        onConfirm={offboard}
        onClose={() => setOffboarding(null)}
      />
      <ConfirmDialog
        open={deleting !== null}
        title="계정 삭제"
        description={
          <>
            <span className="font-mono">{deleting?.username}</span> 계정만
            삭제합니다. 이 사람이 owner 인 키는 그대로 살아 있습니다 — 사람이
            떠나는 경우라면 오프보딩을 쓰세요.
          </>
        }
        confirmLabel="삭제 확인"
        onConfirm={remove}
        onClose={() => setDeleting(null)}
      />
    </div>
  )
}
