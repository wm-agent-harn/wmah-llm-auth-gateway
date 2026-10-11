import { Field, FieldLabel } from "@/components/ui/field"
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"

const ANY = "__any__"

/** One of a fixed list of values, or — when `anyLabel` is given — none of them (""). */
export function ChoiceSelect({
  id,
  label,
  choices,
  value,
  onChange,
  anyLabel,
}: {
  id: string
  label: string
  choices: readonly string[]
  value: string
  onChange: (value: string) => void
  anyLabel?: string
}) {
  const items = [
    ...(anyLabel === undefined ? [] : [{ label: anyLabel, value: ANY }]),
    ...choices.map((choice) => ({ label: choice, value: choice })),
  ]
  return (
    <Field>
      <FieldLabel id={`${id}-label`}>{label}</FieldLabel>
      <Select
        items={items}
        value={value || ANY}
        onValueChange={(next) =>
          onChange(next === ANY || next === null ? "" : String(next))
        }
      >
        <SelectTrigger className="w-full" aria-labelledby={`${id}-label`}>
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectGroup>
            {items.map((item) => (
              <SelectItem key={item.value} value={item.value}>
                {item.label}
              </SelectItem>
            ))}
          </SelectGroup>
        </SelectContent>
      </Select>
    </Field>
  )
}
