# Domain rules

Invariants that must survive any change. These are the canonical copy — this
is the file to update when a rule changes.

Highest-risk areas, where extra care is warranted: PnL math, FIFO
reconstruction, Gmail/email parsing, fill dedupe, account identity,
reconciliation outputs, nullable enrichment fields, and frontend data-fetch
patterns that can create N+1 calls.

## Fills and trades

### Practice decision records (A1)

- `decision_record` is separate from account fills, FIFO trades, Strategy Lab
  runs and factory ledgers. Creating a decision never creates journal activity.
- A record is immutable. Retrying its operation ID with identical content
  returns the original; changed content conflicts. Corrections require a new
  operation and record.
- `decision_context` is an immutable server-generated market packet. A
  `DecisionRecord` references one context and copies its exact evidence hash;
  later packets cannot rewrite it. The packet has a source completeness limit:
  only completed minute-bar price facts are eligible for a TAKE reference.
- A decision record itself stays `practice_draft_unarmed`. Paper state lives
  only in `decision_event` (A2): `POST /decisions/{id}/arm` checks a TAKE
  against the complete `shadow-isaac-p0-v1` policy in `app/engine/paper.py`
  and stores its hash on the `armed` event. Never infer an execution from a
  record without events.

- The approved browser sample exercise uses `practice-sample-long-15m-v1`,
  `sample_fixture` facts and `simulated_raw` basis. Sample records stay unarmed,
  and A2 refuses their distinct schema. Its internal sample validation cannot
  relax the ordinary raw Alpaca requirement or imply P0 eligibility.

- The separately selected `practice-sample-replay-long-15m-v1` record schema
  uses a salted, precommitted invented continuation and relative sample clock.
  Only the guarded sample factory admits its scoped replay start. Atomic sample
  events use `sample_replay_` types and no notification delivery; the live P0
  watcher ignores them. Outcome snapshots and original decisions stay immutable.
  P0 rejects sample schemas before any existing-event retry. See the
  [sample replay contract](dot-sample-replay-contract.md).

### Practice paper events (A2)

- `decision_event` is append-only; the unique (record, key) and (record, seq)
  pairs keep retries and restarts from recording an economic event twice. A
  position is always `paper_execution.fold` of its events, never a stored row.
- The rules (trigger, next-minute fill, guard, stop-first, two-session time
  exit, `p0-cost-v1`) are the pure `app/engine/paper_execution.py`; the level
  alert monitor's loop runs `PaperWatcher` on Tradier's consolidated minutes.
- A trigger detected more than `MAX_DETECTION_DELAY` (300 s) after its bar
  closed is `missed_trigger`, never a backdated entry. A missing minute or a
  split during the hold makes the outcome `unresolved`, never filled forward.
- Paper events never write fills, trades, accounts or the factory ledger.
  Delivery columns are an outbox; sending never changes the event.

- `fill` is the source layer. `trade` and `tradefill` are derived and are safe
  to wipe and rebuild.
- `contracts` is the quantity field for **both** stocks and options.
- Stock quantities may be fractional.
- Option `price` is total premium **per contract in dollars** — divide by 100
  for a per-share price before passing it to Black-Scholes.
- Robinhood's option confirmation email changed on 2026-09-18: "average price
  of $X per contract" now quotes the **per-share** premium ($3.30), where it
  used to quote the per-contract total ($785.00). `email_parser` multiplies by
  100 for emails executed on or after that date and keeps older ones literal —
  pre-switch totals under $100 are common, so a magnitude test alone would
  corrupt history on a resync.
- Stock `price` is per share.
- `raw_email_id` is the dedupe key for imported fills. Manual fills use
  `manual:` prefixes, Webull fills use `webull:{event_id}`, fills written from
  Robinhood's order history use `robinhood:{order_id}` (below).
- `fill.executed_at` is stored as a timezone-free America/New_York wall
  clock. Normalize aware Gmail and Webull source times to that clock before
  persistence; PostgreSQL otherwise converts them through its server timezone
  before writing the `timestamp without time zone` column. Historical rows
  can mix this convention with UTC clock values, so repair only against
  verified source messages; `backend/scripts/repair_gmail_fill_times.py`
  plans and applies that guarded correction. The fresh PostgreSQL migration
  path declares the same timezone-free type as the model and production.
  A repair retains saved AI trade and daily reviews but marks analyses based
  on affected trades as stale until regenerated; stale AI flags are excluded
  from summary counts.
- Synthetic option expiration closes use 16:00 New York wall time with no
  timezone attached, matching the `trade.closed_at` column. Passing an aware
  datetime to PostgreSQL shifts the saved clock to UTC. The guarded
  `backend/scripts/repair_expired_trade_times.py` corrects only rows that
  exactly match that historical shift, refreshes affected same-day sequence
  fields on fills, and invalidates the expired trades' path metrics.
