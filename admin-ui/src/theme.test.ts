import { describe, expect, it } from "vitest"

import css from "./index.css?raw"

// The theme's contrast rules (#98), read from the tokens themselves: a token moved below what
// its role needs fails here, in both themes. The pairs are the surfaces each one is drawn on.

const TEXT_MIN = 4.5 // WCAG 2.2, 1.4.3
const NON_TEXT_MIN = 3 // WCAG 2.2, 1.4.11: control boundaries, focus, what a chart draws

const SURFACES = ["background", "card", "popover"] as const

const on = (fronts: string[], backs: readonly string[]) =>
  fronts.flatMap((front) => backs.map((back) => [front, back] as const))

const TEXT_PAIRS = [
  ...on(["foreground", "muted-foreground"], [...SURFACES, "muted"]),
  ...on(["link", "status-ok", "status-warn", "status-off"], SURFACES),
  ["card-foreground", "card"],
  ["popover-foreground", "popover"],
  ["secondary-foreground", "secondary"],
  ["accent-foreground", "accent"],
  ["primary-foreground", "primary"],
  ["primary-foreground", "primary-hover"],
  ["destructive", "card"],
  ["destructive", "popover"],
  ["destructive-foreground", "destructive"],
  ["sidebar-foreground", "sidebar"],
  ["sidebar-muted", "sidebar"],
  ["sidebar-primary-foreground", "sidebar-primary"],
  ["sidebar-accent-foreground", "sidebar-accent"],
  // A chart's tooltip is drawn inverted.
  ["background", "foreground"],
] as const

const NON_TEXT_PAIRS = [
  ...on(["input", "ring"], SURFACES),
  ["sidebar-ring", "sidebar"],
  ...on(
    [
      "chart-series",
      "chart-alert",
      "chart-key-1",
      "chart-key-2",
      "chart-key-3",
      "chart-other",
    ],
    ["card"]
  ),
] as const

/** The custom properties of every `selector { … }` block, later ones over earlier ones. */
function tokens(selector: string): Record<string, string> {
  const found: Record<string, string> = {}
  const rules = css.replace(/\/\*[\s\S]*?\*\//g, "")
  for (const [, name, body] of rules.matchAll(/([^{};]+)\{([^{}]*)\}/g)) {
    if (name.trim() !== selector) continue
    for (const [, token, value] of body.matchAll(/--([\w-]+)\s*:\s*([^;]+);/g))
      found[token] = value.trim()
  }
  return found
}

const light = tokens(":root")
const THEMES = { light, dark: { ...light, ...tokens(".dark") } }

function luminance(hex: string): number {
  const [red, green, blue] = [1, 3, 5].map((at) => {
    const channel = parseInt(hex.slice(at, at + 2), 16) / 255
    return channel <= 0.04045
      ? channel / 12.92
      : ((channel + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue
}

function contrast(front: string, back: string): number {
  const [darker, lighter] = [luminance(front), luminance(back)].sort(
    (a, b) => a - b
  )
  return (lighter + 0.05) / (darker + 0.05)
}

describe.each(Object.entries(THEMES))("the %s theme", (_name, theme) => {
  it.each([
    ...TEXT_PAIRS.map((pair) => [...pair, TEXT_MIN] as const),
    ...NON_TEXT_PAIRS.map((pair) => [...pair, NON_TEXT_MIN] as const),
  ])("--%s on --%s is at least %s:1", (front, back, minimum) => {
    for (const token of [front, back])
      expect(theme[token], `--${token}`).toMatch(/^#[0-9a-f]{6}$/)
    expect(contrast(theme[front], theme[back])).toBeGreaterThanOrEqual(minimum)
  })
})

it("the dark theme sets every colour itself, inheriting none from the light one", () => {
  const dark = tokens(".dark")
  const colours = Object.keys(light).filter((token) =>
    /^(#|rgb)/.test(light[token])
  )
  expect(colours).toContain("background")
  expect(colours.filter((token) => !(token in dark))).toEqual([])
})

describe("the components", () => {
  const sources = Object.entries(
    import.meta.glob("/src/**/*.tsx", {
      query: "?raw",
      import: "default",
      eager: true,
    }) as Record<string, string>
  )
  // A colour written out, or one of Tailwind's own palette (bg-black/10, text-red-600), does
  // not follow the theme.
  const LITERAL =
    /#[0-9a-f]{3,8}\b|\b(?:rgb|hsl|oklch)a?\(|\b(?:bg|text|border|ring|fill|stroke|from|to|via|shadow|outline|decoration)-(?:white|black|[a-z]+-\d{2,3})\b/gi

  it("take every colour from a token", () => {
    const found = sources.flatMap(([path, source]) =>
      [...source.matchAll(LITERAL)]
        .map(([literal]) => literal)
        // An issue number in a comment is no colour.
        .filter((literal) => !/^#\d{1,4}$/.test(literal))
        .map((literal) => `${path}: ${literal}`)
    )
    expect(found).toEqual([])
  })

  it("draw the focus ring in the token's full strength, the one checked above", () => {
    for (const [path, source] of sources)
      expect(source, path).not.toMatch(/\bring-(sidebar-)?ring\/\d/)
  })
})
