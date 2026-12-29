import { describe, expect, it } from "vitest"

import { ApiError } from "@/lib/api"
import type { Model, ModelList, ModelPrice } from "@/lib/api-types"
import {
  definitionOf,
  editOf,
  emptyForm,
  formOf,
  modelStatus,
  priceOf,
  priceOn,
  pricePeriods,
  refusedFields,
  withModel,
  withPricePart,
  type ModelForm,
} from "@/lib/models"

const NOW = new Date("2030-06-15T12:00:00Z")
const TODAY = "2030-06-15"
const LATER = "2030-07-01"
const FEATURES = ["tools", "vision"]

function price(effective_from: string, currency = "EUR"): ModelPrice {
  return {
    effective_from,
    currency,
    input_per_1m: "1.00",
    cached_input_per_1m: "0.10",
    output_per_1m: "4.00",
  }
}

const MODEL: Model = {
  name: "demo-small",
  provider: "gone",
  provider_model: "demo-small-eu",
  max_output_tokens: 8000,
  features: ["vision", "from-a-newer-version"],
  prices: [price("2030-01-01")],
  offered: true,
  revision: 3,
  served: false,
}

describe("modelStatus", () => {
  it.each([
    [{ offered: true, served: true }, "served"],
    [{ offered: true, served: false }, "disconnected"],
    [{ offered: false, served: false }, "stopped"],
  ] as const)("%o is %s", (model, status) => {
    expect(modelStatus(model)).toBe(status)
  })
})

describe("withModel", () => {
  const list = (...names: string[]): ModelList => ({
    providers: ["alpha"],
    features: FEATURES,
    models: names.map((name) => ({ ...MODEL, name })),
    unreadable: [],
  })

  it.each([
    [[], "b", ["b"]],
    [["a", "c"], "b", ["a", "b", "c"]],
    [["a", "b"], "c", ["a", "b", "c"]],
    [["a", "b", "c"], "b", ["a", "b", "c"]],
  ])("%o with %s", (before, name, after) => {
    const written = { ...MODEL, name, revision: 9 }
    const { models } = withModel(list(...before), written)
    expect(models.map((model) => model.name)).toEqual(after)
    expect(models.filter((model) => model.revision === 9)).toEqual([written])
  })
})

describe("pricePeriods", () => {
  const periods = (days: string[], now = NOW) =>
    pricePeriods(
      days.map((day) => price(day)),
      now
    ).map(({ effective_from, last_day, when }) => [
      effective_from,
      last_day,
      when,
    ])

  it("ends each price the day before the next one starts", () => {
    expect(periods(["2029-12-01", "2030-03-01", "2030-07-01"])).toEqual([
      ["2029-12-01", "2030-02-28", "past"],
      ["2030-03-01", "2030-06-30", "current"],
      ["2030-07-01", null, "upcoming"],
    ])
  })

  it("changes over at 00:00 UTC, whatever the local date is", () => {
    const days = ["2030-06-01", TODAY]
    const before = new Date(`${TODAY}T00:00:00Z`)
    before.setMilliseconds(-1)
    expect(periods(days, before).map(([, , when]) => when)).toEqual([
      "current",
      "upcoming",
    ])
    expect(
      periods(days, new Date(`${TODAY}T00:00:00Z`)).map(([, , when]) => when)
    ).toEqual(["past", "current"])
  })
})

describe("priceOn", () => {
  const prices = [price("2030-03-01"), price(LATER)]
  it.each([
    ["2030-02-28", undefined],
    ["2030-03-01", "2030-03-01"],
    ["2030-06-30", "2030-03-01"],
    [LATER, LATER],
    // No day is chosen.
    ["", undefined],
  ])("on %o it is the one from %s", (day, from) => {
    expect(priceOn(prices, day)?.effective_from).toBe(from)
  })
})

// The form after each part of its price was typed, in that order.
function typed(
  form: ModelForm,
  change: Partial<ModelPrice>,
  prices: ModelPrice[] = []
): ModelForm {
  return Object.entries(change).reduce(
    (before, [part, value]) =>
      withPricePart(before, part as keyof ModelPrice, value, prices, NOW),
    form
  )
}

