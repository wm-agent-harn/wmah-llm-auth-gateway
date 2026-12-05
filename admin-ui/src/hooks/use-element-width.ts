import * as React from "react"

/** The content width of the element the returned ref is put on, kept current by a
 * ResizeObserver; 0 until it is measured. Charts draw to it. */
export function useElementWidth<T extends HTMLElement>(): [
  React.RefCallback<T>,
  number,
] {
  const [width, setWidth] = React.useState(0)
  const ref = React.useCallback((node: T | null) => {
    if (node === null) return
    const observer = new ResizeObserver(([entry]) =>
      setWidth(entry.contentRect.width)
    )
    observer.observe(node)
    return () => observer.disconnect()
  }, [])
  return [ref, width]
}
