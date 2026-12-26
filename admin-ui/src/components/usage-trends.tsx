import * as React from "react"

import { useCrosshair } from "@/hooks/use-crosshair"
import { useElementWidth } from "@/hooks/use-element-width"
import type { Period } from "@/lib/api"
import type { UsagePoint, UsageTimeseries } from "@/lib/api-types"
import {
  averagePerBucket,
  axisTicks,
  bucketLabel,
  bucketRangeLabel,
  bucketsKey,
  errorRatePercent,
  lastValueIndex,
  linePath,
  niceCeiling,
  peakIndex,
  usageTotals,
} from "@/lib/charts"
import {
  END_DOT_RADIUS_PX,
  fittingLabels,
  labelWidth,
  MARKER_RADIUS_PX,
  X_AXIS_HEIGHT_PX,
} from "@/lib/chart-geometry"
import {
  formatAverage,
  formatCompact,
  formatCount,
  formatPercent,
  formatShort,
} from "@/lib/format"
import { cn } from "@/lib/utils"

// Drawing geometry of these charts only, in CSS pixels.
const PLOT_HEIGHT = 140
const PAD_TOP = 10
const BASE = PLOT_HEIGHT - X_AXIS_HEIGHT_PX
const TICK_GAP = 6
const ISOLATED_RADIUS = 2.5

/** A trend as it was read, with the period it was read for: the last period's trend stays on
 * screen while a new one loads, and its averages are over its own period. */
export type UsageTrend = UsageTimeseries & { period: Period }

type Measure = {
  id: string
  title: string
  total: string
  note: string
  values: (number | null)[]
  // The whole reading of a bucket, for the tooltip.
  reading: (index: number) => string
  tone: Tone
  area: boolean
  axisMax: number
  // A count axis: whole-number ticks only.
  integer: boolean
  tick: (value: number) => string
}

type Tone = "series" | "alert"
// Literal class names per colour, so Tailwind sees each one.
const FILL: Record<Tone, string> = {
  series: "fill-chart-series",
  alert: "fill-chart-alert",
}
const STROKE: Record<Tone, string> = {
  series: "stroke-chart-series",
  alert: "stroke-chart-alert",
}

/** An error rate, or `none` for a bucket without requests. */
function rateText(rate: number | null, none: string): string {
  return rate === null ? none : formatPercent(rate)
}

/** The three measures of a trend: what each card says and draws. */
function usageMeasures({ points, bucket, tz, period }: UsageTrend): Measure[] {
  const requests = points.map((point) => point.requests)
  const errorRates = points.map(errorRatePercent)
  const tokens = points.map((point) => point.total_tokens)
  const total = usageTotals(points)
  const failures = total.requests - total.successes
  const average = averagePerBucket(total.requests, period, bucket)
  const worst = peakIndex(errorRates)
  const noRequests = "요청 없음"
  return [
    {
      id: "requests",
      title: "요청 수",
      total: formatCount(total.requests),
      note: `${bucket === "hour" ? "시간" : "일"}평균 ${formatAverage(average)}건`,
      values: requests,
      reading: (index) => `${formatCount(requests[index])}건`,
      tone: "series",
      area: true,
      axisMax: niceCeiling(Math.max(0, ...requests)),
      integer: true,
      tick: formatCompact,
    },
    {
      id: "error-rate",
      title: "오류율",
      total: rateText(errorRatePercent(total), "—"),
      note:
        total.requests === 0
          ? noRequests
          : failures === 0
            ? "실패 없음"
            : `실패 ${formatCount(failures)}건 · 최고 ${rateText(errorRates[worst], "—")} (${bucketLabel(new Date(points[worst].start), bucket, tz)})`,
      values: errorRates,
      reading: (index) =>
        errorRates[index] === null
          ? `— (${noRequests})`
          : `${rateText(errorRates[index], "—")} · 실패 ${formatCount(points[index].requests - points[index].successes)}건`,
      tone: "alert",
      area: false,
      axisMax: Math.min(
        100,
        niceCeiling(Math.max(0, ...errorRates.filter((rate) => rate !== null)))
      ),
      integer: false,
      tick: formatPercent,
    },
    {
      id: "tokens",
      title: "토큰",
      total: formatShort(total.total_tokens),
      note:
        total.requests === 0
          ? noRequests
          : `요청당 ${formatAverage(total.total_tokens / total.requests)}`,
      values: tokens,
      reading: (index) => formatCount(tokens[index]),
      tone: "series",
      area: true,
      axisMax: niceCeiling(Math.max(0, ...tokens)),
      integer: true,
      tick: formatCompact,
    },
  ]
}