describe("the form", () => {
  const added = (form: ModelForm) => definitionOf(form, [], NOW)

  it("chooses the provider only when there is one to choose", () => {
    expect(emptyForm(["alpha"]).provider).toBe("alpha")
    expect(emptyForm(["alpha", "beta"]).provider).toBe("")
    expect(emptyForm([]).provider).toBe("")
  })

  it("leaves out what was left blank", () => {
    const form = {
      ...emptyForm(["alpha"]),
      name: " demo-small ",
      provider_model: " demo-small-eu ",
    }
    expect(added(form)).toEqual({
      name: "demo-small",
      provider: "alpha",
      provider_model: "demo-small-eu",
    })
  })

  it("states a price once an amount is typed, the missing amounts with it", () => {
    const form = typed(emptyForm(["alpha"]), { output_per_1m: " 0 " })
    expect(added(form).price).toEqual({
      effective_from: TODAY,
      currency: "USD",
      input_per_1m: "",
      cached_input_per_1m: "",
      output_per_1m: "0",
    })
  })

  it.each([{ currency: "KRW" }, { effective_from: LATER }])(
    "states a price once %o is changed, without an amount too",
    (change) => {
      const form = emptyForm(["alpha"])
      expect(added(form)).not.toHaveProperty("price")
      expect(added(typed(form, change)).price).toEqual({
        ...priceOf(form, [], NOW),
        ...change,
      })
    }
  )

  it("sends the cache write amount only when it is typed", () => {
    const amounts = {
      input_per_1m: "1.00",
      cached_input_per_1m: "0.10",
      output_per_1m: "4.00",
    }
    const without = typed(emptyForm(["alpha"]), amounts)
    expect(added(without).price).toStrictEqual(price(TODAY, "USD"))
    for (const blank of ["", " "])
      expect(
        added(typed(without, { cache_write_per_1m: blank })).price
      ).toStrictEqual(price(TODAY, "USD"))
    expect(
      added(typed(without, { cache_write_per_1m: " 1.25 " })).price
    ).toStrictEqual({ ...price(TODAY, "USD"), cache_write_per_1m: "1.25" })
  })

  it.each([
    [{ output_per_1m: "5.00" }, { output_per_1m: "" }],
    [{ cache_write_per_1m: "1.25" }, { cache_write_per_1m: "" }],
    [{}, { cache_write_per_1m: " " }],
    [{ effective_from: LATER }, { effective_from: TODAY }],
    [{}, { output_per_1m: " " }],
  ])("states no price when %o became %o again", (first, then) => {
    const form = typed(typed(emptyForm(["alpha"]), first), then)
    expect(added(form)).not.toHaveProperty("price")
  })

  it.each([
    ["8000", 8000],
    ["8,000", "8,000"],
    ["-1", "-1"],
    // A number would round it, and a longer one would arrive as null: no limit at all.
    ["9007199254740993", "9007199254740993"],
    ["9".repeat(400), "9".repeat(400)],
  ])("sends the output limit %s as %o", (limit, sent) => {
    const form = { ...emptyForm(["alpha"]), max_output_tokens: limit }
    expect(added(form).max_output_tokens).toBe(sent)
  })

  it("starts an edit from the model, without a price", () => {
    const form = formOf(MODEL, FEATURES)
    expect(priceOf(form, MODEL.prices, NOW)).toMatchObject({
      effective_from: TODAY,
      currency: "EUR",
      output_per_1m: "",
    })
    expect(editOf(form, MODEL, NOW)).toEqual({
      name: "demo-small",
      provider: "gone",
      provider_model: "demo-small-eu",
      max_output_tokens: 8000,
      features: ["vision"],
      revision: 3,
    })
  })

  it("keeps a model that supports nothing apart from one that does not say", () => {
    const edited = (stored: string[] | null) =>
      added(formOf({ ...MODEL, features: stored }, FEATURES))
    expect(edited(null)).not.toHaveProperty("features")
    expect(edited([]).features).toEqual([])
    expect(added(emptyForm(["alpha"]))).not.toHaveProperty("features")
  })
})

