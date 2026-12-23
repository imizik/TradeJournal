# Verification reference

**Read only the section needed for the affected behavior.** This is a catalog
of checks and coverage limits, not a checklist to execute on every task.
[CLAUDE.md](../../CLAUDE.md) and [review tiers](pr-review.md#choose-the-review-depth)
set the required depth; feature-specific safety/acceptance gates still apply.

## The commands

For ordinary work, run the affected test module/case and relevant lint/typecheck.
For changed UI, inspect the affected screen and exercise changed interactions in
a running app; a copy/layout edit does not require every browser workflow.
Use a regression test for a meaningful bug, not a test that mirrors a trivial edit.
Broaden only for a concrete dependency, failure, risk or acceptance requirement.

```bash
bash scripts/setup.sh          # only when dependencies are missing
bash startdev.sh               # run the app
bash scripts/verify.sh --fast  # broad local check, optional for ordinary work
bash scripts/verify.sh         # full local coverage when appropriate
bash scripts/verify.sh --backend
bash scripts/verify.sh --frontend
bash scripts/verify.sh --e2e
```

`verify.sh` retains failure logs and checks every selected layer. It is available
when needed, not a prerequisite for saying a focused fix passed its checks.
On Windows use Git Bash/WSL; `startdev.ps1` is the native launcher.

## Verification ownership

The owner chooses checks for the changed behavior and reports what actually ran.
Reuse evidence if code, dependencies, configuration and relevant environment are
unchanged, including another worker's checks. Rerun affected proof after changes.
Do not repeat tests simply because the SHA, owner or chat changed. Never weaken
assertions, ignore a known failure or relabel fixture evidence as live acceptance.

## CI-backed verification

CI remains enabled for every PR. Work stays with its owner through focused
checks, CI, bounded repairs and automatic merge under
[PR completion rules](pr-review.md#automatic-repair-and-merge), except
[user-gated changes](pr-review.md#user-gated-changes). Pending CI is not
merge-ready; interruptions and blockers must be reported honestly. For broad
work, cover relevant integration paths; for tier 2, retain full applicable checks.
Full CI can supply that coverage without also running the full suite locally.

Freeze the candidate, push, and inspect final-head job/step results before claiming
merge readiness. Existing documentation-only exclusions still apply. Review (when
required) and CI may overlap. Do not restart CI or integrate unrelated main changes
just while waiting; diagnose failures and rerun only when justified. A known
unresolved local failure remains a blocker even when CI passes.

Report focused, full-local, CI and live/human proof separately and briefly. Do not
re-prove unrelated providers, deployment, data scopes or user routines. Read the
coverage reference below only to identify a relevant gap, not to expand the task.

## What each check covers

| Check | Command | Catches |
|---|---|---|
| Backend lint | `cd backend && ruff check .` | Unused imports and variables, undefined names, redefinitions, import placement — pyflakes and pycodestyle errors, no style rules; `[tool.ruff]` in `backend/pyproject.toml` |
| Deployment lint | `cd backend && ruff check --config pyproject.toml ../deploy` | Defects in release building and server-operation scripts |
| Docs | `cd backend && pytest tests/test_docs_links.py -q` | A navigation document naming a file or a heading that no longer exists. It cannot see a claim that is merely untrue — for that, `.claude/skills/docs-drift/SKILL.md` |
| Docs | `cd backend && pytest tests/test_docs_freshness.py -q` | That the drift pass above is overdue: it counts code commits since `docs/agent/last-reconciled.json` and warns past 30; it never fails CI, because the daily drift routine opens the pass as its own pull request. A marker naming no real commit still fails. It cannot check that the pass happened, only that someone was asked |
| Database read routes | `cd backend && pytest tests/test_routes_off_event_loop.py -q` | Blocking database reads running on the API event loop (research workspace creation is the explicit exception) |
| Import boundaries | `cd backend && pytest tests/test_import_boundaries.py -q` | A pure engine module reaching the network or database engine |
| Backend tests | `cd backend && pytest -q` | FIFO reconstruction, email parsing, routes, Strategy Lab, historical TradingView parser/persistence/analysis and read-only route coverage, Webull, schema drift, independent metric validation, the Market Map port, the strategy factory on synthetic bars, the Charts routes, session calendar, history cache, stream and split-adjusted price basis on fixtures, and the import boundaries again |
| Frontend typecheck | `cd frontend && npm run typecheck` | Type errors across app/, components/, lib/ |
| Frontend lint | `cd frontend && npm run lint` | React Hooks defects, dead code, Next anti-patterns |
| Frontend build | `cd frontend && npm run build` | Server-component and route errors typecheck alone misses |
| Browser smoke | `cd frontend && npm run e2e` | Whether pages actually render real data |
| Postgres parity | `TEST_DATABASE_URL=... pytest tests/test_postgres_parity.py` | Dialect behavior SQLite cannot show (CI only) |

CI (`.github/workflows/ci.yml`) runs backend, frontend and Postgres jobs on
every pull request. It runs the browser shards (five for the ordinary suite,
one for the authenticated and sample suites) unless the diff contains only
Markdown under `docs/`, root README/agent guides or the PR template
(`scripts/ci_scope.sh`, shared with the deployment workflow and covered by
`test_ci_scope_script.py`). Documentation-only pull requests skip that
disposable application environment. Pushes to `main` and
manual runs always run the complete suite. The Land workflow
(`.github/workflows/land.yml`) starts such manual runs itself after it merges
`main` into an armed branch, because a push made with the workflow token starts
no workflow. `backend/tests/test_land.py` checks the narrow automated conflict
ordering rule, including that replacements are refused before the model call.
Browser pictures are posted on
pull requests that change the frontend (see [browser tests](#browser-tests)).
Postgres parity, migration-path and role checks are additional to the local
script. `.github/workflows/deployment.yml` also
builds an Ubuntu artifact and exercises actual systemd installation, proxy
requests, queued work, restart, release switching and rollback with disposable
Postgres for every pull request outside the same documentation allowlist.
Documentation-only pull requests skip the disposable installation. Pushes to `main` and manual
runs always build it. The slower advisor native smoke runs on a pull request only
when `scripts/ci_scope.sh` marks it advisor-relevant, and on every `main` push. The updated package confirms the retired ingress unit is
removed during an upgrade and that no service listens on port 8090. Signals row
rendering remains covered by the browser fixture suite.
See [deployment verification](../../deploy/README.md#verification-boundaries).
It checks boot enablement but does not reboot a real VPS or test Tailscale/live
integrations. Agent verification is not the only signal.

These checks also decide what reaches production. When CI and the Deployment
package both pass on a `main` commit, `.github/workflows/release.yml` publishes
that build, and the VPS installs it outside New York market hours; see
[automatic deployment](../../deploy/README.md#automatic-deployment). A red
commit is never published. The decisions the VPS makes are covered by
`backend/tests/test_autodeploy.py`, and the smoke upgrades through the real
unit against a local stand-in for GitHub. The Release workflow itself and the
live GitHub polling run only after a merge.

Independent review applies to tiers 1/2 under [pr-review.md](pr-review.md),
not ordinary changes. It does not prove runtime behavior. Required CI stays
in place for all PRs; the retired CLI review hooks/gate stay retired.

If another checkout owns the default browser-test ports, set
`E2E_BACKEND_PORT=8199 E2E_FRONTEND_PORT=3199 bash scripts/verify.sh --e2e`.
Both the servers and direct API test requests use those ports; the seeded
database remains in this worktree. Do not reuse or stop another checkout's
test servers.

## Credentials and data: none required

Tests need no API keys and touch no real data.

- `backend/tests/conftest.py` pins the whole session to a throwaway SQLite
  database **before** anything imports `app.database`. An exported
  `DATABASE_URL` — including a hosted Neon one — is ignored.
- External provider interactions are stubbed or excluded from local tests. The
  historical TradingView row reads use seeded fixtures; live level-alert delivery
  needs a phone check.

This matters more than it looks. Several tests drive the real `app.main:app`
through `TestClient`, and that app's lifespan runs `_seed_and_normalize_roth_account()` (which can
move fills between accounts and trigger a full trade rebuild) and
`restore_manual_fills_from_backup()`. Before `conftest.py` existed, running
`pytest` on a normally configured machine performed those writes against the
developer's real database. **Do not remove or weaken that pin.**

## Writing tests here

Follow what the suite already does:

- Build an explicit in-memory or `tmp_path` SQLite engine, or override
  `get_session` on a test-local `FastAPI` app.
- Never reach the network. Stub at the boundary (`_get_service`,
  `_fetch_all_message_ids`, `httpx` callers), the way `test_gmail_poller.py`
  and `test_scalper.py` do.
- **Fix your ids.** The reconstructor's final sort tie-break is `str(fill.id)`,
  so random `uuid4()` ids make any same-timestamp case non-deterministic.
  `test_reconstructor.py` uses a monotonic `_next_id()` for exactly this
  reason; it flaked ~33% of runs before that.
- Don't add low-value tests to raise the count. The highest-value coverage is
  PnL math, FIFO reconstruction, fill dedupe, account identity, and parsers.

Collection is scoped to `backend/tests` by `[tool.pytest.ini_options]`.
`backend/scripts/` holds ad hoc analysis utilities that do real work at import
time; pytest must not walk them.

## Two rules every check must satisfy

Both come from review findings that recurred until they were written down.
They apply to anything that claims to catch something: a test, a preflight, a
privilege probe, a CI step.

**A guard takes its universe from the system, never from a literal.** A
hand-written list of things to check is a sample, and a sample passes when
the thing it did not list is broken. The role probe in `setup_roles.py` was
rewritten three times with a longer table list each time; what fixed it was
sweeping `has_table_privilege()` over every table in `public`. The parity
module counts rows in every table, not the ones in `SQLModel.metadata`. The
import-boundary test checks the closure grimp computes from the code, and its
only literals are the allowlists — so a new module is caught the first time
anything reaches it, not the first time someone remembers to list it. When a
literal list has to stay (an allowlist is a policy, and a policy is a
literal), the check fails closed: an item outside the list is a failure, not
a pass. Before you commit a check, ask what it enumerates by hand and whether
the system could enumerate it instead.

**Verify where the failure can exhibit.** A passing check proves only that it
did not fail *here*. Four checks in this repository passed in environments
where the defect they targeted could not have shown up: a password-masking
bug passed against a Postgres started with `--auth=trust`, which accepts any
password; a snapshot holding absolute paths matched on the machine that
produced it and nowhere else; a cache-dependence bug hid behind an empty
cache directory; and `test_docs_links.py` shipped green locally and failed in
CI on its first run, because `backend/.venv` exists on a developer machine and
not on a runner, and git will not call a path it cannot see a directory. Your
own machine is the least neutral place to check any of this. Before saying a
check catches X, make X happen and watch the check fail — plant the defect, run, take it out. The browser tests were
proven this way (a 100x rendering error passes typecheck, lint and build), so
were the role probes (a role granted too much), and `test_import_boundaries.py`
keeps its planted graphs as permanent tests. If you cannot make the failure
happen where you ran, say so rather than reporting the pass as proof.

## Browser tests

`frontend/e2e/` holds Playwright smoke tests.
The additional `playwright.sample.config.ts` suite boots the real authenticated
fixture profile to exercise scoped MU/NBIS sample saves, reload/reopen, chart
indicators/URLs and practice-only calendar links. Its namespace/file isolation
remains a separate native check; its choices are simulated and cannot arm. They exist because typecheck,
lint and build all pass on a component that is broken at runtime -- verified:
a one-character change making the dashboard render every dollar figure 100x
too small passes all three, and fails the browser tests.

How a run works:

1. `backend/scripts/seed_dev_data.py` builds a throwaway database
   (`backend/data/e2e_seed.db`) from fixed fills.
2. Each ordinary, authenticated and sample Playwright configuration assigns
   a fresh temporary `TJ_MANUAL_FILLS_BACKUP` path to the seeding and server
   processes. Startup restore and `POST /fills` therefore avoid the
   developer's default `backend/data/manual_fills.json`. The backend starts
   against its fixture on port 8099, the frontend is rebuilt and
   started on 3099. Dedicated ports so a dev session on 8080/3000 is untouched.
3. Tests assert that seeded values reach the DOM.

`frontend/e2e/signals.spec.ts` also inserts synthetic alerts and changes their
analysis state through `frontend/e2e/fixtures/signals.py`, which is pinned to
that same disposable SQLite file. It verifies list/detail refresh, visibility
pause/resume, navigation cleanup, slow requests and recorded skip/error reasons.
The browser clock is advanced rather than waiting 30 seconds per poll. This
proves rendering and private reads; it does not exercise TradingView delivery
or a live Alpaca verdict.

`frontend/e2e/symbol-info.spec.ts` reads the real journal endpoint against
`seed_dev_data.py`'s disposable data, with only market charts/settings stubbed.
It covers completed/expired results, separate accounts' open trades, record
links, empty symbols, remembered placeholder tabs, debouncing, late-response
rejection, failure/retry and the collapsed 390 px layout. It makes no claim
about live provider feeds. `backend/tests/test_symbol_info.py` covers missing
results, zero-duration holds, recent-record limits and the two-query adapter.
Its Events tests stub `/charts/symbol/{symbol}/events`; the earnings
normalizers and cache are proven on recorded Tradier responses in
`backend/tests/test_symbol_info_events.py`. A live Tradier read, and whether an
estimated date matches the company's announcement, are outside the suite.
Its Forecast test stubs `/charts/symbol/{symbol}/forecast`; the straddle choice,
its refusals and the earnings expiration are proven in
`backend/tests/test_options_feed.py` with a fake chain client.

`frontend/e2e/charts.spec.ts` covers the Charts workspace with stubbed candle and
quote responses: five canvases, symbol linking, saved levels, streamed trade updates,
refresh visibility, pause/error behavior, phone overflow, the next-bar countdown
states, in-place candle updates versus resets, linked time ranges, full screen,
keyboard symbol search, six-month 5m scroll-back under ticks/REST, rollover,
failure retry, eviction and 390px touch navigation, render counts proving
that a tick re-renders only the charts whose candles moved and the clock
re-renders none, chart instances surviving symbol, interval, session and
RSI switches without the loading card, and server-saved settings: a level
shared between two browser contexts through the e2e backend, a refused stale
save, a merged conflict, the first-visit merge and the offline copy, and
per-panel symbols (SPY and QQQ beside the traded name through switches,
streaming, pause, scroll-back and focus), and hotkeys (typed minutes on Enter
without a 1m detour, immediate intervals, Space watchlist steps, Alt+R and End
on every chart, keys off in fields and dialogs, the `?` sheet against the exact
binding list, and the 390px touch equivalents), the drawing layer (a level
dragged by mouse on the 5m chart read back on the 1h chart, Esc cancel,
Delete, undo/redo by key and button, reload, undo beside another device's
level, and tap-to-select then touch drag at 390px without page scroll; the
painted line and handle are checked by screenshot only), the drawing tools (a
trend line placed by two clicks, dragged by a handle and by its body in whole
bars, extended, recolored and widened, deleted and undone, and drawn inside the
right hour on the 1h chart; a ray, a zone resized by a corner and a note's
text; the magnet against the fixture's known OHLC by toggle, by a dragged
handle and while Cmd/Ctrl is held; a pre-split drawing moving with the
candles; and at 390px two taps to place, tap to select, a handle dragged by
finger without page scroll, a one-row bar and 24px style targets; the painted
shapes are checked by screenshot only and anchors are read through a test-only
`window.__tjDrawings` map), the context menu (right-click on the chart for the
price there, copy, add level, one chart's reset, Layers hiding levels and
Volume through a reload, an armed tool put away, arrow keys; on a level an
inline label and color, Esc discarding a label, lock against a drag, unlock,
duplicate, hide and show, delete and undo; on drawings color, lock, hide and
the Drawings group, and a note's text; at 390px a long press opening bottom
sheets with 44px rows while a swipe or tap opens nothing; the menu's look is
checked by screenshot only), the layers panel (groups hidden on all five
charts through a reload, one item hidden, lock all as one undo step, a level
off the price scale and a scrolled-away trend line brought into view, the
Indicators group hidden and shown by one study, the Journal hidden, delete all
confirmed and undone in order, a drawing two history pages back reached, and
at 390px a bottom sheet with 44px buttons; its look is checked by screenshot
only), the price basis (the chip, a
level drawn before a split moving with it, new levels recording their date, the
missing-split banner, a history page on a different split set refused, and a
possible unrecorded split noted on its panel), and daily/weekly depth (a 12-year
1D chart and a 30-year 1W chart panned page by page to their first bar with a
stable zoom and the start-of-history label, 1D to 1W to 5m switching, and a
390px touch pan), the workspace shell and its dividers (C7.3/C7.4: five charts
filling 1440×900 and 1920×1080 without page scroll, the main chart's minimum
height at 1280×720, the toolbar at 1024px, dividers dragged, stepped by key,
clamped and reset with no chart re-render or request, saved proportions shared
between browsers while the dock's width stays per device, and maximize/restore
keeping the same chart instances), automatic levels (the nearest three each
side, a hover or tap card, the group hidden on every chart), relative volume
(shaded bars, the legend's RVol and its sessions, no baseline said so),
earnings (markers intraday and daily, the 14-day badge), level alerts (set from
a level's or an automatic level's menu, the bell grayed once fired, the list
re-arming and removing), and the options layers (walls and ranked strikes
through every filter, the strike ladder, max pain, and the range bands'
expected-move levels, VWAP bands and cards, two bands on one cent each showing
their own straddle). Chart
tests use an in-memory settings fake (`frontend/e2e/fixtures/chartSettings.ts`)
unless tagged `@real-settings`, so they never share state through the database. Lightweight Charts internals and per-chart render counts are
read through test-only `window.__tjCharts`, `window.__tjRenders` and `window.__tjDrawings` maps the
spec installs; production never defines them. `backend/tests/test_charts.py`,
`backend/tests/test_chart_history.py`, `backend/tests/test_chart_calendar.py`,
`backend/tests/test_chart_splits.py` (the split basis: matching minute, daily and
weekly prices, the raw cache untouched, missing, stale and damaged split data),
`backend/tests/test_chart_daily_history.py` (12+ years of fixture daily rows:
1D/1W paging equal to the continuous series, workspace seam, new listing, one
provider call per symbol per date, coded failures, a split effective today in
raw bars, the route) and `backend/tests/test_chart_stream.py`
verify private routes and provider/indicator boundaries.
`backend/tests/test_options_chain.py` parses recorded production Tradier option
chains (SPY, and SPX with both roots) and pins the options budget, coded
failures and that Tradier option field names stay in the adapters.
`backend/tests/test_options_recorder.py` covers the daily options snapshot job:
its capture window, resume after a restart, missed sessions marked unavailable
and the real adapter's budget. `backend/tests/test_options_positioning.py`
pins positioning, gamma and the flip to hand-worked numbers, and
`backend/tests/test_options_feed.py` the chart's option cache, cadence and an
hour of polling inside the budget, all with fake chains; live option data with
a moving price is not covered. `backend/tests/test_chart_rvol.py` holds every
chart candle's relative volume equal to fill context's
`compute_rvol_time_adjusted` on the same bars, and
`backend/tests/test_rvol_history.py` covers the morning job that stores the
sessions it needs. `backend/tests/test_chart_levels.py` pins each automatic
level and the confluence rule on fixture bars, including a DST day and a half
day, and `backend/tests/test_level_alerts.py` the alert monitor (see Level
alerts under the integration notes below). Actual Tradier/Webull
access is checked separately by `backend/scripts/check_chart_feed.py`, split
records and the adjusted prices against both providers by
`backend/scripts/check_chart_splits.py` (read-only, a real split), live option
chains by `backend/scripts/check_options_chain.py` (read-only), and a
separate configured-account SIP/raw probe checks Alpaca entitlement; browser fixtures
do not establish live entitlement or TradingView parity.

Notes that will save you time:

- **Servers are never reused** (`reuseExistingServer: false`). `NEXT_PUBLIC_*`
  is baked at build time and the backend's seed and CORS origin come from the
  Playwright config, so a leftover server serves a stale build against a stale
  database -- tests then pass on code that is broken.
- **Browser requests use the same-origin production proxy.** The config sets
  `NEXT_PUBLIC_API_URL=/api/backend` and points both the rewrite and server
  fetches at port 8099. The Sync Center test asserts the browser reaches the proxy
  without directly contacting a backend port. Direct-API local development
  still needs `FRONTEND_PUBLIC_URL` in the backend's CORS allowlist.
- **The browser is installed by `scripts/setup.sh`** (`npx playwright install
  --only-shell chromium`), except in a sandbox that ships one under
  `/opt/pw-browsers` -- a Claude Code cloud session does. That build rarely
  matches this Playwright version, so `verify.sh` points
  `PLAYWRIGHT_CHROMIUM_PATH` at it automatically when the variable is unset.
  Set the variable yourself (to the executable, not the directory) to use a
  different browser. `browserType.launch: Executable doesn't exist` means no
  browser was found, which reads like a missing install but can also be a
  version mismatch.
- **Streamed Dashboard sections can land after `page.goto` returns.** React
  reveals completed Suspense boundaries in batches at least 300 ms apart, so
  the second section (Attention or the journal) may still be hidden after
  `load`. Wait on it with a retrying assertion (`toBeVisible`, `toContainText`)
  before one-shot reads such as `boundingBox()`, `textContent()` or
  `evaluate()`; `smoke.spec.ts` and `morning-briefing.spec.ts` each flaked on this.
- Asserted numbers come from `EXPECTED` in `seed_dev_data.py`, which
  `backend/tests/test_seed_dev_data.py` independently verifies the
  reconstructor still produces. If the fixture changes, that test fails first,
  in the fast run.
- **Pull requests that change `frontend/` get the pictures as a comment.**
  CI's Screenshots job collects every picture the tests save into their
  output folder (`test.info().outputPath(...)`; a picture saved anywhere else
  is not posted) and keeps one comment on the pull request with them folded
  into a section per test file and screen size
  (`frontend/scripts/screenshot-gallery.mjs`). This is where "checked by
  screenshot only" above gets looked at; nothing compares the pictures
  automatically. That was tried and dropped: two identical runs differ in 32
  of 43 pictures, because chart fixtures are built from the current time, the
  status bar shows a live clock and quote age, and the journal panel can still
  be loading. A comparison needs those tests on a frozen clock first. The
  images live on the orphan `ci-screenshots` branch: one commit, never
  merged, with a pull request's folder removed after it closes.

## Postgres parity

The default suite runs on SQLite; production runs on VPS PostgreSQL.
`test_postgres_parity.py`
covers what only Postgres can show, and is skipped unless `TEST_DATABASE_URL`
names a Postgres database:

```bash
cd backend
TEST_DATABASE_URL=postgresql+psycopg://user@host:5432/scratch pytest tests/test_postgres_parity.py
```

CI runs it against an ephemeral `postgres:16` service container. Deliberately
not a hosted branch: no secret is needed, dialect problems reproduce without
one, and production itself now runs plain PostgreSQL on the VPS.

`TEST_DATABASE_URL` is intentionally a **different variable** from
`DATABASE_URL`. `conftest.py` pins `DATABASE_URL` to throwaway SQLite so the
suite can never inherit a hosted database, and that guard stays intact; this
module builds its own engine.

The module runs `DROP SCHEMA public CASCADE`, so it refuses any database that
is not empty, unless `TEST_DATABASE_ALLOW_DESTRUCTIVE=1` says otherwise. It
counts rows in **every** table in `public`, not just the ones in
`SQLModel.metadata`, exempting only `alembic_version` as bookkeeping.

That bluntness is deliberate, and was arrived at the hard way. Two earlier
versions tried to infer disposability and both were wrong in a way that ends
in data loss:

- checking only the `fill` table — a database with no fills can still hold
  irreplaceable TradingView alerts, Strategy Lab runs or Webull events;
- leaving a marker table to recognise its own scratch database — a marker from
  an interrupted run keeps authorizing destruction long after that database
  has been repurposed, and a model-driven row count still cannot see a legacy
  table left by an older schema.

So there is no inference now. Empty is safe; anything else needs a human to
say so. The module drops the schema again on teardown, so a scratch database
is left empty and later runs pass without the variable. CI never sets it: its
service container starts empty every run, which makes the guard double as
proof the container really is fresh.

What it covers, and why each earns its place:

- **The full Alembic chain on Postgres.** This is how a fresh PostgreSQL
  database is provisioned, the VPS's included. It was broken and nobody knew,
  because SQLite passing proves nothing about it. Two separate revisions failed the first time this
  ran (see below).
- **`ExactDecimal` on NUMERIC.** `tradingview_alert.price` is
  `NUMERIC(28, 12)` on Postgres and `VARCHAR(48)` on SQLite — genuinely
  different storage code. Every other test exercises only the SQLite half.
- **Constraint enforcement.** Uniqueness on `fill.raw_email_id` (the import
  dedupe key) and `account.last4`, plus the `tradingview_alert.alert_id`
  identity the ingress depends on.
- **Model/migration drift under Postgres**, the same check
  `test_schema_migrations.py` makes on SQLite.

### Two Postgres-only migration bugs this found immediately

Both were invisible on SQLite, and both broke `alembic upgrade head` on a
fresh Postgres database:

1. **Revision 002** renamed `fill` to `fill_old`, then dropped it. Postgres
   foreign keys reference a table by identity rather than by name, so
   `tradefill_fill_id_fkey` followed the rename and blocked the drop. Fixed by
   dropping the derived tables (which that revision recreates anyway) first.
2. **Revision 003** used `batch_alter_table(..., recreate="always")`. Batch
   recreation is SQLite's workaround for having no `ALTER COLUMN`; forcing it
   everywhere made Postgres rebuild too, and rebuilding drops the primary key,
   which dependent foreign keys block. Fixed with `recreate="auto"`, which
   rebuilds only where the dialect requires it.

Editing applied revisions is safe here because both changes only affect
provisioning a *fresh* database — any existing database is already past them,
and the end state is identical.

## Schema changes

`backend/tests/test_schema_migrations.py` fails when a SQLModel field has no
matching Alembic revision. This drift used to be invisible locally, because startup called `create_all()`
and a fresh SQLite file always looked correct. Alembic now owns the schema and
`conftest.py` migrates the test database, so the suite runs against what
migrations actually produce. The same test asserts a single
Alembic head, which two branches adding revisions in parallel can otherwise
break.

After changing a model:

```bash
cd backend
alembic revision -m "describe the change"   # then edit the generated file
alembic upgrade head
pytest tests/test_schema_migrations.py -q
```

## What is NOT covered yet

Be honest about this when reporting work:

- **Phone rendering is covered only at smoke depth.** `e2e/phone.spec.ts` runs
  the main pages at iPhone width and asserts the menu replaces the sidebar, no
  page scrolls sideways, and the manifest and icons are served. It does not
  check how any individual page reads on a real phone.
- **No component-level frontend tests.** The browser smoke tests prove pages
  render real data, but there is no unit coverage of individual components,
  so a broken edge case inside a working page goes unnoticed.
- **The browser tests are smoke depth, not feature depth.** They assert that
  seeded values reach the DOM on the main pages. Filtering, sorting, forms,
  editing and Strategy Lab workflows are generally not exercised. Analytics
  additionally covers date/account/instrument filters, grouping, minimum
  samples, empty/error states, and drill-down links in
  `frontend/e2e/analytics.spec.ts` against isolated seeded data.
- **No integration tests against live Gmail/Polygon/Alpaca/Tradier/Webull.**
  Those paths are only covered where they are stubbed. The real-time Gmail
  listener is tested with a fake Pub/Sub subscriber and a fake Gmail service;
  a live check is the `gcloud pubsub topics publish` plumbing test in
  `deploy/README.md`, then a real execution email. The browser tests run
  with no market-data credentials, so quote-dependent UI shows its empty state.
  Phone alerts reach a loopback stand-in for ntfy in the deployment workflow;
  delivery through ntfy.sh and the dead-man's-switch ping are proved only by
  `deploy/alerts.py test` and a real alert on the server. Level alerts (Charts
  C5.1) are tested with trades fed through the real stream parser, stub
  1-minute bars and a stub ntfy sender; a live Tradier stream firing one and
  the message reaching the phone are proved only by a real alert after the
  deploy. Pre-trade capture (Charts C3.4, C3.5) runs its browser tests
  against the real e2e backend, with Chromium's fake microphone (a tone)
  and transcription off. Transcript states use stubbed responses, and the
  backend tests use a stand-in speech engine. A real microphone on the
  desktop and the phone, the five-second walkthrough, and Whisper on the
  VPS (model download, speed on two cores) are checked only by hand.
  The strategy factory's weekly run is tested with a stub idea model, stub
  bars and a throwaway git repository with a bare remote; the Codex call (or
  selected API with `--use-api`), the Alpaca fetch, the push to GitHub, the ntfy
  message and launchd itself are proved only by a real weekly run. The daily
  documentation drift automation runs in Codex on the Mac; prose accuracy is
  judged in review of the draft pull request it opens.
  `scripts/review_carry.sh`, which lets a clean review survive integrating
  main, is tested against a throwaway repository
  (`test_review_carry_script.py`). It proves only that the feature's own patch
  is unchanged; whether main's incoming changes alter what the feature relies
  on is the owner's recorded judgment plus current-head CI.
  The live-quote providers are the clearest case: `test_quotes_provider.py`
  and `test_tradier.py` pin the dispatch, the batching, the response shapes and
  the fallback, and prove nothing at all about whether a quote is *correct* or
  *fresh*. That question is answered by running
  `backend/scripts/compare_quote_providers.py` against a real account and
  reading the numbers — it is the verification for anything touching
  `app/engine/quotes.py` or `app/engine/tradier.py`, and no suite run
  substitutes for it.
- **Postgres coverage is targeted, not total.** The parity module below covers
  migrations, decimals and constraints. The rest of the suite still runs only
  on SQLite, because most test modules build their own SQLite engine. Query
  behavior that differs by dialect elsewhere would not be caught.
- **No load testing.** Nothing measures behaviour under concurrent or
  sustained traffic. (Postgres-specific and migration-path testing *do* exist —
  see the bullet above and the parity job; an earlier version of this bullet
  denied both and contradicted it.)

If a change lands in one of these areas, say so and describe what you did
verify instead — for example, driving the endpoint through `TestClient` and
showing the response, or running the app and exercising the page.

## Running the app

```bash
bash startdev.sh                                  # backend 8080, frontend 3000

```

The private API and frontend bind to `127.0.0.1`. The legacy profile has no
auth and must only be reached through private access. Optional authenticated
mode and its disabled assistant listener follow the
[cloud-browser contract](cloud-browser-auth-contract.md).

## Historical metric evidence

The read-only audit and `backend/scripts/validate_trade_metrics.py` compare
supplied fills and cached bars with independent Decimal/scalar calculations.
See [historical metric correctness](../trade-metric-correctness.md#independent-validation-and-review)
for the snapshot format, report command, coverage and source-verification limits.
`backend/tests/test_metric_reference.py` includes seeded random financial paths
and deliberate input mutations, in addition to hand-calculated cases. A local
match on cached inputs does not establish broker completeness, executable
quotes or predictive value. Missing/stale results are not counted as matches.


## Authenticated browser boundaries

Full verification additionally runs `npx playwright test --config
playwright.auth.config.ts` after the ordinary browser suite has built the
frontend. It starts a separate seeded SQLite database, authenticated backend
and two frontend instances on distinct loopback ports. Override
`AUTH_BACKEND_PORT`, `AUTH_OWNER_PORT`, and `AUTH_ASSISTANT_PORT` together when
needed. Running that configuration alone requires a fresh frontend build with
`NEXT_PUBLIC_API_URL=/api/backend`. All optional provider/model/listener work
is disabled in its fixture environment.

Backend auth tests exercise the registered route inventory, forged identity,
CSRF, credential/session expiry/reset/revocation, symbol/resource denial and
active SSE revocation. Deployment fixtures prove secret-file separation and
disabled unit packaging; Postgres parity exercises session persistence and
revocation. Browser tests inspect actual rendered pages and direct requests,
including session audience replay and protected server-rendered data.

A local fixture browser is not the Dot's cloud browser. Real secure sign-in,
HTTPS, Tailscale ACLs, native process isolation, live provider data and laptop-
off operation require the separately approved sample-data trial. No internet
entry is enabled by running these tests or merging this implementation.

The sample browser suite also exercises an assigned TAKE replay through actual
authentication and its own scoped start button: double click/retry, frozen receipt
preservation, readable per-share base/stress outcomes, reload/reopen and a delayed
pre-start response. Backend sample replay tests cover real concurrent SQLite
requests and interruption rollback; Postgres advisory-lock parity is CI-only.
Native namespace/process/credential preservation and actual Dot use remain
separate observations.
