import * as React from "react"
import { useQuery } from "@tanstack/react-query"
import {
  ChartColumnIcon,
  KeyRoundIcon,
  LogOutIcon,
  ScrollTextIcon,
  UsersIcon,
  type LucideIcon,
} from "lucide-react"

import { ErrorAlert } from "@/components/error-alert"
import { Button } from "@/components/ui/button"
import { EMPTY_KEY_FILTERS } from "@/lib/api"
import { accountsQuery, keyListQuery } from "@/lib/query"
import { routeHref, type Route } from "@/lib/route"
import { cn } from "@/lib/utils"
import { useApi, useSession, useSessionContext } from "@/session"

type NavItem = {
  label: string
  route: Route
  icon: LucideIcon
}

const NAV: NavItem[] = [
  { label: "키", route: { name: "keys" }, icon: KeyRoundIcon },
  { label: "콘솔 계정", route: { name: "accounts" }, icon: UsersIcon },
  { label: "감사", route: { name: "audit" }, icon: ScrollTextIcon },
  { label: "사용량", route: { name: "usage" }, icon: ChartColumnIcon },
]

/** How many keys and console accounts there are, for the menu. Read with the very queries
 * the key list (unfiltered) and the account list use, so a screen and the menu share one
 * cache entry and one request, and a change either makes shows in both. */
function useNavCounts(): Partial<Record<Route["name"], number>> {
  const api = useApi()
  const keys = useQuery(keyListQuery(api, EMPTY_KEY_FILTERS))
  const accounts = useQuery(accountsQuery(api))
  return {
    keys: keys.data?.keys.length,
    accounts: accounts.data?.accounts.length,
  }
}

function NavLink({
  item,
  active,
  count,
}: {
  item: NavItem
  active: boolean
  count: number | undefined
}) {
  const Icon = item.icon
  return (
    <a
      href={routeHref(item.route)}
      aria-current={active ? "page" : undefined}
      className={cn(
        "flex min-h-10 items-center gap-2.5 rounded-md px-2.5 text-sm outline-none hover:bg-sidebar-accent hover:text-sidebar-accent-foreground focus-visible:ring-3 focus-visible:ring-sidebar-ring",
        active && "bg-sidebar-accent font-medium text-sidebar-accent-foreground"
      )}
    >
      <Icon aria-hidden="true" className="size-4 shrink-0" />
      {item.label}
      {count !== undefined && (
        <span className="ml-auto text-xs text-sidebar-muted tabular-nums">
          <span className="sr-only">, </span>
          {count}
          <span className="sr-only">개</span>
        </span>
      )}
    </a>
  )
}

/**
 * A dark sidebar from md up; below it the same block is a compact top bar whose menu wraps
 * onto its own line, so nothing widens a narrow screen. One element serves both, so the
 * operator name and sign-out exist once.
 */
export function AppShell({
  route,
  children,
}: {
  route: Route
  children: React.ReactNode
}) {
  const session = useSession()
  const { signOut } = useSessionContext()
  const counts = useNavCounts()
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
    <div className="min-h-svh md:grid md:grid-cols-[13rem_minmax(0,1fr)]">
      {/* The header fills its grid column, however long the page; what it holds stays in
          view while the page scrolls. */}
      <header className="bg-sidebar text-sidebar-foreground">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2 md:sticky md:top-0 md:h-svh md:flex-col md:flex-nowrap md:items-stretch md:gap-4 md:overflow-y-auto md:px-3 md:py-4">
          <a
            href={routeHref({ name: "keys" })}
            className="flex min-h-10 items-center gap-2 rounded-md px-1 font-semibold text-white outline-none focus-visible:ring-3 focus-visible:ring-sidebar-ring md:px-2.5"
          >
            <KeyRoundIcon aria-hidden="true" className="size-4" />
            LAG 관리
          </a>
          <div className="ml-auto flex min-w-0 items-center gap-1 md:order-last md:mt-auto md:ml-0 md:flex-col md:items-stretch md:gap-2 md:border-t md:border-sidebar-border md:pt-3">
            <span
              className="truncate px-1 text-sm md:px-2.5"
              data-testid="signed-in-user"
            >
              {session.username}
            </span>
            <Button
              variant="ghost"
              onClick={handleSignOut}
              className="text-sidebar-foreground hover:bg-sidebar-accent hover:text-sidebar-accent-foreground focus-visible:ring-sidebar-ring md:justify-start"
            >
              <LogOutIcon data-icon="inline-start" />
              로그아웃
            </Button>
          </div>
          <nav
            aria-label="주 메뉴"
            className="flex w-full flex-wrap gap-1 md:flex-col md:flex-nowrap"
          >
            {NAV.map((item) => (
              <NavLink
                key={item.label}
                item={item}
                active={route.name === item.route.name}
                count={counts[item.route.name]}
              />
            ))}
          </nav>
        </div>
      </header>
      <main className="mx-auto flex w-full max-w-7xl min-w-0 flex-col gap-4 p-4 md:p-6">
        {signOutError !== null && <ErrorAlert error={signOutError} />}
        {children}
      </main>
    </div>
  )
}
