import * as React from "react"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { CircleCheckIcon, EllipsisIcon, UserPlusIcon } from "lucide-react"

import { ConfirmDialog } from "@/components/confirm-dialog"
import { CreateAccountDialog } from "@/components/create-account-dialog"
import { ErrorAlert } from "@/components/error-alert"
import { PageHeader, RefreshButton } from "@/components/page-header"
import { ResetPasswordDialog } from "@/components/reset-password-dialog"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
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
import { accountsQuery, queryKeys } from "@/lib/query"
import { useApi } from "@/session"

/** A row's actions behind one menu button, named for the row's account. Closing a dialog an
 * item opened puts focus back on that button; the offboard and delete items also hand it to
 * their confirmation, since either can remove the row, and focus then has to go elsewhere. */
function AccountActions({
  username,
  onReset,
  onOffboard,
  onDelete,
}: {
  username: string
  onReset: () => void
  onOffboard: (opener: HTMLElement | null) => void
  onDelete: (opener: HTMLElement | null) => void
}) {
  const trigger = React.useRef<HTMLButtonElement>(null)
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        ref={trigger}
        render={
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={`${username} 계정 동작`}
          />
        }
      >
        <EllipsisIcon aria-hidden="true" />
      </DropdownMenuTrigger>
      <DropdownMenuContent>
        <DropdownMenuItem onClick={() => onReset()}>
          비밀번호 리셋
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem
          variant="destructive"
          onClick={() => onOffboard(trigger.current)}
        >
          오프보딩
        </DropdownMenuItem>
        <DropdownMenuItem onClick={() => onDelete(trigger.current)}>
          계정 삭제
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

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
  const list = useQuery(accountsQuery(api))
  // The row's menu button that opened a confirmation. A delete or offboard removes its row,
  // so focus then goes to what the action left on screen instead of to nowhere.
  const opener = React.useRef<HTMLElement | null>(null)
  const countRef = React.useRef<HTMLParagraphElement>(null)
  const resultRef = React.useRef<HTMLDivElement>(null)

  function openFrom(
    button: HTMLElement | null,
    open: (account: Account) => void,
    account: Account
  ) {
    opener.current = button
    open(account)
  }

  // Back to the row's menu button, or — the row gone with the account — to the result or
  // count.
  function focusAfterOffboard() {
    const button = opener.current
    return button?.isConnected ? button : resultRef.current
  }
  function focusAfterDelete() {
    const button = opener.current
    return button?.isConnected ? button : countRef.current
  }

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
    toast.add({
      title: `${result.username} 오프보딩 완료 · 키 ${result.revoked_kids.length}개 폐기`,
      type: "success",
    })
    // Revoked keys show on the key screen, the removed account here.
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: queryKeys.accounts }),
      queryClient.invalidateQueries({ queryKey: queryKeys.keys }),
    ])
  }

  const accounts = list.data?.accounts ?? []
  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        title="콘솔 계정"
        description="개발자 콘솔(/console) 사용자 계정입니다. 퇴사나 이동 때는 삭제 대신 오프보딩을 쓰세요. 오프보딩은 그 사람의 활성 키까지 폐기합니다."
      >
        <RefreshButton
          onRefresh={() => list.refetch()}
          fetching={list.isFetching}
        />
        <Button
          className="pointer-coarse:h-11"
          onClick={() => setCreating(true)}
        >
          <UserPlusIcon data-icon="inline-start" />
          계정 생성
        </Button>
      </PageHeader>
      {offboarded && (
        <Alert
          ref={resultRef}
          data-testid="offboard-result"
          role="status"
          tabIndex={-1}
          className="outline-none"
        >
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
          <p
            ref={countRef}
            tabIndex={-1}
            className="text-sm text-muted-foreground outline-none"
          >
            <span data-testid="account-count">{accounts.length}</span>개
          </p>
          {accounts.length > 0 && (
            <div className="card-surface">
              <Table scrollLabel="콘솔 계정 표">
                <TableHeader>
                  <TableRow>
                    <TableHead>사용자명</TableHead>
                    <TableHead>팀</TableHead>
                    <TableHead>생성</TableHead>
                    <TableHead>비밀번호 변경</TableHead>
                    <TableHead>
                      <span className="sr-only">작업</span>
                    </TableHead>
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
                        <div className="flex justify-end">
                          <AccountActions
                            username={account.username}
                            onReset={() => setResetting(account)}
                            onOffboard={(button) =>
                              openFrom(button, setOffboarding, account)
                            }
                            onDelete={(button) =>
                              openFrom(button, setDeleting, account)
                            }
                          />
                        </div>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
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
        confirmLabel="오프보딩"
        confirmText={offboarding?.username}
        finalFocus={focusAfterOffboard}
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
        confirmLabel="계정 삭제"
        finalFocus={focusAfterDelete}
        onConfirm={remove}
        onClose={() => setDeleting(null)}
      />
    </div>
  )
}
