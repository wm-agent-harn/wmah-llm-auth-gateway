import * as React from "react"
import { LockKeyholeIcon } from "lucide-react"

import { ErrorAlert } from "@/components/error-alert"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Spinner } from "@/components/ui/spinner"
import { useSessionContext, type SignedOutReason } from "@/session"

const REASON_NOTICE: Record<SignedOutReason, string | null> = {
  initial: null,
  expired: "세션이 만료되었거나 거부되었습니다. 다시 로그인하세요.",
  "signed-out": "로그아웃했습니다.",
}

export function LoginView({ reason }: { reason: SignedOutReason }) {
  const { api, adopt } = useSessionContext()
  const [username, setUsername] = React.useState("")
  const [password, setPassword] = React.useState("")
  const [pending, setPending] = React.useState(false)
  const [error, setError] = React.useState<unknown>(null)

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setPending(true)
    setError(null)
    try {
      const session = await api.signIn(username, password)
      setPassword("")
      adopt(session)
    } catch (caught) {
      setError(caught)
    } finally {
      setPending(false)
    }
  }

  const notice = REASON_NOTICE[reason]
  return (
    <main className="flex min-h-svh items-center justify-center p-4">
      <Card className="w-full max-w-sm">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <LockKeyholeIcon aria-hidden="true" />
            <h1>LAG 관리 로그인</h1>
          </CardTitle>
          <CardDescription>운영자 계정으로 로그인하세요.</CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={submit} className="flex flex-col gap-4">
            {notice && (
              <Alert data-testid="signed-out-notice">
                <AlertDescription>{notice}</AlertDescription>
              </Alert>
            )}
            {error !== null && <ErrorAlert error={error} />}
            <FieldGroup>
              <Field>
                <FieldLabel htmlFor="login-username">운영자</FieldLabel>
                <Input
                  id="login-username"
                  autoComplete="username"
                  value={username}
                  onChange={(event) => setUsername(event.target.value)}
                  required
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="login-password">비밀번호</FieldLabel>
                <Input
                  id="login-password"
                  type="password"
                  autoComplete="current-password"
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  required
                />
              </Field>
            </FieldGroup>
            <Button type="submit" disabled={pending}>
              {pending && <Spinner data-icon="inline-start" />}
              로그인
            </Button>
          </form>
        </CardContent>
      </Card>
    </main>
  )
}
