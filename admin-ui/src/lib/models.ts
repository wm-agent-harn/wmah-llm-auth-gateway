// What the models screen derives from the table it loaded, and the bodies its form sends. The
// rules for a definition are the backend's (model_table.py): the form sends what was typed, and
// the answer says what is wrong with it.

import { ApiError, validationProblems } from "@/lib/api"
import type {
  Model,
  ModelDefinition,
  ModelEdit,
  ModelList,
  ModelPrice,
} from "@/lib/api-types"
import { DEFAULT_CURRENCY } from "@/lib/constants"

const MS_PER_DAY = 86_400_000

/** Whether callers can use a model, and if not, why. */
export type ModelStatus = "served" | "stopped" | "disconnected"

export function modelStatus(
  model: Pick<Model, "offered" | "served">
): ModelStatus {
  if (!model.offered) return "stopped"
  return model.served ? "served" : "disconnected"
}

/** The list with `model` as a write returned it, in its place by name. */
export function withModel(list: ModelList, model: Model): ModelList {
  const others = list.models.filter(({ name }) => name !== model.name)
  const after = others.findIndex(({ name }) => name > model.name)
  const place = after === -1 ? others.length : after
  return { ...list, models: others.toSpliced(place, 0, model) }
}

// --- prices ---------------------------------------------------------------------------------

/** A day as the table writes it: prices start at 00:00 UTC. */
function utcDay(instant: Date): string {
  return instant.toISOString().slice(0, 10)
}

export type PricePeriod = ModelPrice & {
  // The last day the price applies to, or null while no later price is set.
  last_day: string | null
  when: "past" | "current" | "upcoming"
}

/** Each price with the days it applies to, oldest first as the table keeps them. */
export function pricePeriods(
  prices: readonly ModelPrice[],
  now: Date
): PricePeriod[] {
  const today = utcDay(now)
  return prices.map((price, index) => {
    const next = prices.at(index + 1)
    const lastDay =
      next === undefined
        ? null
        : utcDay(new Date(Date.parse(next.effective_from) - MS_PER_DAY))
    const when =
      price.effective_from > today
        ? "upcoming"
        : lastDay !== null && lastDay < today
          ? "past"
          : "current"
    return { ...price, last_day: lastDay, when }
  })
}

/** The price that applies on `day`, or none when none has started by then. */
export function priceOn(
  prices: readonly ModelPrice[],
  day: string
): ModelPrice | undefined {
  return prices.findLast(({ effective_from }) => effective_from <= day)
}

// --- the form -------------------------------------------------------------------------------

// Every field as it is typed. Of the price only the parts that were: `priceOf` lays them over the
// price they are about, which the day and the correction decide.
export type ModelForm = {
  name: string
  provider: string
  provider_model: string
  max_output_tokens: string
  features: string[]
  // Whether the model says what it supports. "None of them" is then sent as well: callers see it
  // apart from "not stated".
  features_stated: boolean
  price: Partial<ModelPrice>
  correct_price: boolean
}

export function emptyForm(providers: readonly string[]): ModelForm {
  return {
    name: "",
    provider: providers.length === 1 ? providers[0] : "",
    provider_model: "",
    max_output_tokens: "",
    features: [],
    features_stated: false,
    price: {},
    correct_price: false,
  }
}

/** The form an edit starts from: the model as it is, and no price. A feature outside `features`
 * was stored by a newer version; the form cannot offer it, and the backend keeps it. */
export function formOf(model: Model, features: readonly string[]): ModelForm {
  return {
    name: model.name,
    provider: model.provider,
    provider_model: model.provider_model,
    max_output_tokens: model.max_output_tokens?.toString() ?? "",
    features: features.filter((feature) => model.features?.includes(feature)),
    features_stated: model.features !== null,
    price: {},
    correct_price: false,
  }
}

/** The price the form is about, before anything is typed of it: a new one from today, in the
 * currency of the last. In a correction it is the one that starts on the day typed, or without
 * a day the one that applies now. */
function untypedPrice(
  form: ModelForm,
  prices: readonly ModelPrice[],
  now: Date
): ModelPrice {
  const today = utcDay(now)
  const day = form.price.effective_from
  const row = !form.correct_price
    ? undefined
    : day === undefined
      ? priceOn(prices, today)
      : prices.find(({ effective_from }) => effective_from === day)
  // Part by part: one that a newer version added is not this form's to send back.
  return {
    effective_from: row?.effective_from ?? today,
    currency: row?.currency ?? prices.at(-1)?.currency ?? DEFAULT_CURRENCY,
    input_per_1m: row?.input_per_1m ?? "",
    cached_input_per_1m: row?.cached_input_per_1m ?? "",
    ...(row?.cache_write_per_1m && {
      cache_write_per_1m: row.cache_write_per_1m,
    }),
    output_per_1m: row?.output_per_1m ?? "",
  }
}

/** The price as the form shows it. */
export function priceOf(
  form: ModelForm,
  prices: readonly ModelPrice[],
  now: Date
): ModelPrice {
  return { ...untypedPrice(form, prices, now), ...form.price }
}

/** The form with one part of its price typed. Typed back to what it was, it counts as untyped. */
export function withPricePart(
  form: ModelForm,
  part: keyof ModelPrice,
  value: string,
  prices: readonly ModelPrice[],
  now: Date
): ModelForm {
  const price = { ...form.price }
  delete price[part]
  const without = { ...form, price }
  if (value === (untypedPrice(without, prices, now)[part] ?? "")) return without
  return { ...form, price: { ...price, [part]: value } }
}

/** What an add sends, or an edit of a model with `prices`. An optional field left blank is left
 * out. */
export function definitionOf(
  form: ModelForm,
  prices: readonly ModelPrice[],
  now: Date
): ModelDefinition {
  const definition: ModelDefinition = {
    name: form.name.trim(),
    provider: form.provider,
    provider_model: form.provider_model.trim(),
  }
  const limit = form.max_output_tokens.trim()
  // Text that is no whole number, or one a number cannot hold, goes as it is, for the backend to
  // refuse by name.
  if (limit) {
    const exact = /^\d+$/.test(limit) && Number.isSafeInteger(Number(limit))
    definition.max_output_tokens = exact ? Number(limit) : limit
  }
  if (form.features.length > 0 || form.features_stated)
    definition.features = form.features
  const untyped = untypedPrice(form, prices, now)
  const typed = Object.entries(form.price).map(
    ([part, value]) => [part as keyof ModelPrice, value.trim()] as const
  )
  // Without an amount too: left out, it would be saved as no change.
  if (
    form.correct_price ||
    typed.some(([part, value]) => value !== (untyped[part] ?? ""))
  ) {
    const price: ModelPrice = { ...untyped, ...Object.fromEntries(typed) }
    if (!price.cache_write_per_1m) delete price.cache_write_per_1m
    definition.price = price
  }
  return definition
}

/** What an edit of `model`, as it was when the form opened, sends: the whole definition. */
export function editOf(form: ModelForm, model: Model, now: Date): ModelEdit {
  const edit: ModelEdit = {
    ...definitionOf(form, model.prices, now),
    revision: model.revision,
  }
  if (form.correct_price) edit.correct_price = true
  return edit
}

/** The form fields a refusal is about, by their names in the request ("price.currency"). */
export function refusedFields(error: unknown): ReadonlySet<string> {
  if (!(error instanceof ApiError)) return new Set()
  switch (error.code) {
    case "model_exists":
    case "model_unreadable":
      return new Set(["name"])
    case "price_already_applied":
      return new Set(["price.effective_from"])
    default:
      return new Set(validationProblems(error.body).map(({ where }) => where))
  }
}
