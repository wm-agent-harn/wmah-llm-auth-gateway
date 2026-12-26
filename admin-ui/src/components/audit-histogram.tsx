import * as React from "react"

import type { Period } from "@/lib/api"
import type {
  AuditHistogram as Histogram,
  HistogramPoint,
} from "@/lib/api-types"
import {
  axisTicks,
  BUCKET_LABELS,
  bucketEnd,
  bucketLabel,
  bucketRangeLabel,
  bucketsKey,
  labelledIndexes,
  narrowPeriod,
  niceCeiling,
} from "@/lib/charts"
import { maxXLabels } from "@/lib/chart-geometry"
import { formatCompact, formatCount } from "@/lib/format"
import { useElementWidth } from "@/hooks/use-element-width"
import { cn } from "@/lib/utils"

// Columns this many or fewer keep a 1px gap between them; denser ones touch.
const GAPPED_COLUMNS_MAX = 60
// An x label this far across (as a share of the width) or further is right-aligned.
const EDGE_LABEL_SHARE = 0.85

/**
 * Events per bucket of the applied search, under its filters — columns, since each is a
 * count of discrete events in a bin. Every column is a button: it narrows the period to
 * its bucket and searches again. One tab stop for the whole row (arrow keys move between
 * columns), and the same narrowing stays possible through the period fields, so a column
 * narrower than 24px on a long period still has an equivalent control.
 *
 * `stale` is the last search's histogram drawn while the new one loads: its columns belong
 * to another period, so they narrow nothing until the new data is in.
 */
