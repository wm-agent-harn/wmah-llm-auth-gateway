/** Why an applied search shows no chart: the browser's zone has no IANA name to align the
 * buckets in, or the period holds more buckets than the backend draws. */
export function NoChartNotice({ timeZone }: { timeZone: string | null }) {
  return (
    <p role="status" className="text-sm text-muted-foreground">
      {timeZone === null
        ? "이 브라우저의 시간대는 정시 단위가 아닌 고정 오프셋이라 이름(IANA)이 없습니다. 그래서 그래프를 그리지 않습니다. 표는 그대로입니다."
        : "기간이 너무 길어 그래프는 그리지 않습니다. 기간을 줄이면 볼 수 있습니다."}
    </p>
  )
}
