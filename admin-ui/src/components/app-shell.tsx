import * as React from "react"
import { LogOutIcon, ShieldIcon } from "lucide-react"

import { ErrorAlert } from "@/components/error-alert"
import { Button } from "@/components/ui/button"
import { Separator } from "@/components/ui/separator"
import { routeHref, type Route } from "@/lib/route"
import { cn } from "@/lib/utils"
import { useSession, useSessionContext } from "@/session"

const NAV: { label: string; route: Route }[] = [
  { label: "키", route: { name: "keys" } },
  { label: "콘솔 계정", route: { name: "accounts" } },
  { label: "감사", route: { name: "audit" } },
  { label: "사용량", route: { name: "usage" } },
]

export function AppShell({
  route,
  children,
}: {
  route: Route
  children: React.ReactNode
}) {
  const session = useSession()
  const { signOut } = useSessionContext()
  const [signOutError, setSignOutError] = React.useState<unknown>(null)

  async function handleSignOut() {
    setSignOutError(null)
    try {
      await signOut()
    } catch (caught) {
      setSignOutError(caught)
    }
  }

  return (
    <div className="flex min-h-svh flex-col">
      <header className="border-b bg-background">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-3 px-4 py-3">
          <a
            href={routeHref({ name: "keys" })}
            className="flex items-center gap-2 font-medium"
          >
            <ShieldIcon aria-hidden="true" />
            LAG 관리
          </a>
          <Separator orientation="vertical" className="h-5" />
          <nav aria-label="주 메뉴" className="flex items-center gap-1">
            {NAV.map((item) => {
              const active = route.name === item.route.name
              return (
                <a
                  key={item.label}
                  href={routeHref(item.route)}
                  aria-current={active ? "page" : undefined}
                  className={cn(
                    "rounded-md px-2 py-1 text-sm hover:bg-muted",
                    active
                      ? "bg-muted font-medium text-foreground"
                      : "text-muted-foreground"
                  )}
                >
                  {item.label}
                </a>
              )
            })}
          </nav>
          <div className="ml-auto flex items-center gap-2">
            <span className="text-sm" data-testid="signed-in-user">
              {session.username}
            </span>
            <Button variant="ghost" size="sm" onClick={handleSignOut}>
              <LogOutIcon data-icon="inline-start" />
              로그아웃
            </Button>
          </div>
        </div>
      </header>
      <main className="mx-auto flex w-full max-w-6xl flex-1 flex-col gap-4 p-4">
        {signOutError !== null && <ErrorAlert error={signOutError} />}
        {children}
      </main>
    </div>
  )
}
