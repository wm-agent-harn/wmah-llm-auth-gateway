import * as React from "react"
import { QueryClientProvider } from "@tanstack/react-query"

import { AppShell } from "@/components/app-shell"
import { ErrorAlert } from "@/components/error-alert"
import { Spinner } from "@/components/ui/spinner"
import { Toaster } from "@/components/ui/toast"
import { TOAST_TIMEOUT_MS } from "@/lib/constants"
import { createQueryClient } from "@/lib/query"
import { parseRoute, useHash, type Route } from "@/lib/route"
import { SessionProvider, useSessionContext } from "@/session"
import { AccountsView } from "@/views/accounts"
import { AuditView } from "@/views/audit"
import { KeysView } from "@/views/keys"
import { LoginView } from "@/views/login"
import { ModelsView } from "@/views/models"
import { UsageView } from "@/views/usage"

function Screen({ route }: { route: Route }) {
  switch (route.name) {
    case "keys":
      return <KeysView />
    case "accounts":
      return <AccountsView />
    case "models":
      return <ModelsView />
    case "audit":
      return <AuditView />
    case "usage":
      return <UsageView />
  }
}

function Root() {
  const { state } = useSessionContext()
  const route = parseRoute(useHash())
  switch (state.status) {
    case "loading":
      return (
        <div className="flex min-h-svh items-center justify-center gap-2 text-sm text-muted-foreground">
          <Spinner /> 세션 확인 중
        </div>
      )
    case "failed":
      return (
        <main className="mx-auto max-w-md p-4">
          <ErrorAlert error={state.error} />
        </main>
      )
    case "signed-out":
      return <LoginView reason={state.reason} />
    case "signed-in":
      return (
        <AppShell route={route}>
          {/* Keyed by the route so leaving a screen drops its local state — an open
              dialog, and with it a raw key or temporary password it was showing. */}
          <div key={route.name} className="min-w-0 appear">
            <Screen route={route} />
          </div>
        </AppShell>
      )
  }
}

export function App() {
  const [queryClient] = React.useState(createQueryClient)
  return (
    <QueryClientProvider client={queryClient}>
      <Toaster timeout={TOAST_TIMEOUT_MS}>
        <SessionProvider queryClient={queryClient}>
          <Root />
        </SessionProvider>
      </Toaster>
    </QueryClientProvider>
  )
}

export default App
