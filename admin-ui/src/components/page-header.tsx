import type * as React from "react"
import { DownloadIcon, RefreshCwIcon } from "lucide-react"

import { Button, buttonVariants } from "@/components/ui/button"
import { Spinner } from "@/components/ui/spinner"
import { cn } from "@/lib/utils"

export function PageHeader({
  title,
  description,
  children,
}: {
  title: React.ReactNode
  description?: React.ReactNode
  children?: React.ReactNode
}) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="flex min-w-0 flex-col gap-1">
        <h1 className="text-[1.375rem] leading-[1.875rem] font-semibold">
          {title}
        </h1>
        {description && (
          <p className="text-sm text-muted-foreground">{description}</p>
        )}
      </div>
      {children && (
        <div className="flex flex-wrap items-center gap-2">{children}</div>
      )}
    </div>
  )
}

/** The only way a screen re-reads: an explicit press. */
export function RefreshButton({
  onRefresh,
  fetching,
}: {
  onRefresh: () => void
  fetching: boolean
}) {
  return (
    <Button variant="outline" onClick={onRefresh} disabled={fetching}>
      {fetching ? (
        <Spinner data-icon="inline-start" />
      ) : (
        <RefreshCwIcon data-icon="inline-start" />
      )}
      새로고침
    </Button>
  )
}

/**
 * Downloads what the screen shows — the search as it was last run, every row of it, not the
 * fields as they are being edited — as a CSV file (#95). A plain link, not a fetch: the browser
 * streams a long export to disk as it arrives instead of holding it in memory, and names the
 * file from the server's answer. A failure shows as a failed download in the browser.
 */
export function ExportLink({ href }: { href: string }) {
  return (
    <a
      href={href}
      download
      // Merged as Button merges its own: the outline's border colour over the base's
      // transparent one.
      className={cn(buttonVariants({ variant: "outline" }))}
    >
      <DownloadIcon data-icon="inline-start" />
      CSV 내보내기
    </a>
  )
}
