import type * as React from "react"

import { Field, FieldDescription, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { EMPTY_PERIOD, type Period } from "@/lib/api"
import { PERIOD_PRESETS_HOURS } from "@/lib/constants"
import { formatTimestamp, lastHours } from "@/lib/format"
import { presetLabel, timeZoneLabel } from "@/lib/period"

export function isPeriodComplete(period: Period): boolean {
  return period.since !== "" && period.until !== ""
}

/** A period and the preset it was filled from; `preset` null is a range typed by hand. */
export type PeriodChoice = { period: Period; preset: number | null }

export const EMPTY_PERIOD_CHOICE: PeriodChoice = {
  period: EMPTY_PERIOD,
  preset: null,
}

function Segment({
  pressed,
  onClick,
  children,
}: {
  pressed: boolean
  onClick: () => void
  children: React.ReactNode
}) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      onClick={onClick}
      className="h-8 rounded-md px-3 text-sm whitespace-nowrap text-muted-foreground outline-none hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50 aria-pressed:bg-muted aria-pressed:font-semibold aria-pressed:text-foreground pointer-coarse:h-10"
    >
      {children}
    </button>
  )
}

/** The period every audit and usage query is bounded by. Both ends are required: the
 * backend's indexes serve a search by period, and nothing else bounds it. A preset fills
 * it; "직접 지정" shows the two ends to type. Both are read in the browser's time zone,
 * which is named here rather than assumed. */
export function PeriodPicker({
  idPrefix,
  value,
  onChange,
}: {
  idPrefix: string
  value: PeriodChoice
  onChange: (value: PeriodChoice) => void
}) {
  const { period, preset } = value
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <div
          role="group"
          aria-label="기간"
          className="inline-flex max-w-full flex-wrap gap-0.5 rounded-lg border bg-background p-0.5"
        >
          {PERIOD_PRESETS_HOURS.map((hours) => (
            <Segment
              key={hours}
              pressed={preset === hours}
              onClick={() =>
                onChange({
                  period: lastHours(hours, new Date()),
                  preset: hours,
                })
              }
            >
              {presetLabel(hours)}
            </Segment>
          ))}
          <Segment
            pressed={preset === null}
            onClick={() => onChange({ period, preset: null })}
          >
            직접 지정
          </Segment>
        </div>
        <p className="text-xs text-muted-foreground">
          {timeZoneLabel(new Date())} 기준
        </p>
      </div>
      {preset === null ? (
        <div className="flex flex-col gap-2">
          <div className="grid gap-4 md:grid-cols-2">
            <Field>
              <FieldLabel htmlFor={`${idPrefix}-since`}>
                since (이후, 포함)
              </FieldLabel>
              <Input
                id={`${idPrefix}-since`}
                type="datetime-local"
                required
                value={period.since}
                onChange={(event) =>
                  onChange({
                    period: { ...period, since: event.target.value },
                    preset: null,
                  })
                }
              />
            </Field>
            <Field>
              <FieldLabel htmlFor={`${idPrefix}-until`}>
                until (이전, 제외)
              </FieldLabel>
              <Input
                id={`${idPrefix}-until`}
                type="datetime-local"
                required
                value={period.until}
                onChange={(event) =>
                  onChange({
                    period: { ...period, until: event.target.value },
                    preset: null,
                  })
                }
              />
            </Field>
          </div>
          <FieldDescription>
            기간은 필수입니다. 시작과 끝을 모두 입력하거나 위에서 고르세요.
          </FieldDescription>
        </div>
      ) : (
        <p className="text-sm text-muted-foreground tabular-nums">
          {formatTimestamp(period.since)}부터 {formatTimestamp(period.until)}{" "}
          전까지
        </p>
      )}
    </div>
  )
}
