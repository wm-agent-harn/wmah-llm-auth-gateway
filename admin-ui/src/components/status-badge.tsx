import type * as React from "react"
import {
  ArrowLeftRightIcon,
  BanIcon,
  CircleCheckIcon,
  CirclePauseIcon,
  ClockIcon,
  TriangleAlertIcon,
  UnplugIcon,
  type LucideIcon,
} from "lucide-react"

import type { Key, Model } from "@/lib/api-types"
import { keyDisplayStatus, type KeyDisplayStatus } from "@/lib/keys"
import { KEY_STATUS_LABELS } from "@/lib/labels"
import { modelStatus, type ModelStatus } from "@/lib/models"
import { cn } from "@/lib/utils"

type Tone = "ok" | "warn" | "off"

const TONE_CLASS: Record<Tone, string> = {
  ok: "text-status-ok",
  warn: "text-status-warn",
  off: "text-status-off",
}

// Icon, words and colour together — colour alone never carries the status. No status is
// red: red belongs to destructive buttons.
type Display = { label: string; icon: LucideIcon; tone: Tone }

const DISPLAY: Record<KeyDisplayStatus, Display> = {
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

const MODEL_DISPLAY: Record<ModelStatus, Display> = {
  served: { label: "제공 중", icon: CircleCheckIcon, tone: "ok" },
  stopped: { label: "중지", icon: CirclePauseIcon, tone: "off" },
  disconnected: {
    label: "Provider 연결 안 됨",
    icon: UnplugIcon,
    tone: "warn",
  },
}

export function StatusLabel({
  tone,
  icon: Icon,
  children,
  className,
  ...props
}: React.ComponentProps<"span"> & { tone: Tone; icon: LucideIcon }) {
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center gap-1.5 align-middle text-[0.8rem] font-medium whitespace-nowrap",
        TONE_CLASS[tone],
        className
      )}
      {...props}
    >
      <Icon aria-hidden="true" className="size-4" />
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
    <StatusLabel
      tone={tone}
      icon={icon}
      data-status-badge={status}
      data-testid={status === "expiring" ? "expiring-badge" : undefined}
    >
      {label}
    </StatusLabel>
  )
}

export function ModelStatusBadge({
  model,
}: {
  model: Pick<Model, "offered" | "served">
}) {
  const status = modelStatus(model)
  const { label, icon, tone } = MODEL_DISPLAY[status]
  return (
    <StatusLabel tone={tone} icon={icon} data-status-badge={status}>
      {label}
    </StatusLabel>
  )
}
