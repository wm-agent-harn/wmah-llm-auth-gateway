import type * as React from "react"
import { CircleAlertIcon } from "lucide-react"

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { ApiError, describeApiError } from "@/lib/api"

/** A refused or failed request, described for the operator. Never echoes request data. `about`
 * comes before the title where the screen does not show which request it was. */
export function ErrorAlert({
  error,
  about,
}: {
  error: unknown
  about?: React.ReactNode
}) {
  if (error instanceof ApiError) {
    const description = describeApiError(error)
    return (
      <Alert
        variant="destructive"
        role="alert"
        data-error-kind={description.kind}
        data-error-code={error.code}
      >
        <CircleAlertIcon />
        <AlertTitle>
          {about}
          {description.title}
        </AlertTitle>
        <AlertDescription>{description.detail}</AlertDescription>
      </Alert>
    )
  }
  return (
    <Alert variant="destructive" role="alert" data-error-kind="client">
      <CircleAlertIcon />
      <AlertTitle>
        {about}
        요청을 처리하지 못했습니다
      </AlertTitle>
      <AlertDescription>
        {error instanceof Error ? error.message : String(error)}
      </AlertDescription>
    </Alert>
  )
}
