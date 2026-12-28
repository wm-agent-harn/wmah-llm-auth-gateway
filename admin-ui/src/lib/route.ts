// Hash routes. The backend serves the build as static files, which answers a deep path such
// as /accounts with a 404 — so the route lives after the `#`. A route names a screen only;
// never a key, a password or a search.

import { useSyncExternalStore } from "react"

export type Route =
  | { name: "keys" }
  | { name: "accounts" }
  | { name: "models" }
  | { name: "audit" }
  | { name: "usage" }

export function parseRoute(hash: string): Route {
  const [head] = hash.replace(/^#\/?/, "").split("/")
  switch (head) {
    case "accounts":
      return { name: "accounts" }
    case "models":
      return { name: "models" }
    case "audit":
      return { name: "audit" }
    case "usage":
      return { name: "usage" }
    default:
      return { name: "keys" }
  }
}

export function routeHref(route: Route): string {
  return `#/${route.name}`
}

function subscribe(onChange: () => void): () => void {
  window.addEventListener("hashchange", onChange)
  return () => window.removeEventListener("hashchange", onChange)
}

export function useHash(): string {
  return useSyncExternalStore(subscribe, () => window.location.hash)
}