/** Where the buckets are at a width, alike in all three plots: `left` is the room for the
 * widest y tick label, and the last bucket keeps room for its x label. */
type Layout = { width: number; left: number; xs: number[]; xLabelWidth: number }

function plotLayout(
  measures: readonly Measure[],
  xLabels: readonly string[],
  width: number
): Layout {
  const count = xLabels.length
  const xLabelWidth = Math.max(0, ...xLabels.map(labelWidth))
  const left =
    TICK_GAP +
    Math.ceil(
      Math.max(
        ...measures.flatMap(({ axisMax, integer, tick }) =>
          axisTicks(axisMax, integer).map((value) => labelWidth(tick(value)))
        )
      )
    )
  const right = width - Math.max(END_DOT_RADIUS_PX, xLabelWidth / 2)
  const xs = Array.from({ length: count }, (_, index) =>
    count === 1
      ? (left + right) / 2
      : left + ((right - left) * index) / (count - 1)
  )
  return { width, left, xs, xLabelWidth }
}

/**
 * The applied period's proxy outcomes, one card per measure — requests, error rate, tokens —
 * each with the period's total and its values per bucket on an axis of its own (never a dual
 * axis). One crosshair runs through all three: it follows the pointer over any of them or,
 * with the group focused, the arrow keys, and each card's tooltip reads its value of that
 * bucket. The numbers are also in "표로 보기".
 */
