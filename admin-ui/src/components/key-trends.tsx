import * as React from "react"

import { useCrosshair } from "@/hooks/use-crosshair"
import { useElementWidth } from "@/hooks/use-element-width"
import type { UsageKeySeries, UsageSeries } from "@/lib/api-types"
import {
  assignTones,
  axisTicks,
  BUCKET_LABELS,
  bucketLabel,
  bucketRangeLabel,
  bucketsKey,
  labelledIndexes,
  linePath,
  niceCeiling,
  requestsByStart,
  seriesLabel,
  seriesTone,
  type KeyTone,
  type SeriesTone,
} from "@/lib/charts"
import {
  END_DOT_RADIUS_PX,
  MARKER_RADIUS_PX,
  maxXLabels,
  PLOT_LEFT_PX,
  PLOT_PAD_TOP_PX,
  X_AXIS_HEIGHT_PX,
} from "@/lib/chart-geometry"
import { formatCompact, formatCount } from "@/lib/format"
import { cn } from "@/lib/utils"

// Drawing geometry of this chart only, in CSS pixels.
const RIGHT = 12 // room for the end dots; no names at the line ends
const CHART_HEIGHT = 200
const TOOLTIP_WIDTH = 200
// An x label centred this close to the right edge would be cut: it ends there instead.
const EDGE_LABEL_PX = 24

// Literal class names per colour, so Tailwind sees each one.
const STROKE: Record<SeriesTone, string> = {
  "key-1": "stroke-chart-key-1",
  "key-2": "stroke-chart-key-2",
  "key-3": "stroke-chart-key-3",
  other: "stroke-chart-other",
}
const FILL: Record<SeriesTone, string> = {
  "key-1": "fill-chart-key-1",
  "key-2": "fill-chart-key-2",
  "key-3": "fill-chart-key-3",
  other: "fill-chart-other",
}
const SWATCH: Record<SeriesTone, string> = {
  "key-1": "bg-chart-key-1",
  "key-2": "bg-chart-key-2",
  "key-3": "bg-chart-key-3",
  other: "bg-chart-other",
}

function Swatch({ tone }: { tone: SeriesTone }) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        "inline-block h-0.5 w-3 shrink-0 rounded-full",
        SWATCH[tone]
      )}
    />
  )
}

/** The colour of each leading kid, kept across reads: a kid keeps its colour while it
 * stays a leader, whatever its rank, and a new leader takes a freed one (assignTones). */
function useKeyTones(
  series: readonly UsageSeries[]
): ReadonlyMap<string, KeyTone> {
  const [assigned, setAssigned] = React.useState(() => ({
    series,
    tones: assignTones(new Map(), series),
  }))
  if (assigned.series === series) return assigned.tones
  // A new read: assigned during render from the last assignment, as React's "storing
  // information from previous renders" pattern does.
  const tones = assignTones(assigned.tones, series)
  setAssigned({ series, tones })
  return tones
}

/**
 * Requests per bucket of the leading kids, and of every other kid together, on one chart
 * with one y axis. A kid's colour belongs to the kid, not to its rank (useKeyTones); the
 * legend (always shown) and the tooltip carry the names — none is written at a line's
 * end, where they would collide. The crosshair follows the pointer or, with the chart
 * focused, the arrow keys; the numbers are also in "표로 보기".
 */
