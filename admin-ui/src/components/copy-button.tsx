import * as React from "react"
import { CopyIcon } from "lucide-react"

import { Button } from "@/components/ui/button"
import { toast } from "@/components/ui/toast"

/** Copies a value that is already on screen (a kid, an audit event) — never a one-time
 * value, which has its own copy in OneTimeValue. */
export function CopyButton({ value, label }: { value: string; label: string }) {
  const [copyError, setCopyError] = React.useState<string | null>(null)

  async function copy() {
    setCopyError(null)
    try {
      await navigator.clipboard.writeText(value)
      toast.add({ title: "클립보드에 복사했습니다", type: "success" })
    } catch (caught) {
      setCopyError(caught instanceof Error ? caught.message : String(caught))
    }
  }

  return (
    <>
      <Button variant="outline" size="sm" onClick={copy}>
        <CopyIcon data-icon="inline-start" />
        {label}
      </Button>
      {copyError !== null && (
        <p role="alert" className="basis-full text-xs text-destructive">
          복사하지 못했습니다: {copyError}
        </p>
      )}
    </>
  )
}