- Worthless expiration subtracts remaining long-option cost basis but credits
  remaining short-option premium. Previously realized partial closes retain
  their result in both cases.
- Manual fills default to `backend/data/manual_fills.json` and are restored on
  startup and during a resync. `TJ_MANUAL_FILLS_BACKUP` explicitly
  overrides that path for isolated tests; backup and restore use the same
  configured path. Pytest and each Playwright browser configuration provide a
  disposable location so startup restore and `POST /fills` cannot consume or
  replace the developer's backup.
- The FIFO sort key is
  `(executed_at, opens-before-closes, str(fill.id))`. Opens must sort before
  closes at equal timestamps, or a close is orphaned and its entry lots get
  written off as expired worthless.
- An open option is written off as expired worthless by the first rebuild at
  or after 16:30 New York on its expiration day (`reconstructor.expiry_cutoff`,
  read from the New York clock, never the server's date). Until that rebuild
  runs it stays open with no loss. The level alert monitor asks for that
  rebuild itself: every five minutes it queues one `trade_rebuild` job when an
  open option is past its expiration and no sync job is active
  (`LevelAlertMonitor.settle_expired`, `sync.queue_expiry_rebuild`), so a
  Friday expiry is written off before the 16:45 week review. The same check
  (`fills.has_unmatched_fills`) and the scheduled sync also rebuild when a saved
  fill is in no trade or a saved roll can now be matched, which happens when an import commits and the rebuild
  after it never runs. A close with nothing to close does not count.

### Known: same-timestamp ordering is arbitrary

When two fills share an `executed_at` **and** are both opens (or both closes),
FIFO order is decided by `str(fill.id)`, a random UUID. It is stable for a
given set of fill rows, so rebuilds reproduce the same PnL, and a resync keeps
the ids of the fills it corrects. Multiple prints of one order at the same second are
common. Changing the tie-break is a PnL-semantics decision, not a cleanup.
Quantify the current database first with
`backend/scripts/analyze_tiebreak_impact.py`; the script is read-only and does
not choose a replacement ordering.

A test fixture only exposes that PnL difference when matching leaves some
different-priced lots unconsumed, such as a partial exit. A full exit consumes
every lot, so its total realized PnL is invariant to their FIFO order.

**Measured, 2026-08-27** (Neon dev branch: 4,326 fills, 1,556 trades, 108
same-timestamp same-class groups):

| Ordering | Total realized | vs `id` | vs `id`, closed/expired only |
|---|---|---|---|
| `id` (current) | $15,678.35 | — | — |
| `raw_email_id` | $15,678.38 | +$0.03 | **$0.00** |
| price ascending | $15,678.38 | +$0.03 | **$0.00** |
| price descending | $15,678.35 | $0.00 | **$0.00** |

105 trades (6.75%) sit in a same-timestamp group. 104 of them reconstruct
identically under every candidate. The single mover is one **open** MSFT
position, which is why realized PnL is unchanged in every column: no closed
trade in this database has ever depended on the tie-break.

**Decision: keep `str(fill.id)`.** Not because it is principled — it is not —
but because no realistic alternative is either. `raw_email_id` is a Gmail
message id, chronological only among Gmail-sourced fills; against a Webull or
manually created id it sorts just as arbitrarily, which is what "comparable
pairs" means in the script output (100.00% concordant over 8,901,713 such
pairs, 1 inversion). Switching would move $0.03 on an unrealized position and
require rebuilding 1,556 trades through PnL code.

This conclusion is a property of the **data**, not the design. A partial exit
against same-second lots at different prices could move real money at any
time, and nothing would flag it. Re-run
`backend/scripts/analyze_tiebreak_impact.py` (no arguments; read-only) before
trusting the numbers above, and re-decide if the delta stops being noise. The
seed fixture exposes a changed tie-break as a failing test, so a future change
is verifiable rather than hopeful.

## Journal analytics

- Analytics filters final close dates in New York time and uses exact account
  IDs. Only dated closed/expired positions belong; open positions and their
  partial realized P&L are excluded. Missing P&L and returns stay unavailable
  and have explicit coverage counts.
- Win rate uses recorded P&L, including breakevens in its denominator. Dollar
  expectancy is mean P&L, not an R-multiple. Closed-trade drawdown aggregates
  simultaneous closes before measuring peaks; it is not account drawdown.
- Repeat-entry classification uses full same-account/ticker/day trade history
  before filtering. Simultaneous first entries share a group; scale-in fills
  inside a position do not become separate trades. Tags may overlap.
- [Analytics definitions](../analytics.md) describe the concentration,
  breakdown, sample, and coverage semantics.

- A day's realized P&L is the trades that closed that day, whole, by New York
  date: on the dashboard, the review calendar, the day page and the daily
  review's own numbers. A trim on a position still open is in no day's figure;
  the day page says so when it is part of Marked P&L.

