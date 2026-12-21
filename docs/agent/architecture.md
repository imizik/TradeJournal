# Architecture

The shape of the system. For where a specific feature lives, see
[feature-map.md](feature-map.md); for the rules you must not break, see
[domain-rules.md](domain-rules.md).

## Processes

Two processes run locally, and they are deliberately not one:

| Process | Port | Entry point | Exposure |
|---|---|---|---|
| Private API (legacy default; optional authenticated mode below) | 8080 from `startdev.sh`; 8000 from a bare `uvicorn` command and `mcp_server.py`'s default | `backend/app/main.py` | localhost only, **no auth** |
| Frontend | 3000 | `frontend/` (Next 16 App Router) | localhost |

C5.2 retired the public TradingView webhook receiver and Pine alert source.
Stored TradingView alert records remain readable through private GET routes and
the Signals pages. The optional analysis worker is no longer started, so these
records are read-only. Existing ingress systemd units are stopped and removed
by the release controller; legacy credentials and the `tj_ingress` database
role are preserved pending an explicit operator decision.

The import-boundary tests now protect pure engine modules from reaching the
network or database engine.

Research Studio R1 is a separate discovery-only, stop-free event path.
`research_studio_data` reads only an explicit approved SIP root and a fixed
bounded session roster into immutable in-memory snapshots. `research_studio`
uses shared Factory features plus availability masks to select first-per-session
observations; its CLI preview has no provider, DB, ledger, outcome or UI path.
Both modules are protected by the pure import graph. See the
[R1 contract](research-studio-r1.md). Selected R2 adds supplied-snapshot outcome
analysis and a separate operator-selected research SQLite image/artifact store.
Its finite parent/child worker holds a separate execution lock, never uses app
`job_run`/sync, and installs no service or timer; see the [R2 contract](research-studio-r2.md).

Selected R3 adds the owner `/research-studio` workspace and two owner-only
forwarding routes to a manually started bearer-authenticated loopback research
sidecar. Cache preparation and R2 computation remain outside the app API/sync
process. No deployment unit or startup hook is installed; see the
[R3 contract](research-studio-r3.md). [R4](research-studio-r4.md) adds frozen-parent comparisons in a finite child and append-only conclusions within the same research-owned store, preserving the R2 schema and private forwarding boundary.

`app.engine.metric_versions` is also checked as pure: it defines calculation
identities and exposure direction, with no data fetching or database access.
`app.engine.metric_reference` is checked as pure too: Decimal event ledgers and
scalar indicator recurrences consume supplied records. `metric_validation`
reads existing caches; `auditor` adapts model records to that independent math.
The audit never fetches provider data.

A module leaves the impure set by taking what it needs as an argument rather
than reaching for it. `app.engine.indicators` was held out by one lazy
`fetch_minute_bars_for_date` import for a cache-only read; it now accepts a
`MinuteBarLoader` and its caller decides where bars come from and who pays for
them. `trade_path` remains a target listed in the test; `auditor` now delegates
to independent math with a read-only cache adapter.
`app.engine.market_map` was written that way from the start:
`scripts/backtest_market_map.py` fetches the bars and hands them in. So were
the strategy factory's `app.engine.factory_*` modules: `factory_gates.evaluate`
reaches bars only through the loader `scripts/strategy_factory.py` passes it,
which is also what keeps each stage from loading data it may not see. The
research-only `factory_search_family` adapter and supplied-data `scanner_rules`
are also protected by this import policy; no provider or database import is
allowed through their dependency chain.

`startdev.sh` / `startdev.ps1` launch the private backend and frontend only.
Both bind to loopback.

The [Ubuntu deployment package](../../deploy/README.md) instead supervises
eight services: frontend, API and the six worker lanes. It keeps the frontend
and API on loopback; private Tailscale Serve reaches the frontend, whose
same-origin `/api/backend` request handler carries browser requests. Server components
use `API_INTERNAL_URL`; the packaged build fixes browser requests to the proxy.
Because that frontend grants access to the private API, it must never be made
public. Local development retains the existing direct API URL default.
Release code lives under `/opt/tradejournal`, persistent data/OAuth/locks under
`/var/lib/tradejournal`. Production PostgreSQL now runs on the same VPS, bound
to loopback; Neon remains a pre-cutover recovery source. The cutover and
recovery checks are recorded in [the deployment guide](../../deploy/README.md).
The package also enables a daily verified application backup, an encrypted
offsite backup timer when R2 credentials are configured, a five-minute
Gmail-import timer, an 08:00/17:00 New York Sync Everything timer, and a
two-minute check that sends phone alerts through ntfy when any of them, the API
or real-time Gmail stops working. The
Gmail timer rebuilds trades only when it imported new fills and never starts
market-data enrichment; with real-time import enabled it is the safety net.
When `/etc/tradejournal/autodeploy.env` exists, a three-minute timer installs
the newest `main` build that passed every CI check. It pulls from GitHub,
because nothing outside the tailnet can reach the server. Automatic schema
migrations require an explicit server setting and a fresh verified backup.
Backup retention, prerequisites
and the off-host boundary are documented in `deploy/README.md`.

