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
| `npm run dev` | Vite dev server; set `LAG_ADMIN_DEV_BACKEND=http://127.0.0.1:<LAG_ADMIN_PORT>` to forward `/api` and `/auth` to a running backend |

The E2E lane needs docker, `uv`, the Playwright chromium build and wmah-data's
`V003__lag_audit_schema.sql` (`../wmah-data/migration`, or `WMAH_DATA_MIGRATION_DIR`).
Without one of them `npm run e2e` reports the lane as SKIPPED and exits 0;
`LAG_ADMIN_REQUIRE_E2E=1` makes that a failure. The lane judges every write by the usage
stream (`<prefix>:usage:stream`): actor `{kind: admin_ui, id: <operator>}` and the app's
own route.