## Accounts

- Roth IRA `8267` and Individual `1113` are the live accounts.
- Roth fills with a blank `last4` are merged into canonical `8267` at startup.
- `account.last4` is unique; account identity bugs are a known live issue class.

## Email import

- Partial-fill Robinhood option emails are **deliberately skipped**. They
  report cumulative filled counts, so a 3-of-13 email followed by the final
  13-of-13 email would import 16 contracts. Only `"Option order executed"` is
  in `OPTION_SUBJECTS`. See `backend/scripts/find_phantoms.py`.
- An ordinary import searches from a day before the newest fill.
- A resync (`fills.resync_from_gmail`, both the route and the job) reads every
  email since January 1, 2024 before it changes anything, and stops if one
  cannot be fetched. Then, in one transaction, it rewrites the fills that differ
  from their email under the same id, adds missing ones, matches rolls
  again and rebuilds. A fill with no readable email stays and is counted. Rolls
  are matched oldest first, as a fresh import would (`option_rolls.resync_rolls`),
  and legs keep their ids, so a rolled trade keeps its review and tags. A roll the
  whole book makes ambiguous keeps the contracts it had while they still pass
  the rules above; otherwise its legs go. Edits to a leg are undone. Edits made
  to an imported fill are undone. A corrected fill's market context is removed
  first, because Postgres enforces that link, and enrichment writes it again.
- An option email with no year in its expiration is read as the next such date,
  so a contract more than a year out needs its expiration corrected by hand.
- The poller still lists partial-subject message ids. After the first fetch,
  their ids are recorded in `backend/data/gmail_skipped_message_ids.json` so
  later syncs skip them without putting sentinel rows in `fill`.
- A Gmail notification is a hint, never the source of what to import. The
  real-time path reads Gmail history from the cursor in
  `backend/data/gmail_history_cursor.json` and advances it only after the
  import commits; with no usable cursor (first run, or history expired after
  about a week) it falls back to the ordinary search. Watch renewal may seed a
  missing cursor but never moves one.
- Both paths share one fetch-and-parse loop and the `raw_email_id` dedupe in
  `_import_fills_from_gmail`. Messages found through history are checked by
  From/Subject headers first; anything that is not a Robinhood execution email
  is never downloaded in full.

- Robinhood's two-leg email ("Option Order Executed", "2 CRWV 2-Option
  Strategies") names no contracts and no price per leg. `optionrollorder`
  keeps its facts, and `option_rolls.resolve_rolls` runs before each rebuild.
  With exactly one open contract of the quantity that later sales leave unsold,
  and one contract with no earlier fill whose later sales reach exactly the
  quantity before any buy or next two-leg order, same account and type, it adds
  two `roll:` fills: the old leg closes at FIFO cost and the new leg opens at cost
  plus the debit. The total is exact; the per-contract split is not a broker
  price. Otherwise, or if the email says "credit" next to its usual "average
  price" wording, the order and every later
  one on that ticker stay unresolved and the copilot's position read says so. A
  resolved roll is not revisited and its fills are never rewritten by a rebuild (a
  resync does match again, and a roll that turns up after a later one on its ticker
  was resolved waits for it), so
  a two-leg order that was not a roll can still pair wrongly while its other
  contract is unsold, and one unrelated orphan sale of the same
  quantity is indistinguishable from the new leg: the email cannot tell them apart.
  A two-leg email in any other wording is only logged as a parse failure.

## Fills from Robinhood's order history

Off unless `ROBINHOOD_FILLS_ENABLED` is `shadow` or `true` and the read feed is
on ([operator note](../robinhood-order-fills.md)).

- The email stays the journal's record. An order-history execution is recorded
  once per Robinhood execution id in `robinhood_execution` and is
  **provisional**: it never becomes a fill and never reaches FIFO, trades or
  P&L, except where no email will ever come. Today that is only a filled
  recurring stock buy (`placed_agent: "recurring"`), written in `true` mode as
  one fill per order (`raw_email_id` `robinhood:{order_id}`, id
  `uuid5("robinhood-order:{order_id}")`, the executions' volume-weighted price,
  the last execution's New York time), and only when no journal fill already
  pairs with it. Index options (SPXW) are not written until their order shape
  is observed.
- With `PROVISIONAL_FILL_ALERTS=true` (off by default), a provisional long
  option **first buy** the journal does not hold yet may send three of the
  owner's position pings early (`app/engine/provisional_alerts.py`): the
  at-entry cut line, the cut-line cross and the no-exit check, each under its
  own existing switch. Still no fill, trade or P&L is written. When the email
  arrives, the regular sender records its own row as already sent (no second
  ping) when that early ping was delivered for the same account and contract
  within five minutes of the first entry fill. A restart resumes unjudged same-day cut lines, including late
  buys still open in regular hours. Journal fills skipped because of age, closure or session have a reason.
  A dated last trade or a one-minute bar low can establish the cross alongside the midpoint. The cross time
  and delivery time are separate. The response window starts with delivery.
- Pairing is per order (one email is one order): same account last four,
  instrument, ticker, buy/sell and option contract; quantity equal to the sum of
  the executions; price within half a cent a share of the volume-weighted
  average; the email's minute within five minutes of the executions (a manual
  fill: the same New York day). A working order is never paired or listed as
  missing; identical orders pair one to one with the closest unpaired fill, and
  a matched pair once made is kept. A fill another order already took is never
  reused. Exact pairs are made across all orders before any near miss; a near
  miss becomes a `mismatch` only after the order's 30-minute email grace and is
  paired again each pass. Every written fill, whatever its age, is checked for
  a same-day, same-quantity fill from another source (a possible duplicate).
