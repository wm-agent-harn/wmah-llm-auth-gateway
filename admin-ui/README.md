# admin-ui

The LAG admin app's operator UI (#65): Vite + React + TypeScript + shadcn/ui. The backend
(`wmah-lag-admin`, extra `admin`) serves the build from `LAG_ADMIN_UI_DIST` at the root of
its own origin.

| Command | What it does |
|---|---|
| `npm ci` | Install from the committed lockfile |
| `npm run build` | Typecheck, then build into `dist/` (not committed) |
| `npm run typecheck` · `npm run lint` | `tsc -b` · ESLint |
| `npm test` | Unit tests (Vitest) on the pure functions in `src/lib/` |
| `npm run e2e` | The browser lane (Playwright): real backend, docker Redis and docker PostgreSQL |
| `npm run e2e:console` | The developer console's browser lane (`console-e2e/`): the real gateway over docker Redis, driven at `/console` |
| `npm run dev` | Vite dev server; set `LAG_ADMIN_DEV_BACKEND=http://127.0.0.1:<LAG_ADMIN_PORT>` to forward `/api` and `/auth` to a running backend |

The E2E lane needs docker, `uv`, the Playwright chromium build and wmah-data's
`V003__lag_audit_schema.sql` (`../wmah-data/migration`, or `WMAH_DATA_MIGRATION_DIR`).
Without one of them `npm run e2e` reports the lane as SKIPPED and exits 0;
`LAG_ADMIN_REQUIRE_E2E=1` makes that a failure. The lane judges every write by the usage
stream (`<prefix>:usage:stream`): actor `{kind: admin_ui, id: <operator>}` and the app's
own route.

The console lane (#81) shares this toolchain and the docker, Redis and process helpers in
`e2e/`, and has its own config (`playwright.console.config.ts`), global setup, runner and
flag, so neither lane collects the other's specs. It starts the
gateway with `uv run uvicorn --factory llm_auth_gateway.app:create_app` over a docker Redis,
with a provider key, pepper and admin token generated for the run and never written to disk,
and makes its console accounts and keys through the gateway's admin API. It needs docker,
`uv` and the Playwright chromium build — no PostgreSQL, no migration, no UI build. Without
one of them `npm run e2e:console` reports the lane as SKIPPED and exits 0;
`LAG_CONSOLE_REQUIRE_E2E=1` makes that a failure. Every page fails on any CSP refusal, and
each spec checks the gateway's log for every secret it saw; after the gateway stops, the
teardown checks it again for the run's provider key, pepper and admin token and for any
`lag_sk_`/`lag_cs_`/`lag_tp_` value, naming what it found but never printing it. The log stays
in the work dir the run prints. The back/forward-cache spec runs in its own project on the
full Chromium build (`channel: "chromium"`), because Playwright's headless shell never uses
that cache.
