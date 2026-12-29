import * as React from "react"
import { PlusIcon, SaveIcon } from "lucide-react"

import { ErrorAlert } from "@/components/error-alert"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  Field,
  FieldDescription,
  FieldGroup,
  FieldLabel,
  FieldLegend,
  FieldSet,
} from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Spinner } from "@/components/ui/spinner"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { toast } from "@/components/ui/toast"
import type { Model, ModelPrice } from "@/lib/api-types"
import { formatTimestamp } from "@/lib/format"
import {
  definitionOf,
  editOf,
  emptyForm,
  formOf,
  priceOf,
  priceOn,
  pricePeriods,
  refusedFields,
  withPricePart,
  type ModelForm,
  type PricePeriod,
} from "@/lib/models"
import { useApi } from "@/session"

const AMOUNTS = [
  { name: "input_per_1m", label: "입력" },
  { name: "cached_input_per_1m", label: "캐시 입력" },
  { name: "cache_write_per_1m", label: "캐시 쓰기" },
  { name: "output_per_1m", label: "출력" },
] as const satisfies readonly { name: keyof ModelPrice; label: string }[]

const PERIOD_LABELS: Record<PricePeriod["when"], string> = {
  past: "지남",
  current: "현재",
  upcoming: "예정",
}

/**
 * Add a model, or edit `model` as it was when the form opened. The backend judges what was
 * typed; a refusal marks its fields and keeps everything as it is. The caller gives each opening
 * its own `key`, so a form never starts out with what an earlier one held, and shows what was
 * saved: closing does not wait for the list to be read again (#114).
 */
