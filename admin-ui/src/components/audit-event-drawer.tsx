import type * as React from "react"
import { FilterIcon } from "lucide-react"

import { CopyButton } from "@/components/copy-button"
import {
  Sheet,
  SheetBody,
  SheetCloseButton,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import type { AuditFilters } from "@/lib/api"
import type { AuditEvent } from "@/lib/api-types"
import { eventFields } from "@/lib/audit"
import { formatTimestamp } from "@/lib/format"
import { EVENT_KIND_LABELS, labelOf } from "@/lib/labels"

/** One audit event, opened from its row: every field under the backend's own name, a way
 * to search by kid, owner, team or actor id, and the event as JSON. */
export function AuditEventDrawer({
  open,
  event,
  finalFocus,
  onFilter,
  onClose,
  onClosed,
}: {
  open: boolean
  event: AuditEvent | null
  finalFocus: React.ComponentProps<typeof SheetContent>["finalFocus"]
  onFilter: (name: keyof AuditFilters, value: string) => void
  onClose: () => void
  onClosed: () => void
}) {
  return (
    <Sheet
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose()
      }}
      onOpenChangeComplete={(next) => {
        if (!next) onClosed()
      }}
    >
      <SheetContent data-testid="audit-drawer" finalFocus={finalFocus}>
        {event !== null && (
          <>
            <SheetHeader>
              <div className="flex min-w-0 flex-1 flex-col gap-1">
                <SheetDescription>감사 이벤트</SheetDescription>
                <SheetTitle>
                  {labelOf(EVENT_KIND_LABELS, event.event_kind)}
                </SheetTitle>
                <p className="text-xs text-muted-foreground tabular-nums">
                  {formatTimestamp(event.occurred_at)}
                </p>
              </div>
              <SheetCloseButton />
            </SheetHeader>
            <SheetBody>
              <dl className="grid grid-cols-[minmax(0,9rem)_minmax(0,1fr)] gap-x-3 gap-y-2 text-xs">
                {eventFields(event).map(({ name, value, filter }) => (
                  <div key={name} className="contents">
                    <dt className="font-mono wrap-anywhere text-muted-foreground">
                      {name}
                    </dt>
                    <dd className="flex flex-col items-start gap-1">
                      <span className="font-mono wrap-anywhere">
                        {value ?? "—"}
                      </span>
                      {filter !== undefined && value !== null && (
                        <button
                          type="button"
                          onClick={() => onFilter(filter, value)}
                          className="inline-flex min-h-6 items-center gap-1 rounded-sm text-primary underline-offset-4 outline-none hover:underline focus-visible:ring-3 focus-visible:ring-ring/50"
                        >
                          <FilterIcon aria-hidden="true" className="size-3" />
                          <span className="sr-only">{name} </span>이 값으로
                          거르기
                        </button>
                      )}
                    </dd>
                  </div>
                ))}
              </dl>
            </SheetBody>
            <SheetFooter>
              <CopyButton
                value={JSON.stringify(event, null, 2)}
                label="JSON 복사"
              />
            </SheetFooter>
          </>
        )}
      </SheetContent>
    </Sheet>
  )
}