- A disagreement is a `mismatch` with both versions in
  `robinhood_reconciliation`; it never changes a fill. An email with the
  quantity of an order already written (same account, stock, side, within five
  minutes) is not imported (no second fill): it is recorded on that order's
  row, and the import treats its id as known. An email of another quantity is
  another trade and is imported as usual. Two-leg orders are left to
  the roll email.
- One pass (record, pair, write, rebuild) is one transaction; a failure leaves
  nothing behind. Off and shadow leave fills, trades and P&L byte-for-byte
  unchanged. Only an account's last four digits are stored or shown.
- Both resyncs (`POST /fills/resync-all` and the background
  `/sync/resync-all` job) keep `robinhood:` fills, like `manual:` ones: no email
  will re-import them.

## Enrichment

- Every enrichment field is nullable. Guard before display, calculation, or
  putting it in an AI prompt.
- Market setup flags remain NULL when the bar or comparison level needed to
  decide them is missing. Zero means an observed negative, not missing data.
- "At fill" daily indicators — both the Polygon columns on `fill` and the
  Alpaca fields on `fill_market_context` — intentionally use the last completed
  daily bar **strictly before** the fill date. The fill day's own daily value is
  computed on that day's close and would leak the future. Same for hourly EMA-9
  (prior completed hour). **Do not "fix" this back.**
- Polygon minute/hour bar keys use real America/New_York conversion via
  zoneinfo. Fills enriched before that fix during EST months are one hour early;
  a forced re-enrich corrects them from cache.
- Alpaca daily cache validity must cover the requested date **range**, not
  merely be young by file age: the last cached bar must reach the latest
  completed session and the first must start within a week of the requested
  start (`_daily_cache_covers`), because one file per ticker serves every
  caller's window. Stale coverage is the usual cause of missing
  RSI/EMA/MACD/ATR on recent trades — check it before touching indicator math.
- On the SIP feed (`ALPACA_DATA_FEED=sip`; production uses IEX) the account
  serves full history but refuses any request that reaches the last 15
  minutes with a 403 ("recent SIP data"), which `_alpaca_get` returns as no
  bars at all. A daily request ending today counts, even after the close, so
  `scripts/backtest_market_map.py` stops its daily request the day before
  `--end`.
- Sequence metrics on `fill_market_context` derive from `trade` rows, so trades
  must be rebuilt **before** Alpaca enrichment runs.
- Entry context uses only completed minute bars (`bar start + 1 minute <= fill
  time`). The underlying price is the last completed close, a historical proxy,
  not an execution-time quote; `entry_context_as_of` records that bar's end in
  New York wall time. Opening ranges are unknown until 09:35/09:45;
  the gap requires the actual 09:30 open, never an opening-range extreme.
  Bought puts and sold calls have bearish underlying exposure. Unknown option
  direction stays null. Context uses the reconstructor's 15:00 close bucket;
  the legacy `is_overnight` field means outside regular hours, not an overnight hold.
- `calculation_version` distinguishes corrected context/path math from legacy
  rows. The additive migration leaves legacy versions null. Unforced work
  selects obsolete versions within its requested range; it does not backfill
  the entire production database merely by applying a schema migration.
- Option excursions use minute bars for windows up to `MAX_PATH_WINDOW_DAYS`,
  with FIFO open quantity and cost basis changing at each fill. Fill minutes
  and bars outside the holding interval are excluded. Multi-day daily highs
  are not substituted. These are observed estimates; missing minutes can hide
  larger moves, and bar extremes are not executable quotes. Long windows and
  missing bars remain unavailable. Option paths wait until the closing session
  is final, and pre-final option cache files are refreshed.
- Peak **open** PnL excludes realized exits. Peak **total** PnL includes realized
  partial exits plus the remaining open PnL; capture and giveback use this total,
  including final realized PnL as an observed endpoint. Option MFE/MAE percentages
  use the open cost basis at each sampled minute. Underlying exit efficiency
  and first-order greeks attribution are left null for scale-ins/outs rather
  than applying the maximum position to every move.
