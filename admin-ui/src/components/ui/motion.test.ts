import { describe, expect, it } from "vitest"

// Source rules for the screen's motion (#90). The browser lane judges what a motion does;
// these hold the class strings that make it short, named and reducible, so an edit that
// brings back a hand-typed duration, a catch-all transition or an endless loop with no
// reduced-motion path fails here, in a unit run, before anyone opens a browser.
const sources = import.meta.glob("/src/**/*.tsx", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>

const uiSources = Object.entries(sources).filter(([path]) =>
  path.startsWith("/src/components/ui/")
)

// The longest a toast, dialog, sheet or popover may take to move.
const MAX_MOTION_MS = 400

// The token values themselves are pinned in tests/unit/test_motion_tokens.py, which also holds
// them equal to the developer console's.
describe("motion tokens", () => {
  it("the button and the toast read them, not a literal", () => {
    const button = sources["/src/components/ui/button.tsx"]
    const toast = sources["/src/components/ui/toast.tsx"]
    expect(button).toMatch(/duration-\(--motion-fast\)/)
    expect(button).toMatch(/ease-\(--motion-ease-standard\)/)
    expect(toast).toMatch(/var\(--motion-moderate\)/)
    expect(toast).toMatch(/var\(--motion-ease-entrance\)/)
    expect(toast).not.toMatch(/cubic-bezier\(/)
  })
})

describe("what moves in components/ui", () => {
  it("no component transitions every property", () => {
    for (const [path, source] of uiSources) {
      expect(source, path).not.toMatch(/\btransition-all\b/)
      expect(source, path).not.toMatch(/transition:\s*all\b/)
    }
  })

  it("every endless loop has a reduced-motion class beside it", () => {
    let loops = 0
    for (const [path, source] of Object.entries(sources)) {
      for (const literal of source.match(/"[^"\n]*"/g) ?? []) {
        if (!/(^|[\s"])animate-(spin|pulse)(?=[\s"])/.test(literal)) continue
        loops += 1
        expect(literal, `${path}: ${literal}`).toMatch(
          /\bmotion-reduce:animate-(none|pulse|\[[^\]]+\])/
        )
      }
    }
    expect(loops).toBeGreaterThan(0)
  })

  it("a loading indicator keeps pulsing under reduced motion, it does not stop", () => {
    expect(sources["/src/components/ui/spinner.tsx"]).toContain(
      "motion-reduce:animate-pulse"
    )
    expect(sources["/src/components/ui/toast.tsx"]).toContain(
      "motion-reduce:animate-pulse"
    )
  })

  it("no duration in components/ui reaches 400 ms", () => {
    for (const [path, source] of uiSources) {
      for (const match of source.matchAll(
        /\bduration-(\d+)\b|_(\d+)ms(?![A-Za-z0-9])/g
      )) {
        const ms = Number(match[1] ?? match[2])
        expect(ms, `${path}: ${match[0]}`).toBeLessThan(MAX_MOTION_MS)
      }
    }
  })

  it("dialogs keep their fade and drop the zoom under reduced motion", () => {
    for (const name of ["dialog", "alert-dialog"]) {
      const source = sources[`/src/components/ui/${name}.tsx`]
      expect(source, name).toContain("motion-reduce:data-open:zoom-in-100")
      expect(source, name).toContain("motion-reduce:data-closed:zoom-out-100")
      // The overlay and the popup each fade, in and out.
      expect(source.split("data-open:fade-in-0")).toHaveLength(3)
      expect(source.split("data-closed:fade-out-0")).toHaveLength(3)
    }
  })

  it("the dropdown menu moves on the motion tokens, and keeps its fade and drops the zoom under reduced motion", () => {
    const menu = sources["/src/components/ui/dropdown-menu.tsx"]
    expect(menu).toMatch(/duration-\(--motion-fast\)/)
    expect(menu).toMatch(/ease-\(--motion-ease-entrance\)/)
    expect(menu).not.toMatch(/\bduration-\d/)
    expect(menu).toContain("data-open:zoom-in-95")
    expect(menu).toContain("motion-reduce:data-open:zoom-in-100")
    expect(menu).toContain("data-closed:zoom-out-95")
    expect(menu).toContain("motion-reduce:data-closed:zoom-out-100")
    expect(menu.split("data-open:fade-in-0")).toHaveLength(2)
    expect(menu.split("data-closed:fade-out-0")).toHaveLength(2)
  })

  it("a toast holds its resting transform while it fades under reduced motion", () => {
    const toast = sources["/src/components/ui/toast.tsx"]
    expect(toast).toContain(
      "motion-reduce:data-starting-style:[transform:var(--rest)]!"
    )
    expect(toast).toContain(
      "motion-reduce:data-ending-style:[transform:var(--rest)]!"
    )
    expect(toast).toContain("motion-reduce:data-starting-style:opacity-0")
    expect(toast).toContain("motion-reduce:data-ending-style:opacity-0")
  })

  it("a button transitions colour, fill and the press, never what shows focus", () => {
    // Focus is a ring (box-shadow) and a border colour: it must appear at once (A17).
    const button = sources["/src/components/ui/button.tsx"]
    const lists = [...button.matchAll(/\btransition-\[([^\]]+)\]/g)].map(
      (match) => match[1]
    )
    expect(lists).toEqual(["color,background-color,transform"])
    for (const forbidden of ["box-shadow", "border-color", "outline", "ring"]) {
      expect(lists[0]).not.toContain(forbidden)
    }
    // The utilities that would add them back: transition-colors takes border-color along.
    expect(button).not.toMatch(
      /(^|[\s"])transition(-(colors|shadow|all))?(?=[\s"])/
    )
  })

  it("the button's press nudge is switched off under reduced motion", () => {
    const button = sources["/src/components/ui/button.tsx"]
    expect(button).toContain("active:not-aria-[haspopup]:translate-y-px")
    expect(button).toContain(
      "motion-reduce:active:not-aria-[haspopup]:translate-y-0"
    )
  })
})
