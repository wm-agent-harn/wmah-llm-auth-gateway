import { describe, expect, it } from "vitest"

import { parseRoute, routeHref, type Route } from "@/lib/route"

describe("routes", () => {
  const routes: Route[] = [
    { name: "keys" },
    { name: "accounts" },
    { name: "models" },
    { name: "audit" },
    { name: "usage" },
  ]

  it.each(routes)("$name round-trips through its href", (route) => {
    expect(parseRoute(routeHref(route))).toEqual(route)
  })

  it.each(["", "#", "#/", "#/unknown", "#/keys/lag_sk_abc"])(
    "%s opens the key screen",
    (hash) => {
      expect(parseRoute(hash)).toEqual({ name: "keys" })
    }
  )
})
