import type * as React from "react"

import { Field, FieldDescription, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import type { Period } from "@/lib/api"
import { PERIOD_PRESETS_HOURS } from "@/lib/constants"
import { lastHours } from "@/lib/format"
import { periodLabel, presetLabel, timeZoneLabel } from "@/lib/period"
import { cn } from "@/lib/utils"

export function isPeriodComplete(period: Period): boolean {
  return period.since !== "" && period.until !== ""
}

/** A period and the preset it was filled from; `preset` null is a range typed by hand. */
export type PeriodChoice = { period: Period; preset: number | null }

// A row of alternatives, one chosen: the track, and a choice in it. The period's are pressed
// buttons; a form's own choice is a radio with its label drawn the same (views/usage.tsx).
export const SEGMENT_TRACK =
  "inline-flex max-w-full flex-wrap gap-0.5 rounded-md border border-input bg-card p-0.5"
export const SEGMENT =
  "h-[1.875rem] rounded-sm px-3 text-[0.8rem] whitespace-nowrap text-muted-foreground pointer-coarse:h-10"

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
      className={cn(
        SEGMENT,
        "outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring aria-pressed:bg-accent aria-pressed:font-medium aria-pressed:text-accent-foreground"
      )}
    >
      {children}
    </button>
  )
}

/** The period every audit and usage query is bounded by. Both ends are required: the
 * backend's indexes serve a search by period, and nothing else bounds it. A preset fills
 * it; "직접 지정" shows the two ends to type. Both are read in the browser's time zone,
 * which is named here rather than assumed.
 *
 * Draws the parts of a wrapping row the screen lays out, so what else the screen asks by —
 * `children`, after the presets — and its submit button can share the line. */
export function PeriodPicker({
  idPrefix,
  value,
  onChange,
  children,
}: {
  idPrefix: string
  value: PeriodChoice
  onChange: (value: PeriodChoice) => void
  children?: React.ReactNode
}) {
  const { period, preset } = value
  return (
    <>
      <div role="group" aria-label="기간" className={SEGMENT_TRACK}>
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
      {children}
      <p className="text-[0.8rem] text-muted-foreground tabular-nums">
        {preset === null
          ? `${timeZoneLabel(new Date())} 기준`
          : periodLabel(period)}
      </p>
      {preset === null && (
        // A row of its own, with room at its end for a submit button.
        <div className="flex grow basis-176 flex-col gap-2">
          <FieldDescription>
            기간은 필수입니다. 시작과 끝을 모두 입력하거나 위에서 고르세요.
          </FieldDescription>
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
        </div>
      )}
    </>
  )
}
