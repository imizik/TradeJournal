"""Reviewed route inventory. New routes require explicit classification."""

DOMAIN_ROUTES = frozenset({
    "GET /market-context/level-replay",
    "POST /market-context/level-replay",
    "GET /market-context/level-replay/results",
    "GET /market-context/level-replay/step",
    "POST /market-context/level-replay/step",
    "POST /market-context/level-replay/step/wait",
    "GET /market-context/level-replay/step/results",
    "GET /premarket/archive/{date}",
    "GET /scalp-shortlist",
    "POST /scalp-shortlist/{day}/decisions",
    "GET /company-research/researchers",
    "GET /company-research/companies/{identifier}/comparisons",
    "GET /company-research/companies/{identifier}/numbers",
    "PATCH /company-research/findings/{identifier}",
    'POST /company-research/assignments',
    'GET /company-research/assignments/{identifier}',
    'POST /company-research/assignments/{identifier}/import',
    'GET /company-research/companies/{identifier}/assignments',
    'GET /company-research/companies/{identifier}/findings',

    "GET /company-research/jobs/{identifier}",
    'GET /company-research/companies',
    'POST /company-research/companies',
    'GET /company-research/companies/{identifier}',
    'PATCH /company-research/companies/{identifier}',
    'GET /company-research/companies/{identifier}/history',
    'POST /company-research/companies/{identifier}/refresh',

    "GET /jo/check-links/for-trade/{trade_id}",
    "GET /jo/check-links/{check_id}/activity",
    "POST /jo/check-links/{check_id}/link",
    "POST /jo/check-links/{check_id}/links/{link_id}/unlink",
    "GET /jo/morning",
    "GET /jo/conditional-plans",
    "GET /jo/market-reads",
    "POST /jo/briefings/{briefing_id}/feedback",
    "GET /jo/memories",
    "GET /jo/theses",
    "GET /jo/memories/{memory_id}",
    "POST /jo/memories",
    "POST /jo/memories/{memory_id}/redact",
    "POST /jo/packets",
    "GET /jo/packets/{packet_id}",
    "POST /jo/packets/{packet_id}/redact",
    "POST /jo/briefings",
    "GET /jo/briefings",
    "GET /jo/briefings/{briefing_id}",
    "POST /jo/briefings/{briefing_id}/redact",
    "GET /research-studio/config",
    "POST /research-studio/command",
    'GET /advisor-shadow/runs/{run_id}',
    'POST /advisor-shadow/runs/{run_id}/advisor-packet',
    'POST /advisor-shadow/runs/{run_id}/advisor-output',
    'POST /advisor-shadow/runs/{run_id}/advisor-handoff',
    'POST /advisor-shadow/runs/{run_id}/advisor-import',
    'GET /cloud-mcp/practice/runs',
    'GET /cloud-mcp/practice/runs/{run_id}',
    'GET /cloud-mcp/practice/opportunities/{opportunity_id}/choice',
    'POST /cloud-mcp/practice/opportunities/{opportunity_id}/choice',
    'POST /practice/opportunities/{opp_id}/sample-replay',
    'POST /practice/opportunities/{opp_id}/historical-replay',
    'DELETE /charts/alerts/{alert_id}',
    'DELETE /charts/captures/templates/{template_id}',
    'GET /accounts',
    'GET /auth/gmail/callback',
    'GET /auth/gmail/start',
    'GET /auth/gmail/start/browser',
    'GET /charts/alerts',
    'GET /charts/captures',
    'GET /charts/captures/for-trade/{trade_id}',
    'GET /charts/captures/review',
    'GET /charts/captures/setup',
    'GET /charts/captures/streak',
    'GET /charts/captures/{capture_id}/audio',
    'GET /charts/captures/{capture_id}/image',
    'GET /charts/history',
    'GET /charts/journal/fills/{fill_id}',
    'GET /charts/journal/trades/{trade_id}',
    'GET /charts/journal/trades/{trade_id}/mark',
    'GET /charts/journal/positions/{symbol}/context',  # owner-only: not a JOURNAL_PATHS grant (carries the owner's theses)
    'GET /charts/options/{symbol:path}/ladder',
    'GET /charts/settings',
    'GET /charts/stream',
    'GET /charts/symbol/{symbol:path}/analysts',
    'GET /charts/symbol/{symbol:path}/events',
    'GET /charts/symbol/{symbol:path}/financials',
    'GET /charts/symbol/{symbol:path}/forecast',
    'GET /charts/symbol/{symbol:path}/insiders',
    'GET /charts/symbol/{symbol:path}/news',
    'GET /charts/symbol/{symbol:path}/overview',
    'GET /charts/symbol/{symbol:path}/peers',
    'GET /charts/symbol/{symbol:path}/reactions',
    'GET /charts/symbol/{symbol:path}/short',
    'GET /charts/symbol/{symbol:path}/you',
    'GET /charts/workspace',
    'GET /daily-review',
    'GET /day-journal/{day}',
    'GET /copilot/status',
    'GET /copilot/provider',
    'PUT /copilot/provider',  # owner only, stores one provider id and never a credential
    'GET /copilot/quote',
    'GET /copilot/threads',
    'GET /copilot/plans',
    'GET /copilot/plans/positions',
    'GET /copilot/plans/{investigation_id}/red-team',
    'POST /copilot/plans/{investigation_id}/red-team',
    'PUT /copilot/plans/{investigation_id}/target',  # move a confirmed plan's target: its plan capture's target price only; no alert, no quote, nothing sent
    'GET /copilot/symbol/{symbol}',
    'GET /copilot/desk/threads',
    'GET /copilot/desk/session',
    'GET /copilot/desk/sparks',
    'GET /copilot/desk/pnl',
    'GET /copilot/desk/tax',
    'PUT /copilot/desk/tax',  # owner-only: saves one number, his set-aside rate
    'GET /copilot/desk/moving',  # day changes from Radar's file and one batched quote read; no Robinhood, no write
    'GET /copilot/desk/events',  # earnings tags from the 12-hour earnings cache (one batched background read); no Robinhood, no write
    'GET /copilot/desk/grid',  # the centre's Grid: up to nine names' cached minutes, one batched Alpaca read, budgeted chart-feed reads; no Robinhood, no write
    'GET /copilot/desk/ticks',  # live prices: one batched quote read kept a few seconds; regular session only
    'GET /copilot/desk/contract',  # a held option's own minute trades (one cached chart-feed read), its recorded marks and journal fills; no Robinhood, no write
    'GET /copilot/desk/walls',  # the Charts ladder's walls, flip, max pain and expected move from the shared options-feed chain cache; no Robinhood, no write
    'POST /copilot/desk/robinhood/refresh',  # parameterless: nothing from the request reaches Robinhood
    'GET /copilot/desk/watching',  # the app's own watchlist (the Charts one), levels and setups: database reads only
    'POST /copilot/desk/watching',  # add one checked ticker to the app's own watchlist; never written to Robinhood
    'DELETE /copilot/desk/watching/{symbol}',  # stop watching: the app's own watchlist only
    'GET /copilot/desk/watching/robinhood',  # his own lists' names and sizes: get_watchlists only, on his tap
    'POST /copilot/desk/watching/robinhood',  # list ids checked against a fresh read of his own lists; two watchlist reads only
    'GET /copilot/desk/minute',  # the desk's minute re-reads in one request, each dispatched as its own route with the same headers; no read of its own
    'GET /copilot/desk/timings',  # section names and milliseconds only, and today's desk-read count and cost
    'POST /copilot/desk/read',  # one ticker's few-line read: a model turn on the daily budget, kept per ticker; Robinhood only as the owner context pack already reads it
    'POST /copilot/desk/day-read',  # the read of his day after the close: one model turn a day on the daily budget, from the day report's facts; no tool, no Robinhood call
    'GET /copilot/checks',
    'POST /copilot/checks',
    'POST /copilot/checks/{check_id}/pass',
    'GET /copilot/desk/scorecard',
    'GET /copilot/desk/ping-week',  # the weekly ping scorecard: position alerts and fills, database reads only
    'GET /copilot/desk/day-plan',  # today's pre-market plan: database reads only
    'GET /copilot/desk/day-call',  # today's day call, its paper score and record: day files only, never a model call
    'POST /copilot/desk/day-plan',  # saves today's plan as a day-journal entry; never an order, never Robinhood
    'GET /copilot/desk/ping-card',  # the ping card: one alert or interrupt and its habit line; database reads only
    'GET /copilot/desk/pings',
    'GET /copilot/desk/notifications',  # the bell: the phone pings sent in the last week; database reads only
    'GET /copilot/desk/day-report',
    'GET /copilot/desk/notes',  # his notes on the book's trades: database reads only; no Robinhood
    'POST /copilot/desk/notes',  # one note saved with a trade (never a plan); no Robinhood, never changes fills or P&L
    'GET /copilot/desk/feed',
    'GET /copilot/desk/momentum',  # the QQQ intraday momentum paper book: its own SQLite file only; no provider or Robinhood call, never an order
    'GET /copilot/desk/overnight',  # the QQQ overnight paper book: its own SQLite file only; no provider or Robinhood call, never an order
    'GET /copilot/desk/proving-ground',  # the paper proving ground: its own SQLite file only; no provider or Robinhood call, never an order
    'GET /copilot/desk/health',  # is each source behind the desk live: in-memory states, saved files and database reads; no provider or Robinhood call
    'GET /copilot/paper',  # his own paper book and scorecard, and his weekly goals' progress: database reads, the desk's kept prices, the fill feed's local state; settles an expired paper option at its close; no Robinhood
    'GET /copilot/paper/equity',  # his paper account's value over time for the Paper home's graph: paper_equity rows only; no quote, no Robinhood
    'POST /copilot/paper/runs',  # start or reset his paper account: paper tables only
    'POST /copilot/paper/orders',  # a paper fill at one live quote read through the chart feed: paper tables only; never an order, never Robinhood
    'POST /copilot/paper/orders/cancel',  # cancel a working paper limit order: paper tables only
    'POST /copilot/paper/auto',  # a paper position's close-automatically switch: paper tables only
    'PATCH /copilot/paper/positions/{position_id}',  # a paper position's stop, target or note after entry: paper tables and the desk's kept prices only; never a fill
    'POST /copilot/desk/use',  # the desk's quiet use counts (piece ids, opens, taps, seconds on screen): the desk-use table only; no text, no tickers
    'GET /copilot/desk/use',  # how he uses the desk: the desk-use table and his folds, read only
    'GET /copilot/desk/whats-working',  # his closed real and paper trades in buckets: journal trades and paper events, read only; no quote, no Robinhood
    'GET /copilot/desk/whats-working/record',  # the paper record for the ticket's option type at this time: paper events, read only
    'PUT /copilot/desk/folds',  # which desk pieces he folded away, per device size: the desk-folds settings row only
    'GET /copilot/rules',  # his own trading rules: the rules table only
    'PUT /copilot/rules',  # save his own trading rules: the rules table only
    'POST /copilot/rules/check',  # an entry's checklist: his rules, the paper book, the journal's open trades, the desk's account line and the market calendar, read only; no quote, no Robinhood
    'POST /copilot/rules/ticket',  # keep a copied real order's checklist: the rules table only; never an order, never Robinhood
    'PUT /copilot/goals',  # save his weekly goals: the rules table only; never an order, never Robinhood, no ping
    'GET /copilot/paper/replay',  # replay days and the replay scorecard: replay runs' paper rows; the market calendar
    'GET /copilot/paper/replay/day',  # tickers to suggest for a past day: his fills, watchlist and follow settings, read only
    'GET /copilot/paper/replay/bars',  # a past day's minute bars from the Charts history store (Alpaca SIP); never Tradier or Robinhood
    'POST /copilot/paper/replay/runs',  # start a practice run on a past day: replay paper rows only
    'POST /copilot/paper/replay/step',  # bring a replay run to its clock (limits, stop and target on past bars): replay paper rows only
    'GET /copilot/paper/replay/options',  # the replay option picker: each candidate contract's past-day trades read once through the chart feed (Tradier); nothing written, never Robinhood
    'POST /copilot/paper/replay/orders',  # a share or option paper fill priced from a past bar plus an assumed spread: replay paper rows only; never an order, never Robinhood
    'POST /copilot/paper/replay/orders/cancel',  # cancel a working replay limit: replay paper rows only
    'POST /copilot/paper/replay/auto',  # a replay position's close-automatically switch: replay paper rows only
    'GET /copilot/paper/replay/redo',  # redo a real trade: its day, ticker and contract from the journal's trade row, read only; nothing about how it went
    'POST /copilot/paper/replay/redo',  # start a redo: a replay run plus its link to the real trade; replay paper rows only, never the trade
    'GET /copilot/paper/replay/redo/compare',  # the real trade beside its redo: trade row and replay paper rows, read only
    'GET /copilot/tickets',
    'GET /copilot/tickets/{investigation_id}',
    'GET /copilot/roll',  # the desk's roll ticket: the held contract's terms from the book row in, two contracts' quotes (one paced options-feed pass) and arithmetic out; never Robinhood, never an order
    'GET /copilot/chain',  # the desk's Chain tab: one expiry's option chain (Tradier via the options feed) and journal marks
    'GET /copilot/stock-choices',  # owner only, separate from First Pick
    'POST /copilot/stock-choices',
    'POST /copilot/stock-choices/{operation}/review',
    'GET /copilot/contract-decisions',  # owner's saved comparisons and observed quotes
    'POST /copilot/contract-decisions',  # save a comparison and request bounded quote checks, never an order
    'GET /copilot/scanner',  # today's setup-scanner candidates and the scanner's freshness: database reads only; no Robinhood, no write
    'GET /copilot/unusual',  # unusual options on his held and watched names: the same option chain reads, paced and cached; no Robinhood
    'GET /copilot/desk/to-rate',
    'GET /copilot/desk/radar-setup',
    'POST /copilot/desk/radar-setup/{setup_id}/plan',
    'GET /copilot/answer-scorecard',
    'GET /copilot/brief-scorecard',
    'GET /copilot/desk/{investigation_id}/picture',
    'GET /copilot/desk/{investigation_id}/chart',
    'GET /copilot/desk/{investigation_id}/news',  # the Feed's headline source (one cached read per symbol), placed on the chart's cached candles; no Robinhood, no bar request
    'GET /copilot/desk/{investigation_id}/timeline',
    'GET /copilot/desk/{investigation_id}/history',
    'GET /copilot/practice',
    'POST /copilot/practice',
    'GET /copilot/exposure',
    'GET /today',
    'GET /replay',
    'GET /replay/{day}',
    'GET /replay/{day}/{symbol}',
    'POST /copilot/chat',
    'POST /copilot/transcribe',
    'POST /copilot/images',
    'GET /copilot/images/{image_id}',
    'POST /copilot/main-chat',
    'POST /copilot/main-chat/{investigation_id}/exchange',
    'POST /copilot/main-chat/{investigation_id}/plans/{proposal_id}',
    'GET /copilot/main-chat/history',
    'GET /copilot/investigations',
    'POST /copilot/investigations',
    'GET /copilot/investigations/{investigation_id}',
    'PUT /copilot/investigations/{investigation_id}',
    'PUT /copilot/investigations/{investigation_id}/proposals/{proposal_id}/outcome',
    'PUT /copilot/investigations/{investigation_id}/messages/{index}/rating',
    'GET /copilot/time-stops/preview',
    'POST /copilot/time-stops',
    'GET /copilot/time-stops',
    'GET /copilot/research-jobs',
    'POST /copilot/research-jobs',
    'POST /copilot/research-jobs/reassess',
    'POST /copilot/research-jobs/{job_id}/cancel',
    'GET /deploys',
    'GET /radar/feed',
    'GET /radar/groups/compare',
    'GET /radar/movers',
    'GET /radar/proof',
    'GET /radar/shadow-book',
    'GET /radar/events/{event_id}',
    'POST /radar/visits',
    'POST /radar/events/{event_id}/feedback',
    'GET /radar/setups',
    'POST /radar/setups/{setup_id}/plan',
    'GET /scanner/day',
    'GET /scanner/settings',
    'PUT /scanner/settings',
    'GET /daily-review/runner',
    'GET /monthly-review',
    'GET /monthly-review/{month}',
    'GET /weekly-review/{week_start}',
    'PUT /weekly-review/{week_start}',
    'PUT /weekly-review/{week_start}/result',
    'GET /daily-review/{review_day}',
    'GET /decisions',
    'GET /decisions/{record_id}',
    'GET /decisions/{record_id}/paper',
    'GET /fills',
    'GET /fills/enrich/status',
    'GET /fills/{fill_id}',
    'GET /fills/robinhood/reconciliation',  # owner only: order-history pairing outcomes, accounts masked
    'GET /gmail/health',
    'GET /gmail/watch/status',
    'GET /health',
    'GET /market-context/audit/{trade_id}',
    'GET /market-context/coverage',
    'GET /market-context/enrich/status',
    'GET /market-context/lens',
    'GET /market-context/fill/{fill_id}',
    'GET /market-context/fills/bulk',
    'GET /market-context/trade-path/bulk',
    'GET /market-context/trade-path/status',
    'GET /market-context/trade/{trade_id}',
    'GET /packets/analyze',
    'GET /packets/news',
    'GET /packets/report',
    'GET /packets/scalp',
    'GET /practice/runs',
    'GET /practice/runs/{run_id}',
    'GET /practice/replay/scenarios',
    'GET /practice/replay/attempts/{attempt_id}',
    'GET /quotes',
    'GET /research/workspaces/{slug}',
    'GET /stats',
    'GET /stats/analytics',
    'GET /analytics/exit-habits',
    'GET /analytics/leak-bill',
    'GET /analytics/plan-proof',
    'GET /analytics/outcomes',
    'GET /analytics/expressions',
    'GET /analytics/paper-ticket',
    'GET /strategy-lab/runs',
    'GET /strategy-lab/runs/{run_id}',
    'GET /strategy-lab/runs/{run_id}/metrics',
    'GET /strategy-lab/runs/{run_id}/trades',
    'GET /strategy-lab/strategies',
    'GET /strategy-lab/strategies/{strategy_id}',
    'GET /strategy-lab/versions/{version_id}',
    'GET /sync/jobs',
    'GET /sync/runs',
    'GET /sync/summary',
    'GET /trades',
    'GET /trades/fills/bulk',
    'GET /trades/{trade_id}',
    'GET /trades/{trade_id}/fills',
    'GET /trades/{trade_id}/replay',
    'GET /trades/{trade_id}/phone-alerts',
    'PUT /trades/{trade_id}/phone-alerts/{alert_id}/feedback',
    'GET /copilot/web-push',  # the app's own notifications: VAPID public key and saved devices (engine/web_push.py)
    'POST /copilot/web-push/devices',
    'POST /copilot/web-push/devices/categories',
    'POST /copilot/web-push/devices/remove',
    'POST /copilot/web-push/test',
    'GET /trades/{trade_id}/plan-link',
    'GET /trades/{trade_id}/fill-interrupts',
    'POST /trades/{trade_id}/fill-interrupts/{interrupt_id}/noted',
    'GET /tradingview/alerts',
    'GET /tradingview/alerts/{alert_id}',
    'GET /webull/accounts',
    'GET /webull/events/status',
    'GET /webull/health',
    'GET /webull/orders/recent',
    'GET /webull/orders/{order_id}',
    'PATCH /strategy-lab/strategies/{strategy_id}',
    'PATCH /strategy-lab/versions/{version_id}',
    'POST /charts/alerts',
    'POST /charts/alerts/{alert_id}/rearm',
    'POST /charts/captures',
    'POST /charts/captures/templates',
    'POST /charts/captures/voice',
    'POST /charts/captures/{capture_id}/image',
    'POST /charts/captures/{capture_id}/link',
    'POST /charts/captures/{capture_id}/not-taken',
    'POST /charts/captures/{capture_id}/notes',
    'POST /charts/captures/{capture_id}/transcribe',
    'POST /charts/captures/{capture_id}/unlink',
    'POST /daily-review',
    'POST /day-journal/{day}/entries',
    'POST /monthly-review',
    'POST /decisions',
    'POST /decisions/context/{symbol}',
    'POST /decisions/{record_id}/arm',
    'POST /fills',
    'POST /fills/enrich',
    'POST /fills/import',
    'POST /fills/resync-all',
    'POST /gmail/push',
    'POST /gmail/watch',
    'POST /market-context/enrich',
    'POST /market-context/trade-path/compute',
    'POST /practice/opportunities/{opp_id}/choice',
    'POST /practice/opportunities/{opp_id}/agent-choice',
    'POST /practice/opportunities/{opp_id}/feedback',
    'POST /practice/opportunities/{opp_id}/reveal',
    'POST /practice/prepare',
    'POST /practice/replay/attempts',
    'POST /practice/replay/attempts/{attempt_id}/choice',
    'POST /practice/replay/attempts/{attempt_id}/reveal',
    'POST /practice/runs/{run_id}/benchmark',
    'POST /practice/runs/{run_id}/timing',
    'POST /quotes/positions',
    'POST /rebuild',
    'POST /strategy-lab/imports/preview',
    'POST /strategy-lab/runs/import',
    'POST /strategy-lab/runs/{run_id}/metrics/recalculate',
    'POST /strategy-lab/strategies',
    'POST /strategy-lab/strategies/{strategy_id}/versions',
    'POST /strategy-lab/versions/{version_id}/fork',
    'POST /sync/advanced/rebuild-all',
    'POST /sync/advanced/resync-all',
    'POST /sync/jobs/{job_type}/run',
    'POST /sync/pipeline/run',
    'POST /trades/{trade_id}/review',
    'POST /trades/{trade_id}/tags',
    'POST /webull/events/start',
    'POST /webull/events/stop',
    'POST /webull/events/test-ingest',
    'PUT /charts/captures/setup',
    'PUT /charts/captures/templates/{template_id}',
    'PUT /charts/captures/tracking',
    'PUT /charts/settings',
    'PUT /fills/{fill_id}',
    'PUT /research/workspaces/{slug}',
})
