import * as React from "react"

import { Field, FieldLabel } from "@/components/ui/field"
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
// The chosen one stands on the track's SegmentThumb.
export const SEGMENT_TRACK =
  "relative inline-flex max-w-full flex-wrap gap-0.5 rounded-md border border-input bg-card p-0.5"
export const SEGMENT =
  "relative h-[1.875rem] rounded-sm px-3 text-[0.8rem] whitespace-nowrap text-muted-foreground transition-[color,scale] duration-(--motion-fast) ease-(--motion-ease-standard) active:scale-[0.96] motion-reduce:active:scale-100 pointer-coarse:h-10"

/** The fill behind a track's chosen segment, which slides to the next one chosen. It stands
 * before the segments, so they are drawn over it; the chosen one is marked `data-chosen`. Only
 * a choice slides it: it is there from the first paint, and follows at once when the track's
 * size changes (a font arriving, a line wrapping). */
export function SegmentThumb({ chosen }: { chosen: React.Key | null }) {
  const ref = React.useRef<HTMLSpanElement>(null)
  const shown = React.useRef(false)
  React.useLayoutEffect(() => {
    const thumb = ref.current
    const track = thumb?.parentElement
    if (!thumb || !track) return
    let placed = ""
    const place = (slide: boolean) => {
      const segment = track.querySelector<HTMLElement>("[data-chosen]")
      if (segment === null) return
      const { offsetWidth, offsetHeight, offsetLeft, offsetTop } = segment
      const box = [offsetWidth, offsetHeight, offsetLeft, offsetTop].join()
      // The observer reports once on its own; a slide under way is left to finish.
      if (box === placed) return
      placed = box
      if (!slide) thumb.style.transition = "none"
      thumb.style.width = `${offsetWidth}px`
      thumb.style.height = `${offsetHeight}px`
      thumb.style.translate = `${offsetLeft}px ${offsetTop}px`
      if (!slide) {
        // Read, so the browser takes this place before transitions are back on.
        void thumb.offsetWidth
        thumb.style.transition = ""
      }
    }
    place(shown.current)
    shown.current = true
    const observer = new ResizeObserver(() => place(false))
    observer.observe(track)
    return () => observer.disconnect()
  }, [chosen])
  return (
    <span
      ref={ref}
      aria-hidden="true"
      data-slot="segment-thumb"
      className="absolute top-0 left-0 rounded-sm bg-accent transition-[translate,width] duration-(--motion-moderate) ease-(--motion-ease-standard) motion-reduce:transition-none"
    />
  )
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
      data-chosen={pressed || undefined}
      onClick={onClick}
      className={cn(
        SEGMENT,
        "outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring aria-pressed:font-medium aria-pressed:text-accent-foreground"
      )}
    >
      {children}
    </button>
  )
}

/** The period every audit and usage query is bounded by. Both ends are required: the
 * backend's indexes serve a search by period, and nothing else bounds it. A preset fills
 * it, and the screen reads it at once; "직접 지정" shows the two ends to type, which are read
 * when the form is submitted. Both are read in the browser's time zone, which is named here
 * rather than assumed.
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
        <SegmentThumb chosen={preset} />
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
      <p className="text-[0.8rem] text-muted-foreground">
        {preset === null
          ? `${timeZoneLabel(new Date())} 기준`
          : periodLabel(period)}
      </p>
      {preset === null && (
        // A row of its own, with room at its end for a submit button.
        <div className="flex grow basis-176 appear flex-col gap-2">
          <div className="grid gap-4 md:grid-cols-2">
            <Field>
              <FieldLabel htmlFor={`${idPrefix}-since`}>시작</FieldLabel>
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
              <FieldLabel htmlFor={`${idPrefix}-until`}>종료</FieldLabel>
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
