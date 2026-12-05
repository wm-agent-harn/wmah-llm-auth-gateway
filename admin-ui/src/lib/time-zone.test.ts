import { describe, expect, it } from "vitest"

import { ianaTimeZone } from "@/lib/time-zone"

describe("ianaTimeZone", () => {
  it("keeps an IANA name as it is", () => {
    expect(ianaTimeZone("Asia/Seoul")).toBe("Asia/Seoul")
    expect(ianaTimeZone("UTC")).toBe("UTC")
  })

  it("names a whole-hour offset by its Etc zone, sign inverted", () => {
    expect(ianaTimeZone("+00:00")).toBe("UTC")
    expect(ianaTimeZone("-00:00")).toBe("UTC")
    expect(ianaTimeZone("+09:00")).toBe("Etc/GMT-9")
    expect(ianaTimeZone("-05:00")).toBe("Etc/GMT+5")
  })

  it("has no name for an offset that is not whole hours", () => {
    expect(ianaTimeZone("+05:30")).toBeNull()
  })
})
