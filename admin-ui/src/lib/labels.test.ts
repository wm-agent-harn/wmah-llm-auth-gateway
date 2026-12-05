import { describe, expect, it } from "vitest"

import {
  ACTIONS,
  ACTOR_KINDS,
  EVENT_KINDS,
  KEY_STATUSES,
} from "@/lib/constants"
import {
  ACTION_LABELS,
  ACTOR_KIND_LABELS,
  EVENT_KIND_LABELS,
  KEY_STATUS_LABELS,
  labelOf,
} from "@/lib/labels"

describe("labels", () => {
  it.each([
    [KEY_STATUSES, KEY_STATUS_LABELS],
    [EVENT_KINDS, EVENT_KIND_LABELS],
    [ACTIONS, ACTION_LABELS],
    [ACTOR_KINDS, ACTOR_KIND_LABELS],
  ] as const)("every value the backend writes has one", (values, labels) => {
    expect(Object.keys(labels).sort()).toEqual([...values].sort())
  })

  it("a value this build does not know is shown as it is", () => {
    expect(labelOf(ACTION_LABELS, "issue")).toBe("발급")
    expect(labelOf(ACTION_LABELS, "rotate")).toBe("rotate")
    expect(labelOf(ACTION_LABELS, "toString")).toBe("toString")
  })
})