Two Dots pieces sit beside the API on the VPS. The **check service**
(`backend/cloud_mcp_check.py`, installed by `deploy/check_control.py`) is
Jo's OAuth MCP endpoint for pre-trade checks and the shadow tools. It runs
under its own UID with its own SQLite ledger, holds no database credential,
and reads history only from files a publisher writes through narrow read-only
views ([contract](advisor-pretrade-check-contract.md#where-it-runs)). The
**setup scanner** (`app/engine/setup_scanner.py`) runs inside the level alert
monitor when `SETUP_SCANNER_ENABLED` is true; it hands setups to the check
service and reads shadow decisions back through two one-way file directories
(`app/engine/shadow_exchange.py`), with no socket or route between them
([shadow S1 interfaces](shadow-s1-contract.md#interfaces)).

The nightly daily reviews run on the server itself
(`tradejournal-plan-reviews.timer`, opt-in): they use the [selected AI provider](../copilot-lab.md#choosing-the-ai-provider), and the reviews are saved to the production database
(`app/jobs/plan_reviews.py`, `deploy/README.md`).

The following off-server workflows do not touch a database. Activation notes
are historical records, not a current scheduler-health check:

- The strategy factory's weekly run (`scripts/factory_week.sh`, in a checkout
  on branch `factory/ledger`). It reads the local market-data cache, calls
  Alpaca and ntfy, has its selected API (no tools) answer the week's brief
  on API credits, and writes only to that
  branch, which is never merged (`docs/strategy-factory.md`).
- The research-only continuous supervisor (`backend/scripts/factory_search.py`)
  runs in the Mac `factory/ledger` checkout, sharing writer locks with the weekly
  run. It reserves each attempt before starting a bounded worker; all distinct
  IDs count, including failures and interruptions. Frozen ORB intake is optional
  manual preparation: inspection is read-only; execution requires separate owner
  authorization and matching identity/ledger digest. See
  [continuous search](../../research/CONTINUOUS_SEARCH.md). The offline
  [opportunity pilot](../../research/OPPORTUNITY_FEED.md) uses sealed sequential
  cards and a separate local choice record; it is not a Factory pass or live S1.
- The daily documentation drift pass, a Claude Code routine in Anthropic's
  cloud on the Claude plan (claude.ai/code/routines, "Daily docs drift
  pass"), started every day at 13:00 UTC from a fresh clone of `main`. Once 20 code
  commits have landed since the docs were reconciled, it runs the
  `docs-drift` skill, editing only documentation, runs the docs tests and
  opens a pull request on `claude/docs-drift-<date>` for review. It never
  merges.

## Data flow

```
Gmail execution emails ─┐
Webull gRPC events     ─┼──> fill (source of truth) ──FIFO──> trade + tradefill
Manual entry           ─┘         │
                                  ├──> fill_market_context   (Alpaca, per fill)
                                  └──> Polygon greeks/indicators (columns on fill)
                                              │
                                              └──> trade_path_metrics (per trade)
```

Real-time Gmail import is outbound only: Gmail publishes a change notice to a
Pub/Sub topic, the `gmail` lane holds a pull subscription, and each notice
queues one coalesced `gmail_push` job. The sync lane reads Gmail history from
a stored cursor, imports only new Robinhood execution emails, rebuilds trades,
then enriches. `GET /gmail/health` reports whether that chain is live.

`fill` rows are the source records. `trade` and `tradefill` are **derived** and
safe to wipe and rebuild — rebuilding is normal, not a repair of last resort.
Corrections happen by editing bad fills and rebuilding, not by appending
compensating rows.

## Isolated domains

These domains share persistence infrastructure, with explicit boundaries. Do not route data between them.

1. **Journal** — `account`, `fill`, `trade`, `tradefill`, `fill_market_context`,
   `trade_path_metrics`, `job_run`, `dailyreview`.
2. **Strategy Lab** — `strategy_definition` → `strategy_version` →
   `strategy_run` → `strategy_run_trade`, plus `strategy_run_metrics` and
   `strategy_experiment`. Simulated trades never enter `fill`/`trade`/
   `tradefill`.
3. **Retired TradingView alert records** — `tradingview_alert` only. Historical wire contract `v=1`
   is frozen in `docs/tradingview-webhook-contract-v1.md`.
4. **Practice** — `decision_context`, `decision_record`, `decision_event`,
   `practice_run`, `practice_opportunity`, `practice_agent_call`. Paper events
   and shared benchmarks never enter journal fills/FIFO or factory ledgers.
   A3 preparation uses `JobRun` infrastructure in its own lane; its timer and
   paid adapter are disabled by default.
5. **Personal Jo** — versioned memories and frozen morning packets/briefings in
   the journal database (`app/engine/jo_briefing.py`, `jo_morning.py`), with
   bounded publication and receipt import through the existing Check connection.
   Saved checks remain in Check's separate ledger. The private journal's own
   read-only Unix reader exposes them; explicit `check_link` records associate
   later journal activity without changing checks or fills. Personal memories
   stay outside Shadow's frozen packet; a shared Jo context still leaves
   independence unverified. [The delivery board](dots-integration.md) owns scope
   and activation evidence.

## Persistence

- SQLModel models in `backend/app/models.py`; Alembic revisions in
  `backend/alembic/versions/`.
- SQLite by default (`backend/data/trade_journal.db`), PostgreSQL via
  `DATABASE_URL` using the `postgresql+psycopg://` driver form.
- **Alembic is the only thing that builds the schema.** Startup checks that the
  database is at head (`backend/app/schema.py`) and refuses to start otherwise,
  naming the command to run. It does not create or repair anything.
- Startup used to call `create_all()`. Two authorities meant a database could
  be stamped at one revision with later tables added by `create_all` — a state
  no migration produces, where `upgrade` and `stamp` are both plausible and
  only one is right. It also forced every migration from `f1a2b3c4d5e6` on to
  guard each object with `if not _table_exists(...)`.
- Models can still drift from migrations, which is what
  `backend/tests/test_schema_migrations.py` catches; the difference is that
  drift no longer gets papered over at runtime.
- Databases predating this change have tables and no `alembic_version`. Startup
  sends them to `backend/scripts/check_database.py`, which compares the live
  schema against the models — constraints included — and names `stamp` or
  `upgrade` accordingly.

## Background work

`job_run` rows are the durable record of enrichment, path-metric and sync
work. API status endpoints read `job_run`, never process-local state.

`JOB_EXECUTION_MODE=embedded` (default) dispatches API-owned threads through
the shared ownership runtime. `external` leaves committed requests for
`python -m app.jobs.worker --lane sync`, plus separate `polygon`, `webull`,
`gmail`, `capture` and `practice` workers. This is a single-host design with shared local process locks, not a
distributed or Cloud Run queue. API restarts do not invalidate live owners;
dead owners become failed and require an explicit new run. See
[background-jobs.md](background-jobs.md) for configuration, recovery and the
remaining API-owned tasks.

## Cost and latency constraints

Hosted Postgres meters egress and charges a network round trip per statement.
Two rules follow, and both have already been paid for once:

- Every multi-row `select(Fill)` passes `.options(*FILL_LIGHT)`, and
  fill-returning endpoints respond with `FillOut`, never a raw `Fill` — FastAPI
  dumps all model fields, which would lazy-load one legacy email body per row.
- Enrichers and path metrics commit in batches and throttle `job_run` progress
  writes (`_throttled_progress`). Per-item commits were a SQLite-era pattern.

Polygon enrichment is bounded by the API call budget, not the database. The
rate is discovered rather than configured: calls run unpaced until Polygon
answers 429, and the number that succeeded in the preceding minute is the
budget — so a Basic key settles near its 5/min after one refusal and a paid
key (no per-minute limit) never paces at all. Per ticker the work is one
daily-bars call, one hourly-bars page per ~50 sessions needed, and one
minute-bars call per 60-day window of fill dates; every indicator is derived
locally from those bars. Adding a per-fill or per-indicator call reintroduces
the hours-long backfills this replaced: on a free key every extra call per
ticker costs about eight minutes across a 38-ticker week.

Frontend polling follows the same instinct: status/summary polls skip hidden
tabs and idle at 30–60s. Keep new polling loops on that pattern, and avoid N+1
fetches — batch, or extend a shared API response.

## Historical data and live quotes are different problems

Enrichment is historical and cached: Polygon bars for the fill minute and the
indicator series, Alpaca bars for market context and the option path. Both are
bounded by an API budget and both write to disk caches, because the same fill
is enriched once and read forever.

Live quotes are not that. `app/engine/quotes.py` prices open positions on
demand, holds results for 60 seconds in memory, and caches nothing to disk. It
dispatches on `QUOTES_PROVIDER`: `yfinance` (the default, unofficial, one
option-chain download per contract) or `tradier` (licensed, consolidated, every
position in one request), falling back to yfinance whenever Tradier errors.

Keep the two apart. A live quote must never be written into a fill's
`*_at_fill` columns — those describe the fill minute, which a quote taken now
is not — and a vendor's greeks carry their own `updated_at` because they are
refreshed hourly, not live. `docs/tradier-integration-plan.md` has the whole
assessment, including why Tradier is not a candidate for the historical side.

## Frontend

For stocks and ETFs, the private Charts workspace (`/charts`) reads today's Tradier candles and
batched watchlist quotes through `/charts/workspace`. Completed New York
intraday sessions load on scroll through `/charts/history` from explicit
Alpaca SIP/raw minute requests and a persistent complete-session file cache,
and daily/weekly pages (`interval=1D|1W`) come from Tradier's whole daily
history, read once per symbol per New York date into memory. Every price is
shown split-adjusted: splits come from Alpaca corporate actions (a small file
per symbol, refreshed daily) and are applied to copies at display time, so the
raw caches never change. Session hours, holidays and early closes come from Tradier's market calendar,
kept on disk per completed month. One API-owned Tradier WebSocket
fans out valid trade prices through private `/charts/stream` SSE to visible tabs,
each following up to five stock symbols (the main one and four held by panels),
plus its watchlist. VIX and US10Y are separate index observations from Tradier,
not stock trades: `chart_indices.py` supplies 4h/1D, TNX/10 yield-percent
conversion, finite intraday history and no stock split/volume semantics. They
do not join the stream; see [Macro data boundaries](../charts-workspace.md#macro-layout-vix-and-10-year-yield).
The 15-second REST refresh reconciles candles, volume and studies and remains
the fallback when streaming is unavailable. Level alerts (`level_alert`,
`level_alert_event`) are judged in the same API process by
`level_alert_monitor.py`, with or without a tab open. It adds alerted symbols
to that one stream, reads 1-minute bars through the chart feed's budget for
closed candles and stream gaps, and sends phone messages through `phone.py`:
the Telegram bot when it is configured, otherwise the ntfy topic in
`/etc/tradejournal/alerts.env`. Every stock/ETF chart is on one
split-adjusted price basis: Alpaca corporate actions (one small cached file per
symbol, refetched once per New York date) say which splits happened, and
`chart_adjust.py` adjusts copies of bars at display time, so the raw history
cache is never edited and dividends are not adjusted. Chart
calculations and temporary bars are separate from historical enrichment, and
execution markers are read-only journal views. Layouts, watchlist,
horizontal levels and drawings are one JSON document in `chart_settings` (`/charts/settings`,
saved only on top of the revision the client last saw, and never losing a
top-level field a save leaves out), with a browser copy
for when the server is unreachable. Daily option open interest and volume
snapshots (`option_chain_snapshot`, with a per-session status in
`option_snapshot_day`) are written only by the after-close `options_snapshot`
sync job. Live option chains for the chart (options levels, the strike
ladder, the Forecast tab and the range bands' once-a-session expected-move
captures) are kept only in the API process's memory by `options_feed.py`,
within 24 of the options budget's 30 reads a minute; a restart reads them
again. The morning `rvol_history` sync job writes nothing to the database:
it stores completed SIP sessions in the chart history's disk cache, from which
the workspace builds each symbol's relative-volume baseline. See
[chart boundaries](../charts-workspace.md).

Next 16 App Router, React 19, Tailwind. `frontend/lib/api.ts` holds the typed
API client and defaults to `http://localhost:8080` when
`NEXT_PUBLIC_API_URL` is unset. Table logic is shared through
`components/DashboardTables.tsx` and `components/TradesTable.tsx` — reuse them
rather than writing a fourth table.


## Optional authenticated browser access

The default installation remains private and unauthenticated. The
[cloud-browser contract](cloud-browser-auth-contract.md) adds an opt-in
backend session/capability boundary and two frontend profiles: private owner
access through Tailscale, and a disabled restricted assistant frontend.
The same-origin handler strips caller identity/service headers; authenticated
server reads carry the current session, never a shared owner fallback. A
public-profile credential can only transport assistant sessions. In secure
mode, unknown routes/identities are denied, market-only chart responses omit
journal data, and selected-run/record reads enforce resource grants.

New authentication metadata belongs to the existing database and Alembic;
financial records/hashes are preserved. In-process workers do not depend on
browser sessions. The separate assistant process binds loopback port 3001,
is not auto-enabled, and ships with no public TLS ingress. The actual Dot
browser/HTTPS trial and live exposure approval remain separate gates. The
legacy owner frontend and raw private API must never be published.
