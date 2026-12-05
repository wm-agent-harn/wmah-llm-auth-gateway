import type * as React from "react"
import {
  ArrowLeftRightIcon,
  BanIcon,
  CircleCheckIcon,
  ClockIcon,
  TriangleAlertIcon,
  type LucideIcon,
} from "lucide-react"

import type { Key } from "@/lib/api-types"
import { keyDisplayStatus, type KeyDisplayStatus } from "@/lib/keys"
import { KEY_STATUS_LABELS } from "@/lib/labels"
import { cn } from "@/lib/utils"

type Tone = "ok" | "warn" | "off"

const TONE_CLASS: Record<Tone, string> = {
  ok: "border-status-ok/35 bg-status-ok/8 text-status-ok",
  warn: "border-status-warn/40 bg-status-warn/10 text-status-warn",
  off: "border-border bg-muted text-status-off",
}

// Icon, words and colour together — colour alone never carries the status. No status is
// red: red belongs to destructive buttons.
const DISPLAY: Record<
  KeyDisplayStatus,
  { label: string; icon: LucideIcon; tone: Tone }
> = {
  active: {
    label: KEY_STATUS_LABELS.active,
    icon: CircleCheckIcon,
    tone: "ok",
  },
  expiring: { label: "만료 임박", icon: TriangleAlertIcon, tone: "warn" },
  superseded: {
    label: KEY_STATUS_LABELS.superseded,
    icon: ArrowLeftRightIcon,
    tone: "off",
  },
  revoked: { label: KEY_STATUS_LABELS.revoked, icon: BanIcon, tone: "off" },
  expired: { label: KEY_STATUS_LABELS.expired, icon: ClockIcon, tone: "off" },
}

export function StatusPill({
  tone,
  icon: Icon,
  children,
  className,
  ...props
}: React.ComponentProps<"span"> & { tone: Tone; icon: LucideIcon }) {
  return (
    <span
      className={cn(
        "inline-flex h-6 shrink-0 items-center gap-1 rounded-full border pr-2 pl-1.5 text-xs font-medium whitespace-nowrap",
        TONE_CLASS[tone],
        className
      )}
      {...props}
    >
      <Icon aria-hidden="true" className="size-3.5" />
      {children}
    </span>
  )
}

export function StatusBadge({
  item,
}: {
  item: Pick<Key, "status" | "remaining_days">
}) {
  const status = keyDisplayStatus(item)
  const { label, icon, tone } = DISPLAY[status]
  return (
    <StatusPill
      tone={tone}
      icon={icon}
      data-status-badge={status}
      data-testid={status === "expiring" ? "expiring-badge" : undefined}
    >
      {label}
    </StatusPill>
  )
}
