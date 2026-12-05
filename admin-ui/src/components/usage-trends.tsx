import * as React from "react"

import { useCrosshair } from "@/hooks/use-crosshair"
import { useElementWidth } from "@/hooks/use-element-width"
import type { UsagePoint, UsageTimeseries } from "@/lib/api-types"
import {
  axisTicks,
  BUCKET_LABELS,
  bucketLabel,
  bucketRangeLabel,
  errorRatePercent,
  labelledIndexes,
  lastValueIndex,
  linePath,
  niceCeiling,
} from "@/lib/charts"
import {
  END_DOT_RADIUS_PX,
  MARKER_RADIUS_PX,
  maxXLabels,
  PLOT_LEFT_PX,
  PLOT_PAD_TOP_PX,
  X_AXIS_HEIGHT_PX,
} from "@/lib/chart-geometry"
import { formatCompact, formatCount, formatPercent } from "@/lib/format"
import { cn } from "@/lib/utils"

// Drawing geometry of this chart only, in CSS pixels.
const RIGHT = 72 // the value written at each line's end
const PANEL_HEIGHT = 84
const PAD_BOTTOM = 6
const ISOLATED_RADIUS = 2.5
const TOOLTIP_WIDTH = 176

type Panel = {
  id: string
  title: string
  values: (number | null)[]
  tone: "series" | "alert"
  area: boolean
  max: number
  // A count axis: whole-number ticks only.
  integer: boolean
  tick: (value: number) => string
  value: (value: number) => string
}

/** An error rate, or `none` for a bucket without requests. */
function rateText(rate: number | null, none: string): string {
  return rate === null ? none : formatPercent(rate)
}

/**
 * Three small multiples of the applied period's proxy outcomes — requests, error rate,
 * tokens — stacked on one x axis, each with its own y axis (never a dual axis). One
 * crosshair follows the pointer or, with the group focused, the arrow keys, and one
 * tooltip lists all three values of that bucket. The numbers are also in "표로 보기".
 */