export function KeyTrends({
  data,
  fetching,
}: {
  data: UsageKeySeries
  fetching: boolean
}) {
  const titleId = React.useId()
  const [plotRef, width] = useElementWidth<HTMLDivElement>()
  const { series, bucket, tz, top } = data
  const starts = (series[0]?.points ?? []).map((point) => new Date(point.start))
  const count = starts.length
  const plotWidth = Math.max(0, width - PLOT_LEFT_PX - RIGHT)
  const { active, fromKeyboard, handlers } = useCrosshair(count, {
    left: PLOT_LEFT_PX,
    width: plotWidth,
  })
  const tones = useKeyTones(series)

  const lines = series.map((item) => ({
    label: seriesLabel(item),
    tone: seriesTone(item, tones),
    key: item.key ?? "other",
    values: requestsByStart(item, starts),
  }))
  const max = niceCeiling(Math.max(0, ...lines.flatMap((line) => line.values)))
  const base = CHART_HEIGHT - X_AXIS_HEIGHT_PX
  const y = (value: number) => base - ((base - PLOT_PAD_TOP_PX) * value) / max
  const xs = starts.map((_, index) =>
    count <= 1
      ? PLOT_LEFT_PX + plotWidth / 2
      : PLOT_LEFT_PX + (plotWidth * index) / (count - 1)
  )
  const labelled = labelledIndexes(count, maxXLabels(width))
  // Drawn gray first, then the leaders from last to first: the first kid lies on top.
  const drawOrder = [...lines].reverse()

  // Read out only when the keyboard moved the crosshair, never on a pointer sweep.
  const summary =
    active === null || !fromKeyboard
      ? ""
      : [
          bucketRangeLabel(starts[active], bucket, tz),
          ...lines.map(
            (line) => `${line.label} ${formatCount(line.values[active])}건`
          ),
        ].join(", ")

  return (
    <section
      aria-labelledby={titleId}
      data-testid="key-trends"
      className="flex flex-col gap-3 card-surface p-5"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <h2 id={titleId} className="text-[0.95rem] font-semibold">
          키별 요청 추이
        </h2>
        <p className="text-xs text-muted-foreground">
          상위 {top}개 키 · {BUCKET_LABELS[bucket]} 단위 · {tz}
        </p>
      </div>
      {lines.length === 0 ? (
        <p role="status" className="text-sm text-muted-foreground">
          요청 없음
        </p>
      ) : (
        <>
          <ul
            data-testid="key-trend-legend"
            aria-label="범례"
            className="flex flex-wrap gap-x-4 gap-y-1 text-xs"
          >
            {lines.map((line) => (
              <li
                key={line.key}
                data-series-key={line.key}
                className="flex items-center gap-1.5"
              >
                <Swatch tone={line.tone} />
                <span className={cn(line.tone !== "other" && "font-mono")}>
                  {line.label}
                </span>
              </li>
            ))}
          </ul>
          <div
            ref={plotRef}
            role="group"
            tabIndex={0}
            aria-label="키별 요청 추이. 왼쪽·오른쪽 화살표로 구간을 옮기며 값을 읽습니다."
            {...handlers}
            className={cn(
              "relative touch-pan-y rounded-md outline-none focus-visible:ring-2 focus-visible:ring-ring",
              "transition-opacity duration-(--motion-fast) ease-(--motion-ease-standard) motion-reduce:transition-none",
              fetching && "opacity-50"
            )}
          >
            {width > 0 && (
              <svg width={width} height={CHART_HEIGHT} aria-hidden="true">
                {axisTicks(max, true).map((tick) => (
                  <g key={tick}>
                    <line
                      x1={PLOT_LEFT_PX}
                      x2={width - RIGHT}
                      y1={y(tick)}
                      y2={y(tick)}
                      strokeWidth={1}
                      className="stroke-chart-grid"
                      shapeRendering="crispEdges"
                    />
                    <text
                      x={PLOT_LEFT_PX - 6}
                      y={y(tick) + 4}
                      textAnchor="end"
                      className="fill-muted-foreground text-[11px]"
                    >
                      {formatCompact(tick)}
                    </text>
                  </g>
                ))}
                {labelled.map((index) => (
                  <text
                    key={index}
                    x={xs[index]}
                    y={CHART_HEIGHT - 6}
                    textAnchor={
                      index === 0 && count > 1
                        ? "start"
                        : xs[index] > width - RIGHT - EDGE_LABEL_PX
                          ? "end"
                          : "middle"
                    }
                    className="fill-muted-foreground text-[11px]"
                  >
                    {bucketLabel(starts[index], bucket, tz)}
                  </text>
                ))}
                <g key={bucketsKey(series[0].points)} className="chart-reveal">
                  {drawOrder.map((line) => (
                    <path
                      key={line.key}
                      d={linePath(xs, line.values.map(y))}
                      fill="none"
                      strokeWidth={2}
                      strokeLinejoin="round"
                      strokeLinecap="round"
                      className={STROKE[line.tone]}
                    />
                  ))}
                  {count > 0 &&
                    drawOrder.map((line) => (
                      <circle
                        key={`end-${line.key}`}
                        cx={xs[count - 1]}
                        cy={y(line.values[count - 1])}
                        r={END_DOT_RADIUS_PX}
                        strokeWidth={2}
                        className={cn(FILL[line.tone], "stroke-card")}
                      />
                    ))}
                </g>
                {active !== null && (
                  <line
                    x1={xs[active]}
                    x2={xs[active]}
                    y1={PLOT_PAD_TOP_PX - 4}
                    y2={base}
                    strokeWidth={1}
                    className="stroke-foreground/45"
                    shapeRendering="crispEdges"
                  />
                )}
                {active !== null &&
                  drawOrder.map((line) => (
                    <circle
                      key={`at-${line.key}`}
                      cx={xs[active]}
                      cy={y(line.values[active])}
                      r={MARKER_RADIUS_PX}
                      strokeWidth={2}
                      className={cn(FILL[line.tone], "stroke-card")}
                    />
                  ))}
              </svg>
            )}
            {active !== null && (
              <div
                aria-hidden="true"
                className="pointer-events-none absolute top-0 z-10 flex flex-col gap-0.5 rounded-md bg-foreground px-2.5 py-2 text-xs text-background shadow-lg"
                style={{
                  width: TOOLTIP_WIDTH,
                  left: Math.min(
                    Math.max(0, xs[active] + 12),
                    Math.max(0, width - TOOLTIP_WIDTH)
                  ),
                }}
              >
                <b className="font-semibold">
                  {bucketRangeLabel(starts[active], bucket, tz)}
                </b>
                {lines.map((line) => (
                  <span key={line.key} className="flex items-center gap-2">
                    <Swatch tone={line.tone} />
                    <span className="min-w-0 flex-1 truncate">
                      {line.label}
                    </span>
                    <span className="tabular-nums">
                      {formatCount(line.values[active])}건
                    </span>
                  </span>
                ))}
              </div>
            )}
          </div>
          <p aria-live="polite" className="sr-only">
            {summary}
          </p>
          <KeyTrendTable series={series} bucket={bucket} tz={tz} />
        </>
      )}
    </section>
  )
}