export function ModelDialog({
  open,
  model,
  providers,
  features,
  onSaved,
  onRefused,
  onClose,
}: {
  open: boolean
  model: Model | null
  providers: readonly string[]
  features: readonly string[]
  onSaved: (model: Model) => void
  onRefused: () => void
  onClose: () => void
}) {
  const api = useApi()
  const id = React.useId()
  const formRef = React.useRef<HTMLFormElement>(null)
  const [now] = React.useState(() => new Date())
  const [form, setForm] = React.useState<ModelForm>(() =>
    model === null ? emptyForm(providers) : formOf(model, features)
  )
  const [pending, setPending] = React.useState(false)
  const [error, setError] = React.useState<unknown>(null)
  const refused = refusedFields(error)
  const prices = model?.prices ?? []
  const price = priceOf(form, prices, now)

  // The form scrolls: focus brings the first refused field into view.
  React.useEffect(() => {
    formRef.current
      ?.querySelector<HTMLElement>("[aria-invalid='true']")
      ?.focus()
  }, [error])

  function set(change: Partial<ModelForm>) {
    setForm((previous) => ({ ...previous, ...change }))
  }

  function setPrice(part: keyof ModelPrice, value: string) {
    setForm((previous) => withPricePart(previous, part, value, prices, now))
  }

  function handleOpenChange(next: boolean) {
    if (next || pending) return
    onClose()
  }

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setPending(true)
    setError(null)
    try {
      const saved =
        model === null
          ? await api.addModel(definitionOf(form, prices, now))
          : await api.editModel(editOf(form, model, now))
      toast.add({
        title: `${saved.name} ${model === null ? "추가됨" : "저장됨"}`,
        type: "success",
      })
      onSaved(saved)
      onClose()
    } catch (caught) {
      setError(caught)
      onRefused()
    } finally {
      setPending(false)
    }
  }

  const invalid = (name: string) => refused.has(name) || undefined
  // A model may stay with a provider that is gone, but none can be moved to one. The one chosen
  // here stays in the list too, or the select would show another than the form sends.
  const gone = [...new Set([model?.provider ?? "", form.provider])].filter(
    (name) => name !== "" && !providers.includes(name)
  )
  const starts = price.effective_from
  const known = prices.some(({ effective_from }) => effective_from === starts)
  // The one amount that may be left out: a new price, which starts out blank, would lose it
  // unnoticed.
  const cacheWriteThen = price.cache_write_per_1m?.trim()
    ? undefined
    : priceOn(prices, starts)?.cache_write_per_1m
  let priceTitle = "새 가격 (선택)"
  if (form.correct_price && known) priceTitle = "바로잡을 가격"
  else if (prices.length === 0) priceTitle = "가격 (선택)"
  return (
    <Dialog open={open} onOpenChange={handleOpenChange} disablePointerDismissal>
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] flex-col sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>
            {model === null ? "모델 추가" : "모델 수정"}
          </DialogTitle>
          <DialogDescription>
            {model === null ? (
              "저장하면 재시작 없이 바로 호출할 수 있습니다."
            ) : (
              <span className="font-mono wrap-anywhere">{model.name}</span>
            )}
          </DialogDescription>
        </DialogHeader>
        {error !== null && <ErrorAlert error={error} />}
        <form
          ref={formRef}
          onSubmit={submit}
          className="flex min-h-0 flex-col gap-4"
        >
          {/* Room on every side for the focus rings a scroll area would cut off. */}
          <FieldGroup className="-mx-4 -my-1 min-h-0 w-auto overflow-y-auto px-4 py-1">
            <div className="grid gap-5 sm:grid-cols-2">
              {model === null && (
                <Field>
                  <FieldLabel htmlFor={`${id}-name`}>이름</FieldLabel>
                  <Input
                    id={`${id}-name`}
                    value={form.name}
                    required
                    autoComplete="off"
                    autoCapitalize="none"
                    spellCheck={false}
                    aria-invalid={invalid("name")}
                    aria-describedby={`${id}-name-note`}
                    onChange={(event) => set({ name: event.target.value })}
                  />
                  <FieldDescription id={`${id}-name-note`}>
                    호출할 때 쓰는 이름 · 공백 없는 영문, 숫자, 기호 · 나중에
                    바꿀 수 없음
                  </FieldDescription>
                </Field>
              )}
              <Field>
                <FieldLabel htmlFor={`${id}-provider`}>Provider</FieldLabel>
                <select
                  id={`${id}-provider`}
                  value={form.provider}
                  required
                  aria-invalid={invalid("provider")}
                  onChange={(event) => set({ provider: event.target.value })}
                  className="h-9 w-full min-w-0 rounded-md border border-input bg-card px-2 text-base transition-colors outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring aria-invalid:border-destructive aria-invalid:ring-3 aria-invalid:ring-destructive/20 md:text-sm dark:aria-invalid:border-destructive/50 dark:aria-invalid:ring-destructive/40"
                >
                  {form.provider === "" && (
                    <option value="" disabled>
                      선택
                    </option>
                  )}
                  {[...gone, ...providers].map((name) => (
                    <option key={name} value={name}>
                      {gone.includes(name) ? `${name} (연결 안 됨)` : name}
                    </option>
                  ))}
                </select>
              </Field>
              <Field>
                <FieldLabel htmlFor={`${id}-provider-model`}>
                  Provider 쪽 이름
                </FieldLabel>
                <Input
                  id={`${id}-provider-model`}
                  value={form.provider_model}
                  required
                  autoComplete="off"
                  autoCapitalize="none"
                  spellCheck={false}
                  aria-invalid={invalid("provider_model")}
                  aria-describedby={`${id}-provider-model-note`}
                  onChange={(event) =>
                    set({ provider_model: event.target.value })
                  }
                />
                <FieldDescription id={`${id}-provider-model-note`}>
                  Azure는 deployment 이름
                </FieldDescription>
              </Field>
              <Field>
                <FieldLabel htmlFor={`${id}-max-output`}>
                  최대 출력 토큰 (선택)
                </FieldLabel>
                <Input
                  id={`${id}-max-output`}
                  value={form.max_output_tokens}
                  inputMode="numeric"
                  autoComplete="off"
                  aria-invalid={invalid("max_output_tokens")}
                  aria-describedby={`${id}-max-output-note`}
                  onChange={(event) =>
                    set({ max_output_tokens: event.target.value })
                  }
                />
                <FieldDescription id={`${id}-max-output-note`}>
                  호출자에게 알려 주는 값. Claude 모델은 요청에 최대 출력이
                  없으면 이 값(21,333까지)을 보냄
                </FieldDescription>
              </Field>
            </div>
            <FieldSet className="gap-2">
              <FieldLegend variant="label">기능 (선택)</FieldLegend>
              <div className="flex flex-wrap gap-x-5 gap-y-1">
                {features.map((feature) => (
                  <label
                    key={feature}
                    className="flex min-h-6 items-center gap-2 font-mono text-[0.8rem] pointer-coarse:min-h-11"
                  >
                    <input
                      type="checkbox"
                      checked={form.features.includes(feature)}
                      onChange={(event) =>
                        set({
                          features: event.target.checked
                            ? [...form.features, feature]
                            : form.features.filter((name) => name !== feature),
                        })
                      }
                      className="size-4 accent-primary outline-none focus-visible:ring-2 focus-visible:ring-ring"
                    />
                    {feature}
                  </label>
                ))}
              </div>
            </FieldSet>
            {prices.length > 0 && <PriceHistory prices={prices} now={now} />}
            <FieldSet className="gap-3" aria-describedby={`${id}-price-note`}>
              <FieldLegend variant="label">{priceTitle}</FieldLegend>
              <FieldDescription id={`${id}-price-note`}>
                100만 토큰당 금액 · 하나라도 바꾸면 저장
              </FieldDescription>
              <div className="grid gap-4 sm:grid-cols-4">
                {AMOUNTS.map(({ name, label }) => (
                  <Field key={name}>
                    <FieldLabel htmlFor={`${id}-${name}`}>
                      {label}
                      {name === "cache_write_per_1m" && " (선택)"}
                    </FieldLabel>
                    <Input
                      id={`${id}-${name}`}
                      value={price[name] ?? ""}
                      inputMode="decimal"
                      autoComplete="off"
                      aria-invalid={invalid(`price.${name}`)}
                      aria-describedby={
                        name === "cache_write_per_1m"
                          ? `${id}-cache-write-note`
                          : undefined
                      }
                      onChange={(event) => setPrice(name, event.target.value)}
                    />
                  </Field>
                ))}
                <FieldDescription
                  id={`${id}-cache-write-note`}
                  className="sm:col-span-full"
                >
                  캐시 쓰기를 따로 과금하지 않는 모델은 입력과 같은 값 · 비우면
                  캐시에 쓴 요청은 「단가 없음」
                  {cacheWriteThen !== undefined &&
                    ` (그날 단가 ${cacheWriteThen})`}
                </FieldDescription>
                <Field>
                  <FieldLabel htmlFor={`${id}-currency`}>통화</FieldLabel>
                  <Input
                    id={`${id}-currency`}
                    value={price.currency}
                    autoComplete="off"
                    autoCapitalize="characters"
                    spellCheck={false}
                    aria-invalid={invalid("price.currency")}
                    onChange={(event) =>
                      setPrice("currency", event.target.value)
                    }
                  />
                </Field>
                <Field className="sm:col-span-3">
                  <FieldLabel htmlFor={`${id}-from`}>
                    적용 시작일 (UTC)
                  </FieldLabel>
                  <Input
                    id={`${id}-from`}
                    type="date"
                    value={starts}
                    aria-invalid={invalid("price.effective_from")}
                    aria-describedby={`${id}-from-note`}
                    onChange={(event) =>
                      setPrice("effective_from", event.target.value)
                    }
                  />
                  <FieldDescription
                    id={`${id}-from-note`}
                    className="tabular-nums"
                  >
                    {starts === ""
                      ? "날짜를 고르세요."
                      : `현지 시각 ${formatTimestamp(`${starts}T00:00:00Z`)}부터`}
                    {form.correct_price &&
                      !known &&
                      starts !== "" &&
                      " · 이날 시작한 가격이 없어 새 가격으로 추가됨"}
                  </FieldDescription>
                </Field>
              </div>
              {prices.length > 0 && (
                <label className="flex min-h-6 items-center gap-2 text-sm pointer-coarse:min-h-11">
                  <input
                    type="checkbox"
                    checked={form.correct_price}
                    onChange={(event) =>
                      set({ correct_price: event.target.checked })
                    }
                    className="size-4 accent-primary outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  />
                  이미 적용된 가격 바로잡기
                </label>
              )}
            </FieldSet>
          </FieldGroup>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              onClick={() => handleOpenChange(false)}
              disabled={pending}
            >
              취소
            </Button>
            <Button type="submit" disabled={pending}>
              {pending ? (
                <Spinner data-icon="inline-start" />
              ) : model === null ? (
                <PlusIcon data-icon="inline-start" />
              ) : (
                <SaveIcon data-icon="inline-start" />
              )}
              {model === null ? "추가" : "저장"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

/** Every price the model has had or will have, with the days it applies to. */
function PriceHistory({
  prices,
  now,
}: {
  prices: readonly ModelPrice[]
  now: Date
}) {
  return (
    <div className="flex flex-col gap-2">
      <h3 className="text-sm font-medium">가격 이력</h3>
      <div className="card-surface">
        <Table scrollLabel="가격 이력 표">
          <TableHeader>
            <TableRow>
              <TableHead>기간 (UTC)</TableHead>
              <TableHead>상태</TableHead>
              {AMOUNTS.map(({ name, label }) => (
                <TableHead key={name} className="text-right">
                  {label}
                </TableHead>
              ))}
              <TableHead>통화</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {pricePeriods(prices, now).map((period) => (
              <TableRow
                key={period.effective_from}
                data-effective-from={period.effective_from}
              >
                <TableCell className="tabular-nums">
                  {period.effective_from} ~ {period.last_day}
                </TableCell>
                <TableCell>{PERIOD_LABELS[period.when]}</TableCell>
                {AMOUNTS.map(({ name }) => (
                  <TableCell key={name} className="text-right tabular-nums">
                    {period[name] ?? "—"}
                  </TableCell>
                ))}
                <TableCell>{period.currency}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </div>
  )
}