export function AuditHistogram({
  data,
  period,
  fetching,
  stale,
  onNarrow,
}: {
  data: Histogram
  period: Period
  fetching: boolean
  stale: boolean
  onNarrow: (period: Period) => void
}) {
  const titleId = React.useId()
  const [plotRef, width] = useElementWidth<HTMLDivElement>()
  const { points, bucket, tz } = data
  const count = points.length
  const starts = points.map((point) => new Date(point.start))
  const counts = points.map((point) => point.count)
  const total = counts.reduce((sum, value) => sum + value, 0)
  const max = niceCeiling(Math.max(0, ...counts))
  const peak = counts.indexOf(Math.max(...counts))
  const [focusIndex, setFocusIndex] = React.useState(() => Math.max(0, peak))
  const [shown, setShown] = React.useState<number | null>(null)
  const columns = React.useRef<(HTMLButtonElement | null)[]>([])
  // A column narrowed by the keyboard: its button is replaced when the narrowed data
  // arrives, so focus is put back on the column at the same place.
  const refocus = React.useRef(false)
  const labelled = labelledIndexes(count, maxXLabels(width))
  const roving = Math.min(focusIndex, Math.max(0, count - 1))
  const ticks = axisTicks(max, true)
  const drawKey = bucketsKey(points)

  React.useEffect(() => {
    if (stale || !refocus.current) return
    refocus.current = false
    columns.current[roving]?.focus()
  }, [data, stale, roving])

  function narrow(event: React.MouseEvent, index: number) {
    if (stale) return
    const narrowed = narrowPeriod(
      period,
      starts[index],
      bucketEnd(starts[index], bucket)
    )
    if (narrowed === null) return
    // A click from Enter or Space has no pointer press behind it. Narrowing to the period
    // already on screen reads nothing new, so there is no replaced button to come back to.
    refocus.current =
      event.detail === 0 &&
      (narrowed.since !== period.since || narrowed.until !== period.until)
    onNarrow(narrowed)
  }

  function onKeyDown(event: React.KeyboardEvent, index: number) {
    const next: Record<string, number> = {
      ArrowLeft: index - 1,
      ArrowRight: index + 1,
      Home: 0,
      End: count - 1,
    }
    if (!(event.key in next)) return
    event.preventDefault()
    const target = Math.min(count - 1, Math.max(0, next[event.key]))
    setFocusIndex(target)
    columns.current[target]?.focus()
  }

  const tooltipIndex = shown
  return (
    <section
      aria-labelledby={titleId}
      data-testid="audit-histogram"
      className="flex flex-col gap-3 card-surface p-5"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <h2 id={titleId} className="text-sm font-semibold">
          이벤트{" "}
          <span data-testid="histogram-total" className="tabular-nums">
            {formatCount(total)}
          </span>
          건 · {BUCKET_LABELS[bucket]} 단위
        </h2>
        <p className="text-xs text-muted-foreground">
          막대 클릭: 구간 확대 · {tz}
        </p>
      </div>
      <div
        className={cn(
          "flex gap-2 transition-opacity duration-(--motion-fast) ease-(--motion-ease-standard) motion-reduce:transition-none",
          fetching && "opacity-50"
        )}
      >
        <div
          aria-hidden="true"
          className="relative h-32 w-9 shrink-0 text-right text-[11px] text-muted-foreground tabular-nums"
        >
          {ticks.map((tick) => (
            <span
              key={tick}
              className="absolute right-0 -translate-y-1/2"
              style={{ top: `${(1 - tick / max) * 100}%` }}
            >
              {formatCompact(tick)}
            </span>
          ))}
        </div>
        <div className="flex min-w-0 flex-1 flex-col gap-1">
          <div ref={plotRef} className="relative h-32">
            {ticks.map((tick) => (
              <div
                key={tick}
                aria-hidden="true"
                className="absolute inset-x-0 border-t border-chart-grid"
                style={{ top: `${(1 - tick / max) * 100}%` }}
              />
            ))}
            <div
              role="group"
              aria-label="구간별 이벤트 수. 화살표로 구간을 옮기고, 누르면 그 구간으로 좁힙니다."
              className={cn(
                "absolute inset-0 flex items-end",
                count <= GAPPED_COLUMNS_MAX && "gap-px"
              )}
            >
              {points.map((point, index) => {
                const range = bucketRangeLabel(starts[index], bucket, tz)
                const height = (point.count / max) * 100
                return (
                  <button
                    key={point.start}
                    ref={(node) => {
                      columns.current[index] = node
                    }}
                    type="button"
                    tabIndex={index === roving ? 0 : -1}
                    data-count={point.count}
                    aria-label={`${range}, ${formatCount(point.count)}건. 이 구간으로 좁히기`}
                    aria-disabled={stale || undefined}
                    onClick={(event) => narrow(event, index)}
                    onKeyDown={(event) => onKeyDown(event, index)}
                    onFocus={() => {
                      setFocusIndex(index)
                      setShown(index)
                    }}
                    onBlur={() => setShown(null)}
                    onPointerEnter={() => setShown(index)}
                    onPointerLeave={() => setShown(null)}
                    className="group relative flex h-full min-w-0 flex-1 cursor-pointer items-end outline-none focus-visible:z-10 focus-visible:ring-2 focus-visible:ring-ring aria-disabled:cursor-progress"
                  >
                    <span
                      key={drawKey}
                      className="block w-full chart-rise rounded-t-[4px] bg-chart-series transition-[height,opacity] duration-(--motion-moderate) ease-(--motion-ease-standard) group-hover:opacity-80 motion-reduce:transition-none"
                      style={
                        {
                          height: point.count > 0 ? `max(2px, ${height}%)` : 0,
                          "--at": index / count,
                        } as React.CSSProperties
                      }
                    />
                  </button>
                )
              })}
            </div>
            {tooltipIndex !== null && tooltipIndex < count && (
              <div
                aria-hidden="true"
                className="pointer-events-none absolute -top-2 z-20 -translate-x-1/2 -translate-y-full rounded-md bg-foreground px-2.5 py-1.5 text-xs whitespace-nowrap text-background shadow-lg"
                style={{
                  left: `clamp(4.5rem, ${((tooltipIndex + 0.5) / count) * 100}%, calc(100% - 4.5rem))`,
                }}
              >
                <b className="font-semibold">
                  {bucketRangeLabel(starts[tooltipIndex], bucket, tz)}
                </b>{" "}
                <span className="tabular-nums">
                  {formatCount(counts[tooltipIndex])}건
                </span>
              </div>
            )}
          </div>
          <div
            aria-hidden="true"
            className="relative h-4 text-[11px] text-muted-foreground tabular-nums"
          >
            {labelled.map((index) => (
              <span
                key={index}
                className={cn(
                  "absolute whitespace-nowrap",
                  // Centred under its column, but kept inside the plot at either end.
                  index === 0
                    ? "translate-x-0"
                    : (index + 0.5) / count > EDGE_LABEL_SHARE
                      ? "-translate-x-full"
                      : "-translate-x-1/2"
                )}
                style={{ left: `${((index + 0.5) / count) * 100}%` }}
              >
                {bucketLabel(starts[index], bucket, tz)}
              </span>
            ))}
          </div>
        </div>
      </div>
      <HistogramTable points={points} bucket={bucket} tz={tz} />
    </section>
  )
}

/** "표로 보기": every bucket's count. Its own memoised component, so moving between
 * columns — which re-renders the chart — does not rebuild a row per bucket. */
const HistogramTable = React.memo(function HistogramTable({
  points,
  bucket,
  tz,
}: {
  points: HistogramPoint[]
  bucket: Histogram["bucket"]
  tz: string
}) {
  return (
    <details className="text-sm">
      <summary className="w-fit cursor-pointer rounded-sm text-muted-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring">
        표로 보기
      </summary>
      <div
        role="region"
        aria-label="구간별 이벤트 표"
        tabIndex={0}
        className="mt-2 max-h-72 overflow-auto rounded-md border [details[open]>&]:appear"
      >
        <table className="w-full text-xs">
          <thead className="sticky top-0 bg-muted text-muted-foreground">
            <tr>
              <th className="px-3 py-2 text-left font-medium">구간</th>
              <th className="px-3 py-2 text-right font-medium">이벤트</th>
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {points.map((point) => (
              <tr key={point.start} className="border-t">
                <td className="px-3 py-1.5">
                  {bucketRangeLabel(new Date(point.start), bucket, tz)}
                </td>
                <td className="px-3 py-1.5 text-right">
                  {formatCount(point.count)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  )
})