export function UsageTrends({
  data,
  fetching,
}: {
  data: UsageTrend
  fetching: boolean
}) {
  // The cards are equally wide, so the first plot's width is every plot's.
  const [plotRef, width] = useElementWidth<HTMLDivElement>()
  const { points, bucket, tz } = data
  const count = points.length
  const starts = points.map((point) => new Date(point.start))
  const xLabels = starts.map((start) => bucketLabel(start, bucket, tz))
  const measures = usageMeasures(data)
  const layout = width > 0 ? plotLayout(measures, xLabels, width) : null
  const first = layout?.xs[0] ?? 0
  const { active, fromKeyboard, handlers } = useCrosshair(count, {
    left: first,
    width: (layout?.xs.at(-1) ?? 0) - first,
  })
  const { onPointerMove, onPointerLeave, ...groupHandlers } = handlers

  const at = active === null ? null : points[active]
  // Read out only when the keyboard moved the crosshair, never on a pointer sweep.
  const summary =
    at === null || active === null || !fromKeyboard
      ? ""
      : [
          bucketRangeLabel(starts[active], bucket, tz),
          `요청 ${formatCount(at.requests)}건`,
          `오류율 ${rateText(errorRatePercent(at), "없음(요청 없음)")}`,
          `토큰 ${formatCount(at.total_tokens)}`,
        ].join(", ")

  return (
    <section
      aria-label="추이"
      data-testid="usage-trends"
      className="flex flex-col gap-3"
    >
      <div
        role="group"
        tabIndex={0}
        aria-label="요청 수, 오류율, 토큰의 추이. 왼쪽·오른쪽 화살표로 구간을 옮기며 값을 읽습니다."
        {...groupHandlers}
        className={cn(
          "grid gap-4 rounded-lg outline-none focus-visible:ring-2 focus-visible:ring-ring lg:grid-cols-3",
          "transition-opacity duration-(--motion-fast) ease-(--motion-ease-standard) motion-reduce:transition-none",
          fetching && "opacity-50"
        )}
      >
        {measures.map((measure, index) => (
          <div
            key={measure.id}
            className="flex min-w-0 flex-col gap-1 card-surface px-5 pt-4.5 pb-3.5"
          >
            <h2 className="text-[0.8rem] font-medium text-muted-foreground">
              {measure.title}
            </h2>
            <p
              data-testid={`trend-${measure.id}-total`}
              className="text-[1.75rem] leading-[2.125rem] font-semibold"
            >
              {measure.total}
            </p>
            <p className="text-xs text-muted-foreground">{measure.note}</p>
            <div
              ref={index === 0 ? plotRef : undefined}
              data-plot={measure.id}
              onPointerMove={onPointerMove}
              onPointerLeave={onPointerLeave}
              className="relative mt-2.5 touch-pan-y"
              style={{ height: PLOT_HEIGHT }}
            >
              {layout !== null && (
                <MeasurePlot
                  measure={measure}
                  layout={layout}
                  drawKey={bucketsKey(points)}
                  xLabels={xLabels}
                  active={active}
                />
              )}
              {layout !== null && active !== null && (
                // Held inside the plot by its own width: its left edge at the first bucket,
                // its right edge at the last.
                <div
                  aria-hidden="true"
                  className="pointer-events-none absolute bottom-full z-10 rounded-md bg-foreground px-2.5 py-1.5 text-xs whitespace-nowrap text-background tabular-nums shadow-lg"
                  style={{
                    left: layout.xs[active],
                    transform: `translateX(${(-100 * layout.xs[active]) / layout.width}%)`,
                  }}
                >
                  <b className="font-semibold">
                    {bucketRangeLabel(starts[active], bucket, tz)}
                  </b>{" "}
                  {measure.reading(active)}
                </div>
              )}
            </div>
          </div>
        ))}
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
      <summary className="w-fit cursor-pointer rounded-sm text-muted-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring">
        표로 보기
      </summary>
      <div
        role="region"
        aria-label="추이 표"
        tabIndex={0}
        className="mt-2 max-h-72 overflow-auto card-surface [details[open]>&]:appear"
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

/** One measure's values per bucket, as `layout` says to draw them. */
function MeasurePlot({
  measure,
  layout,
  drawKey,
  xLabels,
  active,
}: {
  measure: Measure
  layout: Layout
  drawKey: string
  xLabels: string[]
  active: number | null
}) {
  const { width, left, xs, xLabelWidth } = layout
  const y = (value: number) =>
    BASE - ((BASE - PAD_TOP) * value) / measure.axisMax

  return (
    <svg width={width} height={PLOT_HEIGHT} aria-hidden="true">
      {axisTicks(measure.axisMax, measure.integer).map((tick) => (
        <g key={tick}>
          <line
            x1={left}
            x2={width}
            y1={y(tick)}
            y2={y(tick)}
            className="stroke-chart-grid"
            strokeWidth={1}
            shapeRendering="crispEdges"
          />
          <text
            x={left - TICK_GAP}
            y={y(tick) + 4}
            textAnchor="end"
            className="fill-muted-foreground text-[11px]"
          >
            {measure.tick(tick)}
          </text>
        </g>
      ))}
      <LineMarks
        key={drawKey}
        measure={measure}
        xs={xs}
        y={y}
        active={active}
      />
      {fittingLabels(xs, xLabelWidth, width).map((index) => (
        <text
          key={index}
          x={xs[index]}
          y={PLOT_HEIGHT - 6}
          textAnchor="middle"
          className="fill-muted-foreground text-[11px]"
        >
          {xLabels[index]}
        </text>
      ))}
    </svg>
  )
}

function LineMarks({
  measure: { values, tone, area },
  xs,
  y,
  active,
}: {
  measure: Measure
  xs: number[]
  y: (value: number) => number
  active: number | null
}) {
  const ys = values.map((value) => (value === null ? null : y(value)))
  const last = lastValueIndex(values)
  const fill = FILL[tone]
  const line = linePath(xs, ys)
  const dot = (index: number | null, radius: number) => {
    const cy = index === null ? null : (ys[index] ?? null)
    return cy === null ? null : (
      <circle
        cx={xs[index!]}
        cy={cy}
        r={radius}
        strokeWidth={2}
        className={cn(fill, "stroke-card")}
      />
    )
  }
  return (
    <>
      <g className="chart-reveal">
        {area && last >= 0 && (
          <path
            d={`M${xs[0]},${BASE}${line.replace(/^M/, "L")}L${xs[last]},${BASE}Z`}
            className={cn(fill, "opacity-10")}
          />
        )}
        <path
          d={line}
          fill="none"
          strokeWidth={2}
          strokeLinejoin="round"
          strokeLinecap="round"
          className={STROKE[tone]}
        />
        {/* A value with gaps on both sides draws no line: it gets a dot instead. */}
        {ys.map((cy, index) =>
          cy !== null &&
          index !== last &&
          (ys[index - 1] ?? null) === null &&
          (ys[index + 1] ?? null) === null ? (
            <circle
              key={index}
              cx={xs[index]}
              cy={cy}
              r={ISOLATED_RADIUS}
              className={fill}
            />
          ) : null
        )}
        {dot(last, END_DOT_RADIUS_PX)}
      </g>
      {active !== null && (
        <line
          x1={xs[active]}
          x2={xs[active]}
          y1={PAD_TOP - 4}
          y2={BASE}
          strokeWidth={1}
          className="stroke-foreground/45"
          shapeRendering="crispEdges"
        />
      )}
      {dot(active, MARKER_RADIUS_PX)}
    </>
  )
}
