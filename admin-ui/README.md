# admin-ui

The LAG admin app's operator UI (#65): Vite + React + TypeScript + shadcn/ui. The backend
(`wmah-lag-admin`, extra `admin`) serves the build from `LAG_ADMIN_UI_DIST` at the root of
its own origin.

| Command | What it does |
|---|---|
| `npm ci` | Install from the committed lockfile |
| `npm run build` | Typecheck, then build into `dist/` (not committed) |
| `npm run typecheck` · `npm run lint` | `tsc -b` · ESLint |
| `npm test` | Unit tests (Vitest) on the pure functions in `src/lib/`, and on the rules the sources keep: motion, and the theme's contrast (`src/index.css`) |
| `npm run e2e` | The browser lane (Playwright): real backend, real gateway with two fake providers, docker Redis and docker PostgreSQL |
| `npm run e2e:console` | The developer console's browser lane (`console-e2e/`): the real gateway over docker Redis, driven at `/console` |
| `npm run dev` | Vite dev server; set `LAG_ADMIN_DEV_BACKEND=http://127.0.0.1:<LAG_ADMIN_PORT>` to forward `/api` and `/auth` to a running backend |

The E2E lane needs docker, `uv`, the Playwright chromium build and wmah-data's
`V003__lag_audit_schema.sql` (`../wmah-data/migration`, or `WMAH_DATA_MIGRATION_DIR`).
Without one of them `npm run e2e` reports the lane as SKIPPED and exits 0;
`LAG_ADMIN_REQUIRE_E2E=1` makes that a failure. The lane judges every write by the usage
stream (`<prefix>:usage:stream`): actor `{kind: admin_ui, id: <operator>}` and the app's
own route.

The lane also runs the real gateway, on the same Redis and with the same pepper, connected to
two fake providers, `alpha` and `beta` (#127): `models.spec.ts` adds a model on the models
screen and calls it the way a caller would. A fake provider is an HTTP server in the lane's own
process that answers every chat completion and tells the specs what reached it
(`e2e-shared/provider.ts`). No real provider is ever called.

The console lane (#81) shares this toolchain, and has its own config
(`playwright.console.config.ts`), global setup, runner and flag, so neither lane collects the
other's specs. What both lanes stand on — the docker, Redis and process plumbing, the gateway,
the timings, the flag check and the availability check — lives in
`e2e-shared/`, which belongs to neither; the console lane imports nothing from `e2e/` or `src/`
(#83), so the gateway's console is never tested through the admin app's code, and ESLint
(`no-restricted-imports`) refuses such an import in `console-e2e/`, `e2e-shared/` and the
console config. Its expiring-soon threshold comes from the gateway's own
`CONSOLE_EXPIRING_SOON_DAYS`, read by global setup from the package the lane runs. Both lanes
stop a backend that dies while starting at once, with its log, whether it exited or was killed
by a signal. It starts the gateway with
`uv run uvicorn --factory llm_auth_gateway.app:create_app` over a docker Redis, with a
provider key, pepper and admin token generated for the run and never written to disk, and
makes its console accounts and keys through the gateway's admin API. It needs docker,
`uv` and the Playwright chromium build — no PostgreSQL, no migration, no UI build. Without
one of them `npm run e2e:console` reports the lane as SKIPPED and exits 0;
`LAG_CONSOLE_REQUIRE_E2E=1` makes that a failure. Every page fails on any CSP refusal, and
each spec checks the gateway's log for every secret it saw; after the gateway stops, the
teardown checks it again for the run's provider key, pepper and admin token and for any
`lag_sk_`/`lag_cs_`/`lag_tp_` value, naming what it found but never printing it. The log stays
in the work dir the run prints. The back/forward-cache spec runs in its own project on the
full Chromium build (`channel: "chromium"`), because Playwright's headless shell never uses
that cache.

| Lane | Container label | Cleanup |
|---|---|---|
| Admin app (`npm run e2e`) | `lag-admin-ui-e2e=1` | Global teardown removes each container it started, by id |
| Developer console (`npm run e2e:console`) | `lag-console-e2e=<run id>` — a UUID per run | Global teardown removes every container carrying the run's label, so a container whose id never reached the lane goes too, and a concurrent run's are left alone |

`docker ps -a --filter label=lag-admin-ui-e2e` and `docker ps -a --filter label=lag-console-e2e`
list what either lane left behind.

**Failure artifacts and secrets.** Playwright writes a failing test's `error-context.md` — the
page's text, which in either lane can hold the run's throwaway secrets and passwords (a console
key's one-time secret; an admin screen's raw key or temporary password) — into its output
directory. Each lane's output directory is a temp directory of the run's own
(`LAG_ADMIN_UI_E2E_OUTPUT_DIR`, `LAG_CONSOLE_E2E_OUTPUT_DIR`, created by the lane's runner),
never `admin-ui/test-results/`; global teardown deletes the artifacts and the runner deletes the
directory once Playwright exits. Both lanes do this through the same functions in
`e2e-shared/lane.ts`. What a failure said is in the list reporter's output. Traces, screenshots
and videos are off in both lanes — the admin lane kept `trace: "retain-on-failure"` under
`test-results/` until #87 — so an admin-lane failure is read from that output and the backend
and gateway logs in the work dir the run prints. (A direct `npx playwright test [--config
playwright.console.config.ts]` run makes its own temp directory; teardown still deletes the
artifacts, and Playwright's `.last-run.json` is left in it.)

`motion.spec.ts` (both lanes, #90) runs each check twice, with the OS motion setting off and with
`page.emulateMedia({ reducedMotion: 'reduce' })`, and reads what the page computes: the console
pauses its dialog and secret panel half way through their entrance, the admin app reads its
dialog's zoom, a toast's first frame, the button's transition list, and what a screen, the
period buttons' fill and the charts' marks run.
`session-restore.spec.ts` launches the full Chromium build itself, with a profile in a temp
dir it deletes afterwards, kills it with SIGKILL and searches the profile for a password that
was shown as text.
`logout.spec.ts` makes a logout fail for real by demoting the lane's Redis to a replica (it
refuses writes, as a failed-over master does) and promotes it back before the retry. Every
spec shares that Redis, so the lane runs on one worker, and global setup refuses to start on
more (`--workers=2` fails at once, saying why, before any container starts).