- Option position-path money and exposure arithmetic use Decimal values.
  Capture ratios and time to a positive peak stay null if the peak rounds to
  zero at the persisted six-decimal dollar precision. Genuine representable
  positive peaks are retained. Completed-minute VWAP and day-range position
  use Decimal arithmetic and half-even rounding (four and two places,
  respectively), so binary-float residues cannot change rounding ties.
  These corrections are identified by `position-path-v3` and
  `entry-context-v3`; older stored rows remain stale until recomputed.
- The audit is read-only against existing cache files and independent reference
  math. Missing evidence cannot pass; old versions stay stale even if values
  match. Same-cache agreement is not broker/source verification.
- Greeks PnL attribution on `trade_path_metrics`
  (`attr_delta/gamma/theta/vega/residual_pnl`, plus `entry_iv`/`exit_iv`)
  depends on Polygon-enriched entry/exit greeks: run Polygon enrichment before
  the path job. Attribution fields are options-only and all nullable.
- The dashboard's Alpaca "All history" control must send
  `range=all&force=true`. `force` alone only reprocesses the selected range.
- Polygon daily indicators (SMA 20/50, EMA 9/20, RSI 14, MACD) and the hourly
  EMA-9 are **computed locally** from Polygon daily/hourly aggregates
  (`polygon_daily_indicators` / `polygon_hourly_ema` in
  `app/engine/indicators.py`), not fetched from `/v1/indicators`. The
  formulas reproduce Polygon's endpoints bit-for-bit for the same bars —
  first-close-seeded EMAs reported from bar `window`, Wilder RSI seeded at
  bar 14, MACD signal iterated from bar 1 — and `tests/test_enricher.py`
  pins them against real Polygon output. Do not "correct" them toward the
  textbook (SMA-seeded) forms: that silently changes stored values.
  `compute_daily_indicators` (Alpaca path, `fill_market_context`) is a
  separate implementation with its own conventions; keep them apart.
- Polygon bar caches (`_v2_aggs_bars_{day,hour}_{TICKER}.json`) record the
  window they cover and are refreshed when a fill needs a later session, so
  indicators track new sessions. (The old per-series cache had no date in
  its key and was never refreshed, so a ticker's indicators froze at the
  day they were first fetched.) Minute bars stay cached per (ticker, day)
  under the original key; multi-day fetches write the same files.
- Polygon call budget is **discovered, not configured**: the enricher runs
  unpaced and learns the rate from a 429 — the number of calls that succeeded
  in the preceding minute is the budget, so one refusal finds a Basic key's
  5/min exactly and a paid key never paces. The rate steps back up after five
  quiet minutes so a transient refusal is not permanent.
  `POLYGON_CALLS_PER_MINUTE` is a **ceiling**, not a target; leave it unset
  unless you mean to stay below what the plan allows. Never pin it to a
  free-tier number in `.env.example` — that silently caps every paid key.
- The symbol info News tab also reads Polygon (`/v2/reference/news`), through
  this same limiter but off the enrichment path: it only reserves a slot
  (never waits more than two seconds, never retries), caches 15 minutes under
  `backend/data/symbol_info/v1/polygon/`, and a 429 there calls `note_refusal`
  like any other, so it also slows enrichment. Keep it behind the News tab and the
  chart's news layer (T3.5), which share one read per symbol.
- The Short tab (T3.1) reads three more Polygon endpoints (`/stocks/v1/short-interest`,
  `/stocks/v1/short-volume`, `/v3/reference/tickers/{t}`) the same way, cached one
  day per symbol, only when that tab asks.
- Cache markers: empty Polygon responses are cached as
  `{"_empty_cached_at": ts}` (1 year for finalized history); an empty bar
  window is retried weekly. Delete the file to force a retry.
- Live "today" data must use `fetch_snapshots` / `fetch_minute_bars_live`,
  never the cache. The persistent minute cache never expires and must not be
  written with partial intraday data.

## Rebuilds

- Normal rebuilds **reuse** trade path metrics. `_rebuild_trades()` snapshots
  `trade_path_metrics`, rebuilds, then re-inserts only rows whose
  `inputs_fingerprint` still matches. Use
  `_rebuild_trades(..., preserve_path_metrics=True)` for incremental rebuilds.
- Normal rebuilds preserve saved trade reviews, roll groups and tag links for
  surviving stable trade ids. Changed trade summaries mark saved trade/daily
  reviews `source_data_stale`; removed ids are not reassigned to another trade.
  Path fingerprints include contract identity and fill enrichment. A separate
  market-input fingerprint invalidates paths when context changes; failed runs
  may retain values only from the same calculation version and input hashes.
