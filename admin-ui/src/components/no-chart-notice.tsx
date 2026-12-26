/** Why an applied search shows no chart: the browser's zone has no IANA name to align the
 * buckets in, or the period holds more buckets than the backend draws. */
export function NoChartNotice({ timeZone }: { timeZone: string | null }) {
  return (
    <p role="status" className="text-sm text-muted-foreground">
      {timeZone === null
        ? "그래프 표시 불가 · 지원하지 않는 시간대"
        : "그래프 표시 불가 · 기간을 줄이세요"}
    </p>
  )
}
