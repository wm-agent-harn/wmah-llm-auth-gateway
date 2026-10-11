import { Button } from "@/components/ui/button"
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import type { Period } from "@/lib/api"
import { PERIOD_PRESETS_HOURS } from "@/lib/constants"
import { lastHours } from "@/lib/format"

function presetLabel(hours: number): string {
  return hours % 24 === 0 ? `최근 ${hours / 24}일` : `최근 ${hours}시간`
}

export function isPeriodComplete(period: Period): boolean {
  return period.since !== "" && period.until !== ""
}

/** The period every audit and usage query is bounded by. Both ends are required: the
 * backend's indexes serve a search by period, and nothing else bounds it. */
export function PeriodFields({
  idPrefix,
  period,
  onChange,
}: {
  idPrefix: string
  period: Period
  onChange: (period: Period) => void
}) {
  return (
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
              onChange({ ...period, since: event.target.value })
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
              onChange({ ...period, until: event.target.value })
            }
          />
        </Field>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {PERIOD_PRESETS_HOURS.map((hours) => (
          <Button
            key={hours}
            type="button"
            size="xs"
            variant="outline"
            onClick={() => onChange(lastHours(hours, new Date()))}
          >
            {presetLabel(hours)}
          </Button>
        ))}
        <FieldDescription>
          기간은 필수입니다. 브라우저 시간대로 입력합니다.
        </FieldDescription>
      </div>
    </div>
  )
}