- Nothing calls `_clear_derived_trade_data` + `_persist_rebuild` outside
  `_rebuild_trades`: a resync goes through it too.

## Sync pipeline

- The full pipeline runs Gmail sync, fill check, rebuild, Polygon, Alpaca and
  trade-path work. It skips the rebuild step when Gmail saves 0 new fills and
  no open option is past its expiration (only a rebuild writes an expired
  option off, and a quiet day or a weekend brings no new fill to start one).
- Polygon enrichment is launched in the background: pipeline success does
  **not** mean Polygon finished. Check `GET /fills/enrich/status` separately.
  Path metrics computed before it finishes lack greeks attribution; the next
  scheduled run fills that in.
- "Missing work" is field-level, not row-level (`_polygon_fill_ids`,
  `_alpaca_fill_ids`, `trades_needing_path_metrics`). The 17:00 run enriches
  the day's fills before minute bars are final (20:05 ET) and before the
  same-day hourly bar is published, and new columns start empty on old rows,
  so rows with empty VWAP/underlying, hourly EMA-9, daily RSI, path MFE, ATR
  multiples or attribution are reselected until the data exists. Gaps known to
  be permanent are excluded so they are not retried forever: fills older than
  the Polygon history window, option prices with no implied volatility, path
  windows over `MAX_PATH_WINDOW_DAYS`, and attribution/ATR whose inputs are
  still empty. Unforced runs pass `keep_existing`, so a failed fetch retains
  compatible stored values; old versions are never mixed into corrected rows.
  `GET /market-context/coverage`
  reports these rows as `*_incomplete`.
- Daily review is intentionally **not** part of "Sync Everything" or the Gmail
  push pipeline. Do not re-add it. It runs on request (the Daily Review button)
  and from its own opt-in nightly timer (`app/jobs/plan_reviews.py`), both through the Anthropic API (`app/ai/api_runner.py`). The nightly run reviews only the latest trading day (when
  it has no review, gained trades since, or went stale) and never backfills:
  a past day gets a review from its own button. It stops when no API key is
  set. One trade's review (`app/ai/reviewer.py`, the trade
  page's button) follows the same rule and reads the same day context for the
  trade's New York open date.
- The monthly review (`app/ai/monthly_reviewer.py`) counts a trade in the month
  it closed (New York), the dashboard's rule. The nightly run writes last
  month's review on its first run of a new month, and again later only if the
  saved one was written before the month ended or covers fewer trades than
  have since closed in it; a month can be (re)written from its own page. It reads statistics, never fills.
- The review's day context (`app/ai/review_context.py`) is read as of the
  review day, except the trader's saved chart levels, which are their current
  levels and are labelled so to the model. Every part degrades on its own into
  the review's gaps; none may fail the review. `app/data/macro_calendar.json`
  (FOMC, CPI, jobs reports, from the Fed and BLS) must be extended before its
  `covers_through` date; after it, reviews report the calendar as a gap. Its
  `market_closed` NYSE holidays make "next trading day" skip closures; a
  release on a closed day (the BLS publishes on Good Friday) is shown as
  landing before the next open.
- `webull_listener` is a persistent listener, not a finite sync job.

## Strategy Lab

- A `strategy_version` with any `strategy_run` is locked for Pine source,
  parameters, and result-affecting assumptions. Fork it to test a change;
  status and research annotations may still change.
- Import is a non-persistent preview followed by a commit that re-uploads the
  same bytes and verifies source, version and preview fingerprints.
- Source timestamps require an explicit IANA timezone and are normalized to UTC.
- Simulated rows never enter `fill`, `trade`, or `tradefill`.

## Strategy factory

- The live ledger is `research/ledger.jsonl` on branch `factory/ledger`,
  which is never merged; main's copy is the state when the factory was
  merged. `scripts/strategy_factory.py` refuses to write the default ledger
  from any other branch.
- Every distinct attempted ID stays in the research ledger and counts toward
  the confirmation bar, including screen failures, interrupted reservations
  and hand research. Multiple records of the same ID count once. Deleting or rewriting a
  line lowers the bar for every later idea; never do it.
- Each stage loads only its own data: the screen through 2024-09-30,
  confirmation through 2026-03-31, the holdout only for a candidate that
  passed confirmation. Holdout results are never used to design or tune an
  idea; the weekly brief reduces them to passed or failed.
- A spec is judged as written. Changing it after seeing its confirmation
  results makes a new candidate with a new id, and it pays the higher bar.
- A building block added later must leave every earlier spec's id and trades
  as they were: a new setting stays out of `canonical` while unset
  (`LATER_EXITS`), and a model that names no features reads the original ten
  (`MODEL_DEFAULT_FEATURES`), never the whole growing list.
  `test_strategy_factory.py` pins the committed specs' ids.
