import * as React from "react"
import { CheckIcon, PlusIcon, XIcon } from "lucide-react"

import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
  Popover,
  PopoverContent,
  PopoverTitle,
  PopoverTrigger,
} from "@/components/ui/popover"
import { cn } from "@/lib/utils"

export type FilterField<Name extends string> = {
  name: Name
  label: string
} & (
  | { kind: "text" }
  | {
      kind: "choice"
      choices: readonly string[]
      // How a raw value is shown; the raw value is shown beside it in the list.
      choiceLabel: (value: string) => string
    }
)

/**
 * The exact-match filters a list is searched by, as chips. A dashed "+ name" chip opens a
 * small popover to set the filter; a set filter is a solid chip that reopens the popover to
 * change it, with an × that removes it. Every change goes straight to `onChange`.
 */
export function FilterChips<Name extends string>({
  label,
  fields,
  values,
  onChange,
}: {
  label: string
  fields: readonly FilterField<Name>[]
  values: Record<Name, string>
  onChange: (name: Name, value: string) => void
}) {
  return (
    <div
      role="group"
      aria-label={label}
      className="flex flex-wrap items-center gap-2"
    >
      {fields.map((field) => (
        <FilterChip
          key={field.name}
          field={field}
          value={values[field.name]}
          onChange={(value) => onChange(field.name, value)}
        />
      ))}
    </div>
  )
}

function FilterChip<Name extends string>({
  field,
  value,
  onChange,
}: {
  field: FilterField<Name>
  value: string
  onChange: (value: string) => void
}) {
  const [open, setOpen] = React.useState(false)
  const triggerRef = React.useRef<HTMLButtonElement>(null)
  const applied = value !== ""
  const shown =
    applied && field.kind === "choice" ? field.choiceLabel(value) : value

  function apply(next: string) {
    onChange(next.trim())
    setOpen(false)
  }

  function remove() {
    onChange("")
    // The × goes away with the filter; the chip it belonged to keeps the focus.
    triggerRef.current?.focus()
  }

  return (
    <div
      data-filter={field.name}
      data-applied={applied || undefined}
      className={cn(
        "inline-flex min-h-8 max-w-full items-center rounded-full border text-sm",
        applied
          ? "border-input bg-card text-foreground"
          : "border-dashed border-input text-muted-foreground"
      )}
    >
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger
          ref={triggerRef}
          className="inline-flex min-h-8 max-w-full min-w-0 items-center gap-1 rounded-full px-3 transition-[color,scale] duration-(--motion-fast) ease-(--motion-ease-standard) outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring active:scale-[0.96] motion-reduce:active:scale-100"
        >
          {applied ? (
            <>
              <span className="shrink-0">{field.label}:</span>
              <span className="truncate font-medium">{shown}</span>
              <span className="sr-only"> 필터 바꾸기</span>
            </>
          ) : (
            <>
              <PlusIcon aria-hidden="true" className="size-3.5 shrink-0" />
              {field.label}
              <span className="sr-only"> 필터 추가</span>
            </>
          )}
        </PopoverTrigger>
        <PopoverContent>
          <PopoverTitle>{field.label} 필터</PopoverTitle>
          {field.kind === "choice" ? (
            <div className="flex flex-col gap-0.5">
              {field.choices.map((choice) => (
                <button
                  key={choice}
                  type="button"
                  aria-pressed={choice === value}
                  onClick={() => apply(choice)}
                  className="flex min-h-9 items-center gap-2 rounded-md px-2 text-left transition-[background-color,scale] duration-(--motion-fast) ease-(--motion-ease-standard) outline-none hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring active:scale-[0.98] aria-pressed:font-medium motion-reduce:active:scale-100"
                >
                  <CheckIcon
                    aria-hidden="true"
                    className={cn(
                      "size-4 shrink-0 text-link",
                      choice !== value && "invisible"
                    )}
                  />
                  <span className="flex-1">{field.choiceLabel(choice)}</span>
                  <span className="font-mono text-xs text-muted-foreground">
                    {choice}
                  </span>
                </button>
              ))}
            </div>
          ) : (
            <TextFilterForm label={field.label} value={value} onApply={apply} />
          )}
        </PopoverContent>
      </Popover>
      {applied && (
        <button
          type="button"
          aria-label={`${field.label} 필터 제거`}
          onClick={remove}
          className="mr-1 inline-flex size-6 shrink-0 items-center justify-center rounded-full transition-[background-color,scale] duration-(--motion-fast) ease-(--motion-ease-standard) outline-none hover:bg-secondary focus-visible:ring-2 focus-visible:ring-ring active:scale-[0.9] motion-reduce:active:scale-100"
        >
          <XIcon aria-hidden="true" className="size-3.5" />
        </button>
      )}
    </div>
  )
}

function TextFilterForm({
  label,
  value,
  onApply,
}: {
  label: string
  value: string
  onApply: (value: string) => void
}) {
  const id = React.useId()
  // Mounted with the popover, so every opening starts from the value in force.
  const [draft, setDraft] = React.useState(value)

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault()
        // The popover is portalled, but React still bubbles the submit to a form around
        // the chips (the audit search): applying a filter must not also submit that.
        event.stopPropagation()
        onApply(draft)
      }}
      className="flex flex-col gap-2"
    >
      <Label htmlFor={id}>{label}</Label>
      <Input
        id={id}
        value={draft}
        placeholder="정확히 일치하는 값"
        autoComplete="off"
        spellCheck={false}
        onChange={(event) => setDraft(event.target.value)}
      />
      <Button type="submit" size="sm" disabled={draft.trim() === ""}>
        적용
      </Button>
    </form>
  )
}
