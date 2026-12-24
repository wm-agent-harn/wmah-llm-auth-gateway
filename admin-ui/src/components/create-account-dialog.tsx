import * as React from "react"
import { useQueryClient } from "@tanstack/react-query"
import { UserPlusIcon } from "lucide-react"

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
import {
  Field,
  FieldDescription,
  FieldGroup,
  FieldLabel,
} from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Spinner } from "@/components/ui/spinner"
import { toast } from "@/components/ui/toast"
import type { AccountWithPassword } from "@/lib/api-types"
import { CONSOLE_USERNAME_PATTERN } from "@/lib/constants"
import { queryKeys } from "@/lib/query"
import { useApi } from "@/session"

/** Create a developer-console account; its temporary password is shown here once. */
export function CreateAccountDialog({
  open,
  onClose,
}: {
  open: boolean
  onClose: () => void
}) {
  const api = useApi()
  const queryClient = useQueryClient()
  const [username, setUsername] = React.useState("")
  const [team, setTeam] = React.useState("")
  const [pending, setPending] = React.useState(false)
  const [error, setError] = React.useState<unknown>(null)
  const [created, setCreated] = React.useState<AccountWithPassword | null>(null)

  function handleOpenChange(next: boolean) {
    if (next || pending) return
    setUsername("")
    setTeam("")
    setError(null)
    setCreated(null)
    onClose()
  }

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setPending(true)
    setError(null)
    try {
      const result = await api.createAccount(username, team)
      setCreated(result)
      // Announced by username only; the temporary password is on screen, never announced.
      toast.add({ title: `${result.username} 생성됨`, type: "success" })
      setUsername("")
      setTeam("")
      // Not awaited: the value is on screen, and 닫기 must not wait for the list (#114).
      void queryClient.invalidateQueries({ queryKey: queryKeys.accounts })
    } catch (caught) {
      setError(caught)
    } finally {
      setPending(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={handleOpenChange} disablePointerDismissal>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>콘솔 계정 생성</DialogTitle>
          <DialogDescription>
            {created
              ? `${created.username} · ${created.team} — 첫 로그인 때 이 임시 비밀번호를 바꾸게 하세요.`
              : "개발자 콘솔(/console) 사용자 계정입니다. 관리 앱 운영자 계정과는 별개입니다."}
          </DialogDescription>
        </DialogHeader>
        {error !== null && <ErrorAlert error={error} />}
        {created ? (
          <>
            <OneTimeValue
              label="임시 비밀번호"
              value={created.temporary_password}
            />
            <DialogFooter>
              <Button onClick={() => handleOpenChange(false)}>닫기</Button>
            </DialogFooter>
          </>
        ) : (
          <form onSubmit={submit} className="flex flex-col gap-4">
            <FieldGroup>
              <Field>
                <FieldLabel htmlFor="account-username">사용자명</FieldLabel>
                <Input
                  id="account-username"
                  value={username}
                  required
                  autoComplete="off"
                  onChange={(event) => setUsername(event.target.value)}
                />
                <FieldDescription>
                  형식{" "}
                  <span className="font-mono">{CONSOLE_USERNAME_PATTERN}</span>
                </FieldDescription>
              </Field>
              <Field>
                <FieldLabel htmlFor="account-team">team</FieldLabel>
                <Input
                  id="account-team"
                  value={team}
                  required
                  autoComplete="off"
                  onChange={(event) => setTeam(event.target.value)}
                />
              </Field>
            </FieldGroup>
            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                onClick={() => handleOpenChange(false)}
                disabled={pending}
              >
                취소
              </Button>
              <Button type="submit" disabled={pending}>
                {pending ? (
                  <Spinner data-icon="inline-start" />
                ) : (
                  <UserPlusIcon data-icon="inline-start" />
                )}
                생성
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  )
}
