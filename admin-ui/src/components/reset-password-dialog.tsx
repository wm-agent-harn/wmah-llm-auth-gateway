import * as React from "react"
import { useQueryClient } from "@tanstack/react-query"
import { KeySquareIcon } from "lucide-react"

import { ErrorAlert } from "@/components/error-alert"
import { OneTimeValue } from "@/components/one-time-value"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Spinner } from "@/components/ui/spinner"
import { toast } from "@/components/ui/toast"
import type { Account, AccountWithPassword } from "@/lib/api-types"
import { queryKeys } from "@/lib/query"
import { useApi } from "@/session"

/** Replace a console account's password with a temporary one, shown here once. */
export function ResetPasswordDialog({
  target,
  onClose,
}: {
  target: Account | null
  onClose: () => void
}) {
  const api = useApi()
  const queryClient = useQueryClient()
  const [pending, setPending] = React.useState(false)
  const [error, setError] = React.useState<unknown>(null)
  const [reset, setReset] = React.useState<AccountWithPassword | null>(null)

  function handleOpenChange(next: boolean) {
    if (next || pending) return
    setError(null)
    setReset(null)
    onClose()
  }

  async function confirm() {
    if (target === null) return
    setPending(true)
    setError(null)
    try {
      const result = await api.resetPassword(target.username)
      setReset(result)
      // Announced by username only; the temporary password is on screen, never announced.
      toast.add({
        title: `${result.username} 비밀번호 리셋됨`,
        type: "success",
      })
      // Not awaited: the value is on screen, and 닫기 must not wait for the list (#114).
      void queryClient.invalidateQueries({ queryKey: queryKeys.accounts })
    } catch (caught) {
      setError(caught)
    } finally {
      setPending(false)
    }
  }

  return (
    <Dialog
      open={target !== null}
      onOpenChange={handleOpenChange}
      disablePointerDismissal
    >
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>비밀번호 리셋</DialogTitle>
          <DialogDescription>
            {reset
              ? `${reset.username} — 이 임시 비밀번호를 사용자에게 전달하세요.`
              : `${target?.username} 의 비밀번호를 임시 비밀번호로 바꿉니다. 지금 비밀번호와 열린 콘솔 세션은 더 이상 쓸 수 없습니다.`}
          </DialogDescription>
        </DialogHeader>
        {error !== null && <ErrorAlert error={error} />}
        {reset ? (
          <>
            <OneTimeValue
              label="임시 비밀번호"
              value={reset.temporary_password}
            />
            <DialogFooter>
              <Button onClick={() => handleOpenChange(false)}>닫기</Button>
            </DialogFooter>
          </>
        ) : (
          <DialogFooter>
            <Button
              variant="outline"
              onClick={() => handleOpenChange(false)}
              disabled={pending}
            >
              취소
            </Button>
            <Button onClick={confirm} disabled={pending}>
              {pending ? (
                <Spinner data-icon="inline-start" />
              ) : (
                <KeySquareIcon data-icon="inline-start" />
              )}
              리셋
            </Button>
          </DialogFooter>
        )}
      </DialogContent>
    </Dialog>
  )
}