export function UsageTrends({
  data,
  fetching,
}: {
  data: UsageTimeseries
  fetching: boolean
}) {
  const titleId = React.useId()
  const [plotRef, width] = useElementWidth<HTMLDivElement>()
  const { points, bucket, tz } = data
  const count = points.length
  const starts = points.map((point) => new Date(point.start))

  const requests = points.map((point) => point.requests)
  const errorRates = points.map(errorRatePercent)
  const tokens = points.map((point) => point.total_tokens)
  const panels: Panel[] = [
    {
      id: "requests",
      title: "요청 수",
      values: requests,
      tone: "series",
      area: true,
      max: niceCeiling(Math.max(0, ...requests)),
      integer: true,
      tick: formatCompact,
      value: (value) => `${formatCount(value)}건`,
    },
    {
      id: "error-rate",
      title: "오류율 (%)",
      values: errorRates,
      tone: "alert",
      area: false,
      max: Math.min(
        100,
        niceCeiling(Math.max(0, ...errorRates.filter((rate) => rate !== null)))
      ),
      integer: false,
      tick: formatPercent,
      value: formatPercent,
    },
    {
      id: "tokens",
      title: "토큰 (total_tokens)",
      values: tokens,
      tone: "series",
      area: true,
      max: niceCeiling(Math.max(0, ...tokens)),
      integer: true,
      tick: formatCompact,
      value: formatCompact,
    },
  ]

  const plotWidth = Math.max(0, width - PLOT_LEFT_PX - RIGHT)
  const xs = starts.map((_, index) =>
    count <= 1
      ? PLOT_LEFT_PX + plotWidth / 2
      : PLOT_LEFT_PX + (plotWidth * index) / (count - 1)
  )
  const labelled = labelledIndexes(count, maxXLabels(width))
  const { active, fromKeyboard, handlers } = useCrosshair(count, {
    left: PLOT_LEFT_PX,
    width: plotWidth,
  })

  const total = requests.reduce((sum, value) => sum + value, 0)
  const at = active === null ? null : points[active]
  // Read out only when the keyboard moved the crosshair, never on a pointer sweep.
  const summary =
    at === null || active === null || !fromKeyboard
      ? ""
      : [
          bucketRangeLabel(starts[active], bucket, tz),
          `요청 ${formatCount(at.requests)}건`,
          `오류율 ${rateText(errorRates[active], "없음(요청 없음)")}`,
          `토큰 ${formatCount(at.total_tokens)}`,
        ].join(", ")

  return (
    <section
      aria-labelledby={titleId}
      data-testid="usage-trends"
      className="flex flex-col gap-3 rounded-lg border bg-card p-4"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <h2 id={titleId} className="text-sm font-semibold">
          추이
        </h2>
        <p className="text-xs text-muted-foreground">
          요청 합계{" "}
          <span data-testid="trend-requests-total" className="tabular-nums">
            {formatCount(total)}
          </span>
          건 · {BUCKET_LABELS[bucket]} 단위 · {tz}
        </p>
      </div>
      <div
        ref={plotRef}
        role="group"
        tabIndex={0}
        aria-label="요청 수, 오류율, 토큰의 추이. 왼쪽·오른쪽 화살표로 구간을 옮기며 값을 읽습니다."
        {...handlers}
        className={cn(
          "relative flex touch-pan-y flex-col gap-1 rounded-md outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
          "transition-opacity motion-reduce:transition-none",
          fetching && "opacity-50"
        )}
      >
        {width > 0 &&
          panels.map((panel) => (
            <LinePanel
              key={panel.id}
              panel={panel}
              xs={xs}
              width={width}
              active={active}
            />
          ))}
        {width > 0 && (
          <svg width={width} height={X_AXIS_HEIGHT_PX} aria-hidden="true">
            {labelled.map((index) => (
              <text
                key={index}
                x={xs[index]}
                y={X_AXIS_HEIGHT_PX - 6}
                textAnchor={index === 0 && count > 1 ? "start" : "middle"}
                className="fill-muted-foreground text-[11px] tabular-nums"
              >
                {bucketLabel(starts[index], bucket, tz)}
              </text>
            ))}
          </svg>
        )}
        {at !== null && active !== null && (
          <div
            aria-hidden="true"
            className="pointer-events-none absolute top-0 z-10 flex flex-col gap-0.5 rounded-md bg-foreground px-2.5 py-2 text-xs text-background shadow-lg"
            style={{
              width: TOOLTIP_WIDTH,
              left: Math.min(
                Math.max(0, xs[active] - TOOLTIP_WIDTH / 2),
                Math.max(0, width - TOOLTIP_WIDTH)
              ),
            }}
          >
            <b className="font-semibold">
              {bucketRangeLabel(starts[active], bucket, tz)}
            </b>
            <span className="tabular-nums">
              요청 {formatCount(at.requests)}건
            </span>
            <span className="tabular-nums">
              오류율{" "}
              {errorRates[active] === null
                ? "— (요청 없음)"
                : `${rateText(errorRates[active], "—")} · 실패 ${formatCount(at.requests - at.successes)}건`}
            </span>
            <span className="tabular-nums">
              토큰 {formatCount(at.total_tokens)}
            </span>
          </div>
        )}
      </div>
      <p aria-live="polite" className="sr-only">
        {summary}
      </p>
      <TrendTable points={points} bucket={bucket} tz={tz} />
    </section>
  )
}

/** "표로 보기": every bucket's numbers. Its own memoised component, so a crosshair move —
 * which re-renders the chart — does not rebuild a row per bucket. */
