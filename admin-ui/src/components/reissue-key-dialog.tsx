import * as React from "react"
import { useQueryClient } from "@tanstack/react-query"
import { RefreshCcwIcon } from "lucide-react"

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
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Spinner } from "@/components/ui/spinner"
import { toast } from "@/components/ui/toast"
import { parseTtlDays } from "@/lib/api"
import type { IssuedKey, Key } from "@/lib/api-types"
import { MAX_TTL_DAYS, MIN_TTL_DAYS } from "@/lib/constants"
import { queryKeys } from "@/lib/query"
import { useApi } from "@/session"

/** Replace an active key with a new one in the same scope. The old key stops working at
 * once; the new raw value is shown here once. */
export function ReissueKeyDialog({
  target,
  finalFocus,
  onReissued,
  onClose,
}: {
  target: Key | null
  // Where focus goes on close: the button that opened this is gone once the key is replaced.
  finalFocus?: React.ComponentProps<typeof DialogContent>["finalFocus"]
  // The new key's kid — never its raw value, which stays in this dialog.
  onReissued?: (successorKid: string) => void
  onClose: () => void
}) {
  const api = useApi()
  const queryClient = useQueryClient()
  const [ttlDays, setTtlDays] = React.useState("")
  const [pending, setPending] = React.useState(false)
  const [error, setError] = React.useState<unknown>(null)
  const [issued, setIssued] = React.useState<IssuedKey | null>(null)

  function handleOpenChange(next: boolean) {
    if (next || pending) return
    setTtlDays("")
    setError(null)
    setIssued(null)
    onClose()
  }

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (target === null) return
    setPending(true)
    setError(null)
    try {
      const result = await api.reissueKey(target.kid, parseTtlDays(ttlDays))
      setIssued(result)
      onReissued?.(result.kid)
      // Announced by kid only; the raw key is on screen, never in the announcement.
      toast.add({
        title: `${target.kid} 재발급됨 · 새 키 ${result.kid}`,
        type: "success",
      })
      // Not awaited: the value is on screen, and 닫기 must not wait for the list (#114).
      void queryClient.invalidateQueries({ queryKey: queryKeys.keys })
      void queryClient.invalidateQueries({ queryKey: queryKeys.keyHistories })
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
      <DialogContent className="sm:max-w-lg" finalFocus={finalFocus}>
        <DialogHeader>
          <DialogTitle>키 재발급</DialogTitle>
          <DialogDescription>
            {issued ? (
              <>
                <span className="font-mono">{target?.kid}</span> →{" "}
                <span className="font-mono" data-testid="reissued-kid">
                  {issued.kid}
                </span>{" "}
                · 남은 {issued.remaining_days}일
              </>
            ) : (
              <>
                <span className="font-mono">{target?.kid}</span> (
                {target?.owner} · {target?.team}) 를 새 키로 바꿉니다. 기존 키는
                즉시 쓸 수 없게 됩니다.
              </>
            )}
          </DialogDescription>
        </DialogHeader>
        {error !== null && <ErrorAlert error={error} />}
        {issued ? (
          <>
            <OneTimeValue label="원문 키" value={issued.secret} />
            <DialogFooter>
              <Button onClick={() => handleOpenChange(false)}>닫기</Button>
            </DialogFooter>
          </>
        ) : (
          <form onSubmit={submit} className="flex flex-col gap-4">
            <Field>
              <FieldLabel htmlFor="reissue-ttl">ttl_days (선택)</FieldLabel>
              <Input
                id="reissue-ttl"
                type="number"
                min={MIN_TTL_DAYS}
                max={MAX_TTL_DAYS}
                step={1}
                value={ttlDays}
                placeholder="기존 발급 기간"
                onChange={(event) => setTtlDays(event.target.value)}
              />
              <FieldDescription>
                비우면 기존 키가 발급될 때 정한 기간을 지금부터 다시 적용합니다.
              </FieldDescription>
            </Field>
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
                  <RefreshCcwIcon data-icon="inline-start" />
                )}
                재발급
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  )
}