/** "표로 보기": every bucket's requests per series. Its own memoised component, so a
 * crosshair move — which re-renders the chart — does not rebuild a row per bucket. */
const KeyTrendTable = React.memo(function KeyTrendTable({
  series,
  bucket,
  tz,
}: {
  series: UsageSeries[]
  bucket: UsageKeySeries["bucket"]
  tz: string
}) {
  const points = series[0]?.points ?? []
  const starts = points.map((point) => new Date(point.start))
  const columns = series.map((item) => requestsByStart(item, starts))
  return (
    <details className="text-sm">
      <summary className="w-fit cursor-pointer rounded-sm text-muted-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring">
        표로 보기
      </summary>
      <div
        role="region"
        aria-label="키별 요청 표"
        tabIndex={0}
        className="mt-2 max-h-72 overflow-auto rounded-md border [details[open]>&]:appear"
      >
        <table className="w-full text-xs">
          <thead className="sticky top-0 bg-muted text-muted-foreground">
            <tr>
              <th className="px-3 py-2 text-left font-medium">구간</th>
              {series.map((item) => (
                <th
                  key={item.key ?? "other"}
                  className="px-3 py-2 text-right font-medium"
                >
                  {seriesLabel(item)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {points.map((point, index) => (
              <tr key={point.start} className="border-t">
                <td className="px-3 py-1.5">
                  {bucketRangeLabel(new Date(point.start), bucket, tz)}
                </td>
                {series.map((item, column) => (
                  <td
                    key={item.key ?? "other"}
                    className="px-3 py-1.5 text-right"
                  >
                    {formatCount(columns[column][index])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  )
})
