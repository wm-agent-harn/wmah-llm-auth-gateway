// The developer console's browser lane (#81): its settings, its test-only values, and the
// running lane as global setup hands it to the workers.
//
// The lane is the real gateway (`uv run uvicorn --factory llm_auth_gateway.app:create_app`)
// over a disposable docker Redis, driven by Chromium at `/console`. It stands on the docker,
// Redis and process plumbing both lanes share (../e2e-shared/), and on nothing of the admin
// app's: no import from ../e2e or ../src (#83), so the gateway's own console is never tested
// through a separate product. It needs no PostgreSQL, no migration and no UI build. It lives
// outside ../e2e because playwright.config.ts collects every spec there for the admin lane.
//
// LAG_CONSOLE_REQUIRE_E2E works like LAG_ADMIN_REQUIRE_E2E: '1' turns a missing docker,
// browser or uv into a failure; '0' or unset lets `npm run e2e:console` report the lane as
// skipped; anything else is refused.

import { resolve } from "node:path"

import { UI_ROOT } from "../e2e-shared/lane.ts"

export const CONSOLE_REQUIRE_E2E_ENV = "LAG_CONSOLE_REQUIRE_E2E"
// Set by global setup for the test workers: the running lane, as JSON. It carries the
// lane's admin token, which lives in this process tree's environment and nowhere on disk.
export const CONSOLE_LANE_STATE_ENV = "LAG_CONSOLE_E2E_LANE"
export const CONSOLE_CONFIG = resolve(UI_ROOT, "playwright.console.config.ts")
// Every container a run starts carries this label key, with the run's own id as its value:
// the run removes its containers by that label, and a concurrent run's stay untouched. The
// admin lane's containers carry lag-admin-ui-e2e=1 (admin-ui/README.md lists both).
export const CONSOLE_CONTAINER_LABEL = "lag-console-e2e"
// Playwright's output directory for this lane (#83): failure artifacts such as
// error-context.md hold the page's text, and with it the run's throwaway secrets. It is a
// directory of the run's own under the system temp dir, never admin-ui/test-results/: global
// teardown deletes the artifacts, and the runner the directory (playwright.console.config.ts).
export const CONSOLE_OUTPUT_DIR_ENV = "LAG_CONSOLE_E2E_OUTPUT_DIR"
export const CONSOLE_OUTPUT_DIR_PREFIX = "lag-console-e2e-results-"

// --- the gateway ------------------------------------------------------------------------------

// Every variable the gateway reads (config.py, env_prefix LAG_): cleared from the inherited
// environment so a developer's own settings cannot leak into the lane.
export const GATEWAY_ENV_PREFIX = "LAG_"
// The gateway listens on the loopback address; the browser reaches it as localhost, which is
// a secure context over plain http, so the Secure session cookie is kept and
// navigator.clipboard exists.
export const LOOPBACK_HOST = "127.0.0.1"
export const BROWSER_HOST = "localhost"
export const CONSOLE_KEY_PREFIX = "lagconsolee2e"
// Nothing in the lane calls the provider; the gateway only needs a timeout to start.
export const UPSTREAM_TIMEOUT_SECONDS = 5
export const GATEWAY_LOG = "gateway.log"
// Byte length of each generated secret (provider key, pepper, admin token) before encoding.
export const GENERATED_SECRET_BYTES = 32
// The gateway's expiring-soon threshold (page.py), read from the package the lane runs rather
// than written here again: the lane checks the page against the gateway's own number.
export const EXPIRING_SOON_CONSTANT = "CONSOLE_EXPIRING_SOON_DAYS"
export const EXPIRING_SOON_MODULE = "llm_auth_gateway.page"
// The structural prefixes of the three secret kinds a console run handles: gateway keys,
// console session ids and temporary passwords (logging.py redacts each by this shape).
export const SECRET_PREFIXES = ["lag_sk_", "lag_cs_", "lag_tp_"] as const
// What follows a prefix in a real value (logging.py's patterns), as a regex fragment.
export const SECRET_VALUE_CHARS = "[A-Za-z0-9_-]+"

// --- console paths and the page's fixed words ---------------------------------------------------

export const CONSOLE_PATH = "/console"
export const HEALTH_PATH = "/healthz"
export const CONSOLE_SESSION_PATH = `${CONSOLE_PATH}/session`
export const CONSOLE_KEYS_PATH = `${CONSOLE_PATH}/keys`
export const CONSOLE_LOGOUT_PATH = `${CONSOLE_PATH}/logout`
export const CONSOLE_PASSWORD_PATH = `${CONSOLE_PATH}/password`
export const ADMIN_CONSOLE_USERS_PATH = "/admin/console/users"
export const JSON_MEDIA_TYPE = "application/json"
export const ADMIN_SECRETS_PATH = "/admin/secrets"
// What every console answer but the page and its fonts carries (routers/console.py, #83).
export const NO_STORE = "no-store"
// What the page's CSP header adds to the policy its meta element carries: the one directive a
// meta CSP cannot hold (page.py CONSOLE_PAGE_HEADER_CSP, #83).
export const FRAME_ANCESTORS_NONE = "frame-ancestors 'none'"
export const META_CSP = 'meta[http-equiv="Content-Security-Policy"]'

export const SESSION_ENDED =
  "session이 더 이상 유효하지 않습니다. 다시 로그인하세요."
export const LOGOUT_PENDING = "로그아웃하는 중입니다."
export const LOGOUT_FAILED =
  "로그아웃하지 못했습니다. session이 아직 유효할 수 있으니 다시 시도하세요."
// What the page says when a sign-in is refused (page.py).
export const LOGIN_FAILED = "로그인에 실패했습니다."
export const COPY_LABEL = "복사"
export const COPIED_LABEL = "복사됨"
export const COPIED = "secret을 클립보드에 복사했습니다."
export const REVOKED_LABEL = "폐기됨"
export const ACTIVE_LABEL = "활성"
export const EXPIRING_LABEL = "만료 임박"
export const revokedSentence = (kid: string) => `key를 폐기했습니다: ${kid}.`
export const revokeButtonName = (kid: string) => `key 폐기: ${kid}`

// The page's two show-password switches, by id. Its password inputs are not listed: each spec
// reads them from the page it opened (fixtures.ts, passwordFields).
export const PASSWORD_SWITCHES = [
  "login-show-password",
  "change-show-passwords",
] as const

// --- the running lane ---------------------------------------------------------------------

export type ConsoleLaneState = {
  // http://<BROWSER_HOST>:<port>, the one origin the gateway accepts on the console.
  origin: string
  // http://<LOOPBACK_HOST>:<port>, for the lane's own admin calls from Node.
  direct: string
  adminToken: string
  log: string
  // The lane's own Redis, for a spec that makes it fail for real (logout.spec.ts).
  redisUrl: string
  // The gateway's CONSOLE_EXPIRING_SOON_DAYS, as the package the lane runs holds it.
  expiringSoonDays: number
}

export function consoleLaneState(): ConsoleLaneState {
  const raw = process.env[CONSOLE_LANE_STATE_ENV]
  if (!raw)
    throw new Error(
      `${CONSOLE_LANE_STATE_ENV} is unset — run the lane through playwright's global setup`
    )
  return JSON.parse(raw) as ConsoleLaneState
}
