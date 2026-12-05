import * as React from "react"
import { CheckIcon, CopyIcon, TriangleAlertIcon } from "lucide-react"

import { Alert, AlertDescription } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { toast } from "@/components/ui/toast"

/**
 * A raw key or a temporary password, shown once.
 *
 * The value is a prop of this component and lives only in the state of the dialog that
 * received it: not in the URL, storage or the query cache (it comes from a plain call, not
 * a cached query), and it is never logged. Closing that dialog, leaving the screen or
 * reloading the page drops it, and the backend keeps only a verifier — it cannot be shown
 * again.
 *
 * The copy button reads "복사됨" once the clipboard took the value (and a toast says so for
 * a screen reader); a refusal is written out instead. The warning sits under the value it
 * is about.
 */
export function OneTimeValue({
  label,
  value,
}: {
  label: string
  value: string
}) {
  const [copyError, setCopyError] = React.useState<string | null>(null)
  const [copied, setCopied] = React.useState(false)

  async function copy() {
    setCopyError(null)
    try {
      await navigator.clipboard.writeText(value)
      setCopied(true)
      toast.add({ title: "클립보드에 복사했습니다", type: "success" })
    } catch (caught) {
      setCopied(false)
      setCopyError(caught instanceof Error ? caught.message : String(caught))
    }
  }

  return (
    <div className="flex flex-col gap-3" data-testid="one-time">
      <code
        aria-label={label}
        data-testid="one-time-value"
        className="block max-h-48 overflow-auto rounded-lg border bg-muted p-3 font-mono text-sm wrap-anywhere whitespace-pre-wrap"
      >
        {value}
      </code>
      <Alert data-testid="one-time-warning">
        <TriangleAlertIcon />
        <AlertDescription>
          {label}은 지금 한 번만 표시됩니다. 이 창을 닫거나 화면을 벗어나면 다시
          볼 수 없습니다.
        </AlertDescription>
      </Alert>
      {copyError !== null && (
        <p role="alert" className="text-sm text-destructive">
          복사하지 못했습니다: {copyError}
        </p>
      )}
      <div className="flex justify-end">
        <Button variant="outline" onClick={copy}>
          {copied ? (
            <CheckIcon data-icon="inline-start" />
          ) : (
            <CopyIcon data-icon="inline-start" />
          )}
          {copied ? "복사됨" : "복사"}
        </Button>
      </div>
    </div>
  )
}
