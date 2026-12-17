import * as React from "react"

/**
 * The crosshair of a chart or a group of charts: the bucket it is on, or null. The pointer
 * moves it to the nearest bucket; with the group focused, the arrow keys step it, Home and
 * End jump to the ends and Escape hides it. Spread `handlers` on the focusable group element
 * whose left edge is the plot's left edge — or, for plots side by side under one crosshair,
 * the pointer's on each plot and the rest on the group around them. `left` is where the first
 * bucket is drawn, from that edge, and `width` how far from it the last one is.
 *
 * `fromKeyboard` says the crosshair was last moved by the keyboard (a key, or focus that
 * arrived by keyboard): only then is its reading for a live region — a pointer sweeping
 * across the plot would otherwise queue an announcement per bucket.
 */
export function useCrosshair(
  count: number,
  plot: { left: number; width: number }
) {
  const [active, setActive] = React.useState<number | null>(null)
  const [fromKeyboard, setFromKeyboard] = React.useState(false)
  // New data can be shorter than the last: never point past it.
  const current =
    active === null || count === 0 ? null : Math.min(active, count - 1)

  function clamp(index: number): number {
    return Math.min(count - 1, Math.max(0, index))
  }

  function indexAt(clientX: number, element: HTMLElement): number {
    if (count <= 1) return 0
    const x = clientX - element.getBoundingClientRect().left
    return clamp(Math.round(((x - plot.left) / plot.width) * (count - 1)))
  }

  const handlers = {
    onKeyDown(event: React.KeyboardEvent<HTMLElement>) {
      if (event.key === "Escape") {
        setActive(null)
        return
      }
      const from = current ?? count - 1
      const next: Record<string, number> = {
        ArrowLeft: from - 1,
        ArrowRight: from + 1,
        Home: 0,
        End: count - 1,
      }
      if (!(event.key in next)) return
      event.preventDefault()
      setFromKeyboard(true)
      setActive(clamp(next[event.key]))
    },
    onFocus(event: React.FocusEvent<HTMLElement>) {
      setFromKeyboard(event.currentTarget.matches(":focus-visible"))
      setActive((previous) => previous ?? count - 1)
    },
    onBlur() {
      setActive(null)
    },
    onPointerMove(event: React.PointerEvent<HTMLElement>) {
      setFromKeyboard(false)
      setActive(indexAt(event.clientX, event.currentTarget))
    },
    onPointerLeave() {
      setActive(null)
    },
  }
  return { active: current, fromKeyboard, handlers }
}