- Weekly proposals trade the core universe at the default costs; the review
  refuses a proposal that picks tickers or changes costs.
- The forward evidence (`discovery_forward`) loads discovery data only and
  feeds the brief alone; no gate reads it, so it never changes a verdict.
- Whoever proposes sees only the brief. A Claude Code session answering it
  (`/factory-week`) must not read the ledger, the reports or the trade files
  before its answer is judged, and does not propose again after reading
  results; the next run starts in a fresh session.

## Charts

- Chart data is display-only. Candles, adjustments and indicators never write
  to fills, trades, P&L or the enrichment caches, and chart code never reads
  those caches as chart history.
- One price basis, **split-adjusted**, for every interval. It is a display
  layer over raw bars (`chart_adjust.py`, pure): the stored Alpaca SIP session
  files stay raw and are never rewritten, and a split is adjusted exactly once
  (Tradier's daily bars are checked per split, not assumed). Split records come
  only from Alpaca corporate actions (`chart_splits.py`); a missing record is
  disclosed on the chart and never guessed, and a jump that merely looks like a
  split only warns. Dividends are not adjusted and the chart says so.
- Fills and P&L are never adjusted. Fill arrows are timestamps; a saved level
  keeps the price and the New York date it was drawn (`drawn_on`) and is moved
  at display time by splits after that date, so a split never rewrites the
  saved record. Only the user does: dragging a level (C1.1) saves the price it
  was dropped at, on the chart's current basis, with that New York date, and
  undo restores the previous record exactly. Drawings (C1.2) follow the same
  rule: every anchor is a time and a price, never a pixel or a bar index; a
  split after the drawing's `drawn_on` divides all its prices; and a drag saves
  every anchor on the current basis dated that day, while a color, width or
  text change keeps the saved prices and date. The context menu (C1.3) changes
  only a level's label or color, an item's `hidden` or `locked` flag, or adds
  a duplicate that keeps the original's prices and `drawn_on`; none of them
  moves a price. The layers panel (C1.4) locks, unlocks or deletes many items
  as one undo step under the same rule, and going to an item moves only the
  view.
- Automatic levels (`chart_levels.py`, pure) take the premarket range, the
  opening ranges and the prior day from the fill-context functions in
  `indicators.py`, so the chart and stored fill context agree on the same
  bars; do not re-derive them in chart code. A level whose bars are missing is
  absent with a reason, never taken from an older session. Missing trading
  sessions anywhere in the daily tail suppress swings and ATR. A tenth of
  prior daily ATR caps a zone's total width and defines proximity; contact and
  closes across use the visible bounds. Current-combination history begins at
  its latest confirmation; any moving member disables fixed history. Event
  timestamps are candle closes and labels state direction, not strength.
  Landmark counts do not claim independent evidence or a signal.
- Chart relative volume (`chart_rvol.py`, pure) is fill context's
  `compute_rvol_time_adjusted` evaluated at every minute, and a test holds
  them equal on the same bars; change both or neither. The baseline needs all
  20 open market-calendar sessions before the target date stored on disk;
  a stored empty symbol session remains in that window. At least five sessions
  must have traded by the candle minute. Today uses its prior window; loaded
  historical regular-session candles use their own prior window, from disk
  only with no lookahead. Missing windows stay building, never a shorter
  baseline. Extended-hours candles have no RVol.
- The chart settings document belongs to the frontend, but a save never drops
  a top-level field it leaves out (`PUT /charts/settings` keeps the stored
  value). A tab still running an older build cannot erase a field a newer build
  added; clearing a field means saving it empty, and the frontend always sends
  every field it knows.
- Daily and weekly bars come only from Tradier's daily history, never from
  minutes. The whole series is read once per symbol per New York date into
  memory (no disk copy: the provider rewrites adjusted history after each
  split) and indicators are computed over it whole, so pages are slices.
- VIX and US10Y charts use index-native values, not equity sessions, volume or
  split adjustment. US10Y is explicit TNX:CGI divided by ten in yield percent;
  4h buckets retain provider hours. See [Macro boundaries](../charts-workspace.md#macro-layout-vix-and-10-year-yield).
- Charts pass `feed=sip` explicitly on every Alpaca request and never change
  `ALPACA_DATA_FEED`; IEX bars never reach a chart.
- Level alerts (`level_alerts.py` pure, `level_alert_monitor.py`) fire once per
  arming, and the unique (alert, generation) event row is the only
  deduplication: never add a second detector that records without it. Phone
  delivery is a separate at-least-once outbox on that row. An alert keeps its
  own price on the chart's basis as of `created_on`, moved by later splits
  like a saved level, and never follows a level the user drags. An alert
  message states what price did, never a signal.
- Option snapshots (`options_recorder.py`) are taken only for the session in
  progress, between 15 minutes after the regular close and 20:00 New York, and
  never rewritten. Open interest history cannot be fetched later: a missed
  session is marked `unavailable`, and a later capture is never filed under an
  earlier date. SPX and SPXW contracts stay apart by root.
- Option positioning (`options_positioning.py`, pure) reads one root at a
  time and labels every number: open interest and volume observed, walls,
  ranks and gamma calculated (Black-Scholes at the chart's price, never the
  provider's hourly greek), max pain inferred (payout weights must be complete;
  price attraction is unvalidated), signed gamma and the flip assumed and off unless
  asked for. A missing input leaves a value unavailable, never zero or a
  contract size of 100. Interactive option reads (`options_feed.py`) never
  wait for a budget slot and take at most 24 of the 30 a minute; only the
  nightly recorder waits.
- The range bands' expected move (C2.7) is the at-the-money straddle priced
  once a session, no earlier than five minutes after the open, from a chain
  read after that time and around a live price (today's newest minute, never a
  daily close, no older than two minutes), with all four option bid/ask event
  times known and no older than a minute, then fixed for the day. Missing,
  stale or future option event times cannot become a captured band. It is a price the options market
  charged for a move either way, never presented as where price will stay.
- On the chart (C3.1–C3.2), an option fill's price is the premium per contract
  and is never drawn on the price axis or called an underlying price. An
  option position's line is the underlying observed at its first entry, or
  nothing. A stock position's line is the first-in-first-out cost of the
  shares still open.
- A pre-trade plan's link to a trade (C3.6, `backend/app/engine/capture_links.py`) is anchored
  in the first entry fill's source identity (account plus `raw_email_id`) and
  resolved through `tradefill` on every read. A missing fill leaves it
  unresolved, never pointing at another trade. Links are suggested, never
  confirmed automatically. Timing compares the server's UTC receipt with the
  entry's New York minute: only intent received before that minute counts as
  pre-entry.

## Retired TradingView alert records

- The `v=1` webhook contract and parser are historical. C5.2 removed the public
  receiver and Pine alert source; do not restore a write route as part of chart
  alert work.
- Existing `tradingview_alert` rows and the Signals list/detail pages remain.
  The API exposes GET routes only, and the old analysis autostart worker is no
  longer started, so stored rows do not change during ordinary app operation.
- Preserve the table, Alembic revision, payloads and analysis fields. Deleting
  rows, dropping the table, removing the legacy `tj_ingress` role, or deleting
  saved credentials requires a separate user decision.

## Database access patterns

- Every multi-row `select(Fill)` must pass `.options(*FILL_LIGHT)` (from
  `app.models`), and fill-returning endpoints must respond with `FillOut`, never
  a raw `Fill`. `fill.email_subject` / `email_body_text` are legacy write-only
  payloads; FastAPI dumping all model fields lazy-loads one email body per row,
  which is one query per row before any bytes are counted. It mattered twice
  over on metered Neon egress; on the VPS database it is still an N+1.
- `GET /fills` takes `limit` (default 2000) and `offset`.
- On SQLite, avoid long write transactions in historical jobs, or `job_run`
  progress updates hit "database is locked".

## Daily Practice routine (A3)

`practice_run`, `practice_opportunity` and `practice_agent_call` are separate
from journal and factory records. One canonical ET day/P0 cohort predeclares all
five opportunities; assisted revisions retain the original link. Server-owned
A1 IDs enforce one immutable choice per actor/opportunity. Unobserved human or
agent choices never become SKIP. Independent reveal requires both commitments;
generic decision and paper routes enforce the same visibility. All five agent
choices commit atomically with completed-call status; a failed batch retains
its durable raw response/usage but no partial choices. New TAKEs and arm events
must belong to the run's ET session date; retries retrieve original records. A shared
opportunity can be armed through only one actor, even after its first plan is
terminal; global P0 arm and active-symbol caps remain authoritative.

The runner receives only allowlisted frozen market facts/policy, no human or
journal data/tools. Its JSON cannot select actor/context ownership or arm plans.
One reserved paid attempt per ET day includes uncertain completions; limits
and missing cost provenance remain explicit. The shared regular-session
underlying benchmark requires complete minute and no-split coverage, never
substitutes actor paper fills or actual journal P&L. See
[the complete A3 contract](a3-implementation-contract.md).

The [manual advisor/shadow fixture](advisor-shadow-contract.md) exclusively
occupies the existing A3 agent slot in a disposable demo database. It shares
the full-batch validator, retains an exact neutral projection and submission,
and exposes no provider/model or arm operation. Its capability is local-only,
expiring/revocable and checked under the SQLite writer lock after body reception.
Fixture prices cannot support a P0 TAKE. Advisor export before all five human
commitments durably marks the run assisted; manual inference provenance always
remains independence-unverified. Advisor text/grant digests never enter the
shadow packet, own receipt or ordinary Practice configuration projection.
