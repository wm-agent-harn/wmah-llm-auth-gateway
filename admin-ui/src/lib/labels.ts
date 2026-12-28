// What the operator reads for the values the backend writes. The raw values stay the
// contract (constants.ts); these are only how they are shown.

import type { KeyStatus } from "@/lib/api-types"
import type { ACTIONS, ACTOR_KINDS, EVENT_KINDS } from "@/lib/constants"

export const KEY_STATUS_LABELS: Record<KeyStatus, string> = {
  active: "활성",
  revoked: "폐기됨",
  expired: "만료됨",
  superseded: "교체됨",
}

export const EVENT_KIND_LABELS: Record<(typeof EVENT_KINDS)[number], string> = {
  proxy_usage: "프록시 사용",
  admin_lifecycle: "키 관리",
  console_lifecycle: "콘솔 계정 관리",
  model_lifecycle: "모델 관리",
  ledger_gap: "기록 누락",
}

export const ACTION_LABELS: Record<(typeof ACTIONS)[number], string> = {
  issue: "발급",
  revoke: "폐기",
  supersede: "교체",
  create: "계정 생성",
  reset: "비밀번호 리셋",
  delete: "계정 삭제",
  offboard: "오프보딩",
  add: "모델 추가",
  update: "모델 수정",
  stop: "모델 중지",
  resume: "모델 다시 제공",
  import: "모델 가져오기",
}

export const ACTOR_KIND_LABELS: Record<(typeof ACTOR_KINDS)[number], string> = {
  admin_ui: "관리 앱",
  bootstrap_admin_bearer: "관리 bearer",
  console_user: "콘솔 사용자",
  gateway_start: "게이트웨이 시작",
}

/** The label of a known value; a value this build does not know (a newer backend) is shown
 * as it is. */
export function labelOf(labels: Record<string, string>, value: string): string {
  return Object.hasOwn(labels, value) ? labels[value] : value
}