const TrendTable = React.memo(function TrendTable({
  points,
  bucket,
  tz,
}: {
  points: UsagePoint[]
  bucket: UsageTimeseries["bucket"]
  tz: string
}) {
  return (
    <details className="text-sm">
      <summary className="w-fit cursor-pointer rounded-sm text-muted-foreground outline-none hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50">
        표로 보기
      </summary>
      <div
        role="region"
        aria-label="추이 표"
        tabIndex={0}
        className="mt-2 max-h-72 overflow-auto rounded-md border"
      >
        <table className="w-full text-xs">
          <thead className="sticky top-0 bg-muted text-muted-foreground">
            <tr>
              <th className="px-3 py-2 text-left font-medium">구간</th>
              <th className="px-3 py-2 text-right font-medium">요청</th>
              <th className="px-3 py-2 text-right font-medium">성공</th>
              <th className="px-3 py-2 text-right font-medium">오류율</th>
              <th className="px-3 py-2 text-right font-medium">토큰</th>
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {points.map((point) => (
              <tr key={point.start} className="border-t">
                <td className="px-3 py-1.5">
                  {bucketRangeLabel(new Date(point.start), bucket, tz)}
                </td>
                <td className="px-3 py-1.5 text-right">
                  {formatCount(point.requests)}
                </td>
                <td className="px-3 py-1.5 text-right">
                  {formatCount(point.successes)}
                </td>
                <td className="px-3 py-1.5 text-right">
                  {rateText(errorRatePercent(point), "—")}
                </td>
                <td className="px-3 py-1.5 text-right">
                  {formatCount(point.total_tokens)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  )
})

function LinePanel({
  panel,
  xs,
  width,
  active,
}: {
  panel: Panel
  xs: number[]
  width: number
  active: number | null
}) {
  const base = PANEL_HEIGHT - PAD_BOTTOM
  const y = (value: number) =>
    base -
    ((base - PLOT_PAD_TOP_PX) * value) / Math.max(panel.max, Number.EPSILON)
  const ys = panel.values.map((value) => (value === null ? null : y(value)))
  const last = lastValueIndex(panel.values)
  const lastValue = last < 0 ? null : panel.values[last]
  const lastY = last < 0 ? null : ys[last]
  const stroke =
    panel.tone === "alert" ? "stroke-chart-alert" : "stroke-chart-series"
  const fill = panel.tone === "alert" ? "fill-chart-alert" : "fill-chart-series"
  const line = linePath(xs, ys)
  const area =
    panel.area && last >= 0 && xs.length > 1
      ? `M${xs[0]},${base}${line.replace(/^M/, "L")}L${xs[last]},${base}Z`
      : null
  const activeY = active === null ? null : ys[active]

  return (
    <div className="flex flex-col">
      <span className="text-xs text-muted-foreground">{panel.title}</span>
      <svg width={width} height={PANEL_HEIGHT} aria-hidden="true">
        {axisTicks(panel.max, panel.integer).map((tick) => (
          <g key={tick}>
            <line
              x1={PLOT_LEFT_PX}
              x2={width - RIGHT}
              y1={y(tick)}
              y2={y(tick)}
              className="stroke-chart-grid"
              strokeWidth={1}
              shapeRendering="crispEdges"
            />
            <text
              x={PLOT_LEFT_PX - 6}
              y={y(tick) + 4}
              textAnchor="end"
              className="fill-muted-foreground text-[11px] tabular-nums"
            >
              {panel.tick(tick)}
            </text>
          </g>
        ))}
        {area !== null && <path d={area} className={cn(fill, "opacity-10")} />}
        <path
          d={line}
          fill="none"
          strokeWidth={2}
          strokeLinejoin="round"
          strokeLinecap="round"
          className={stroke}
        />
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
        {/* A value with gaps on both sides draws no line: it gets a dot instead. */}
        {panel.values.map((value, index) =>
          value !== null &&
          index !== last &&
          (index === 0 || panel.values[index - 1] === null) &&
          (index === panel.values.length - 1 ||
            panel.values[index + 1] === null) ? (
            <circle
              key={index}
              cx={xs[index]}
              cy={y(value)}
              r={ISOLATED_RADIUS}
              className={fill}
            />
          ) : null
        )}
        {lastValue !== null && lastY !== null && (
          <>
            <circle
              cx={xs[last]}
              cy={lastY}
              r={END_DOT_RADIUS_PX}
              strokeWidth={2}
              className={cn(fill, "stroke-card")}
            />
            <text
              x={xs[last] + END_DOT_RADIUS_PX + 6}
              y={lastY + 4}
              className="fill-foreground text-xs font-semibold tabular-nums"
            >
              {panel.value(lastValue)}
            </text>
          </>
        )}
        {activeY !== null && activeY !== undefined && active !== null && (
          <circle
            cx={xs[active]}
            cy={activeY}
            r={MARKER_RADIUS_PX}
            strokeWidth={2}
            className={cn(fill, "stroke-card")}
          />
        )}
      </svg>
    </div>
  )
}
