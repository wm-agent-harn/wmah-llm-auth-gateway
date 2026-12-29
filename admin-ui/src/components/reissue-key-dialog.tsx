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
import { ApiError, parseTtlDays } from "@/lib/api"
import type { Key, KeyList, ReissuedKey } from "@/lib/api-types"
import {
  MAX_TTL_DAYS,
  MIN_TTL_DAYS,
  REISSUE_GRACE_HOURS,
} from "@/lib/constants"
import { formatTimestamp } from "@/lib/format"
import { withReissued } from "@/lib/keys"
import { queryKeys } from "@/lib/query"
import { useApi } from "@/session"

// Refusals for the sake of another key of the scope.
const SCOPE_REFUSALS = ["previous_key_still_valid", "active_secret_exists"]

/** Replace an active key with a new one in the same scope. The old key stops working at once,
 * or goes on for a while when that is chosen (#130); the new raw value is shown here once. */
export function ReissueKeyDialog({
  target,
  finalFocus,
  onReissued,
  onClose,
}: {
  target: Key | null
  // Where focus goes on close: the button that opened this is gone once the key is replaced.
  finalFocus?: React.ComponentProps<typeof DialogContent>["finalFocus"]
  // The old key as it now is — never the new one's raw value, which stays in this dialog.
  onReissued?: (replaced: Key) => void
  onClose: () => void
}) {
  const api = useApi()
  const queryClient = useQueryClient()
  const [ttlDays, setTtlDays] = React.useState("")
  const [keepOldKey, setKeepOldKey] = React.useState(false)
  const [pending, setPending] = React.useState(false)
  const [error, setError] = React.useState<unknown>(null)
  const [issued, setIssued] = React.useState<ReissuedKey | null>(null)
  const blockedAt = issued?.replaced_key?.grace_until ?? null

  function handleOpenChange(next: boolean) {
    if (next || pending) return
    setTtlDays("")
    // Left on, it would keep the next key working too: a leaked one, say.
    setKeepOldKey(false)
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
      const result = await api.reissueKey(
        target.kid,
        parseTtlDays(ttlDays),
        keepOldKey
      )
      setIssued(result)
      if (result.replaced_key !== undefined) onReissued?.(result.replaced_key)
      // The list is not waited for (#114), and its copy of a key is the one shown: until it is
      // read again, it would hold the old key as it was and not the new one.
      queryClient.setQueriesData<KeyList>(
        { queryKey: queryKeys.keys },
        (list) => list && withReissued(list, result)
      )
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
      // Someone else was first: the key this refusal is about may not be in the list yet.
      if (caught instanceof ApiError && SCOPE_REFUSALS.includes(caught.code))
        void queryClient.invalidateQueries({ queryKey: queryKeys.keys })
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
                {blockedAt !== null && (
                  <span className="mt-1 block text-foreground">
                    기존 키는 {formatTimestamp(blockedAt)}에 막힙니다. 그 전에
                    새 키로 바꾸세요.
                  </span>
                )}
              </>
            ) : (
              <>
                <span className="font-mono">{target?.kid}</span> (
                {target?.owner} · {target?.team}) 키를 교체합니다.{" "}
                {keepOldKey
                  ? `기존 키는 ${REISSUE_GRACE_HOURS}시간 뒤에 차단됩니다. 만료가 먼저면 그때 차단됩니다.`
                  : "기존 키는 즉시 차단됩니다."}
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
                기본값: 기존 발급 기간 · 지금부터 적용
              </FieldDescription>
            </Field>
            <Field>
              <label className="flex min-h-6 items-center gap-2 text-sm pointer-coarse:min-h-11">
                <input
                  type="checkbox"
                  checked={keepOldKey}
                  aria-describedby="reissue-keep-old-note"
                  onChange={(event) => setKeepOldKey(event.target.checked)}
                  className="size-4 accent-primary outline-none focus-visible:ring-2 focus-visible:ring-ring"
                />
                기존 키를 {REISSUE_GRACE_HOURS}시간 더 유지
              </label>
              <FieldDescription id="reissue-keep-old-note">
                그동안 두 키가 모두 동작합니다.{" "}
                <strong className="font-semibold text-foreground">
                  키가 유출됐다면 고르지 마세요.
                </strong>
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
