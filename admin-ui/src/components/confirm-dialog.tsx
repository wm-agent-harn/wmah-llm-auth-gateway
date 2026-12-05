import * as React from "react"

import { ErrorAlert } from "@/components/error-alert"
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Spinner } from "@/components/ui/spinner"

/**
 * The confirmation every revoke, delete and offboard goes through. Both buttons say what
 * they lead to: `confirmLabel` names the outcome ("키 폐기"), and the other keeps things as
 * they are ("유지"). `onConfirm` runs the request; the dialog closes only when it succeeds,
 * and shows the refusal otherwise — a CSRF refusal included, so the operator can retry with
 * the token the session re-read.
 *
 * `confirmText`, for the rare and severe action only (an offboarding), keeps the confirm
 * button disabled until exactly that text is typed. What was typed survives a refusal, so
 * the retry is one press; closing the dialog clears it.
 */
export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel,
  confirmText,
  finalFocus,
  onConfirm,
  onClose,
}: {
  open: boolean
  title: string
  description: React.ReactNode
  confirmLabel: string
  confirmText?: string
  // Where focus goes when the dialog closes, when the control that opened it may be gone.
  finalFocus?: React.ComponentProps<typeof AlertDialogContent>["finalFocus"]
  onConfirm: () => Promise<void>
  onClose: () => void
}) {
  const inputId = React.useId()
  const [pending, setPending] = React.useState(false)
  const [error, setError] = React.useState<unknown>(null)
  const [typed, setTyped] = React.useState("")
  const confirmed = confirmText === undefined || typed === confirmText

  function handleOpenChange(next: boolean) {
    if (next || pending) return
    setError(null)
    setTyped("")
    onClose()
  }

  async function confirm() {
    if (!confirmed) return
    setPending(true)
    setError(null)
    try {
      await onConfirm()
      setPending(false)
      setTyped("")
      onClose()
    } catch (caught) {
      setError(caught)
      setPending(false)
    }
  }

  return (
    <AlertDialog open={open} onOpenChange={handleOpenChange}>
      <AlertDialogContent finalFocus={finalFocus}>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription render={<div />}>
            {description}
          </AlertDialogDescription>
        </AlertDialogHeader>
        {confirmText !== undefined && (
          <div className="flex flex-col gap-2">
            <Label htmlFor={inputId} className="leading-snug font-normal">
              <span>
                계속하려면{" "}
                <span className="font-mono font-medium wrap-anywhere">
                  {confirmText}
                </span>{" "}
                를 입력하세요.
              </span>
            </Label>
            <Input
              id={inputId}
              value={typed}
              autoComplete="off"
              autoCapitalize="none"
              spellCheck={false}
              disabled={pending}
              onChange={(event) => setTyped(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") void confirm()
              }}
            />
          </div>
        )}
        {error !== null && <ErrorAlert error={error} />}
        <AlertDialogFooter>
          <AlertDialogCancel disabled={pending}>유지</AlertDialogCancel>
          <Button
            variant="destructive"
            onClick={confirm}
            disabled={pending || !confirmed}
          >
            {pending && <Spinner data-icon="inline-start" />}
            {confirmLabel}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