describe("a correction", () => {
  const FIRST = "2030-01-01"
  const amounts = (day: string, [input, cached, output]: string[]) => ({
    ...price(day),
    input_per_1m: input,
    cached_input_per_1m: cached,
    output_per_1m: output,
  })
  const first = amounts(FIRST, ["1.00", "0.10", "4.00"])
  const current = amounts("2030-06-01", ["0.80", "0.08", "3.20"])
  const later = amounts(LATER, ["0.60", "0.06", "2.40"])
  const model = { ...MODEL, prices: [first, current, later] }
  const opened = formOf(model, FEATURES)
  const change = (form: ModelForm, parts: Partial<ModelPrice>) =>
    typed(form, parts, model.prices)
  const corrected = (form: ModelForm) => ({ ...form, correct_price: true })
  const sent = (form: ModelForm) => editOf(form, model, NOW)

  it("is of the price that applies now, not a new one of today", () => {
    expect(sent(corrected(opened))).toMatchObject({
      correct_price: true,
      price: current,
    })
  })

  it("is of the price that starts on the day chosen, whichever came first", () => {
    const day = { effective_from: FIRST }
    const output = { output_per_1m: "5.00" }
    for (const form of [
      change(corrected(opened), { ...day, ...output }),
      change(corrected(opened), { ...output, ...day }),
      corrected(change(opened, { ...day, ...output })),
      // By way of a day no price starts on, as a date typed digit by digit is.
      change(change(corrected(opened), { effective_from: "0002-01-01" }), {
        ...output,
        ...day,
      }),
    ])
      expect(sent(form).price).toEqual({ ...first, ...output })
  })

  it("takes no amount from another price for a day none starts on", () => {
    const form = change(corrected(opened), { effective_from: "2029-01-01" })
    expect(sent(form).price).toEqual(amounts("2029-01-01", ["", "", ""]))
    const upcoming = { ...model, prices: [later] }
    expect(editOf(corrected(opened), upcoming, NOW).price).toEqual(
      amounts(TODAY, ["", "", ""])
    )
  })

  it("sends an amount that was cleared, for the backend to refuse", () => {
    const form = change(corrected(opened), { output_per_1m: "" })
    expect(sent(form).price).toEqual({ ...current, output_per_1m: "" })
  })

  it("given up, leaves what was typed and nothing it filled in", () => {
    const back = (form: ModelForm) => ({ ...form, correct_price: false })
    expect(sent(back(corrected(opened)))).toEqual(sent(opened))
    const cleared = change(corrected(opened), { output_per_1m: "" })
    expect(sent(back(cleared))).toEqual(sent(opened))
    const stated = change(opened, { output_per_1m: "5.00" })
    expect(sent(back(corrected(stated)))).toEqual(sent(stated))
    expect(sent(stated)).not.toHaveProperty("correct_price")
  })

  it("starts from the cache write amount of its price, and takes it away when it is cleared", () => {
    const written = { ...current, cache_write_per_1m: "1.25" }
    const prices = [first, written, later]
    const edited = (form: ModelForm) =>
      editOf(form, { ...model, prices }, NOW).price
    const form = corrected(opened)
    expect(priceOf(form, prices, NOW).cache_write_per_1m).toBe("1.25")
    expect(edited(form)).toStrictEqual(written)
    const cleared = typed(form, { cache_write_per_1m: "" }, prices)
    expect(priceOf(cleared, prices, NOW).cache_write_per_1m).toBe("")
    expect(edited(cleared)).toStrictEqual(current)
    // Typed and cleared before the correction, it counts as untyped: nothing is taken away.
    const retyped = ["1.50", ""].reduce(
      (before, cache_write_per_1m) =>
        typed(before, { cache_write_per_1m }, prices),
      opened
    )
    expect(edited(corrected(retyped))).toStrictEqual(written)
    // Another day's price has none: it is not given this one's.
    expect(
      edited(typed(form, { effective_from: FIRST }, prices))
    ).toStrictEqual(first)
    // Nor is a new price, which starts out blank.
    expect(edited(typed(opened, { output_per_1m: "5.00" }, prices))).toEqual(
      amounts(TODAY, ["", "", "5.00"])
    )
  })

  it("sends back no part of a price that a newer version added", () => {
    const newer = { ...current, batch_per_1m: null } as ModelPrice
    const form = corrected(opened)
    expect(
      editOf(form, { ...model, prices: [first, newer] }, NOW).price
    ).toEqual(current)
  })
})

describe("refusedFields", () => {
  it.each([
    [new ApiError(409, "model_exists"), ["name"]],
    [new ApiError(409, "model_unreadable"), ["name"]],
    [new ApiError(409, "price_already_applied"), ["price.effective_from"]],
    [new ApiError(409, "model_changed"), []],
    [
      new ApiError(422, "invalid_model", {
        detail: [
          { loc: ["price", "currency"], msg: "a" },
          { loc: ["max_output_tokens"], msg: "b" },
        ],
      }),
      ["price.currency", "max_output_tokens"],
    ],
    [new Error("not a refusal"), []],
  ])("%s", (error, fields) => {
    expect([...refusedFields(error)]).toEqual(fields)
  })
})
