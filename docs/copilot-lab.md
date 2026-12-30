# Copilot Lab

An owner-only experiment: does an AI conversation embedded in TradeJournal
help the owner's research workflow more than hosted Trader Jo? It is a
read-only sparring partner. It never trades, and it saves a plan, alert,
revisit or memory only when the owner confirms a proposal card (below). Its
background research queue and its phone pings are off by default.
Trader Jo, follow-ups, price watches, Shadow and MCP work are separate and
untouched, except that a confirmed memory is saved as one of Jo's memories
(`POST /jo/memories`).

## Choosing the AI provider

Open **More pages → AI provider** or **Model → All AI** in the Desk. The owner can switch between Codex
(OpenAI Responses API, GPT-6.2 Sol and GPT-6 Luna) and Claude (Anthropic Messages API). The setting applies to all
clients and workers sharing the installation’s persistent `backend/data` directory. The settings page also works when
Copilot Lab is off. It does not enable any jobs, change the evidence mode or turn simulated chat into paid chat.

Set `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` or both on the private server and each worker. Restart those processes
after changing the environment. A key indicator checks presence only. Both APIs use API credits. No CLI login,
subscription token or browser key is used. Before the first selection, OpenAI is primary and a Claude-only installation
keeps working. Setting `COPILOT_BACKEND=openai` explicitly requires the OpenAI key until a choice is saved.
The owner-only `GET /copilot/provider` returns the provider and key-presence flags. `PUT /copilot/provider` saves
only the provider id in `backend/data/ai-provider` by atomic replacement. A missing key cannot be selected.
Once saved, a lost key or a failed request never switches providers. In-flight jobs keep their original choice.

This covers questions and images, Telegram, automated reads and prep, companion, paper and shadow turns, practice,
research, day calls, trade and journal reviews, voice-note tags and news digests. OpenAI uses Luna for small jobs
and Sol for larger ones. A chat model choice applies only to that provider’s chat. Claude-specific model overrides
and fallbacks stay on Claude. New leak replay batches follow the selection and existing batches keep their provider.
Offline evals and the opening lab accept `--model selected` for API runs or a pinned model for reproducibility.
An independent checkout (such as the scheduled strategy factory on another machine) has its own keys and preference.
Local transcription, external Jo sessions, Claude Code and repository automation remain independent.

## What runs

- `GET /copilot/status`, `POST /copilot/chat` (Server-Sent Events) and `POST /copilot/transcribe` in
  `backend/app/routers/copilot.py`. The frontend page is `/copilot-lab`
  (`frontend/components/copilot/CopilotLab.tsx`), laid out as the desk (below). It is in the nav ("Copilot") only for the owner while the lab is on.
- One conversation component, `frontend/components/copilot/CopilotPanel.tsx`.
  It is the full page (`variant="page"`, `CopilotLab.tsx`: the desk's
  conversation, history, deep links) and the panel beside other pages (`variant="panel"`).
  Both share investigations, proposals, Research deeper, What changed? and
  linked activity. A panel renders nothing for the assistant profile or while
  the lab is off.
  - The nav, every panel and every Ask copilot button share one
    `/copilot/status` read per page load (`lib/copilot.ts` `copilotStatus`,
    `useCopilotOn`). The panel refreshes it on focus and provider changes. The root layout reads it once on the server too
    (`CopilotOnProvider`), so the nav and the desk paint on or off from the start
    instead of off first; the page's own read still settles it. The message box
    says "Copilot Lab is off" only once the status has been read.
- **Hold to talk** (`frontend/components/copilot/VoiceInput.tsx`, every
  variant): a 44 px mic beside Send, shown only while the lab is on and
  something can listen.
  - Press and hold to talk, release to transcribe. A short tap switches to
    tap-to-stop. Sliding off the button, Cancel, a hidden page or closing the
    panel drops the clip unsent. A clip stops at 30 seconds and is
    transcribed. A live timer shows while it listens. A refused microphone
    says how to allow it.
  - "Auto-send what I say" (default on, remembered in this
    browser) sends the words as soon as they are transcribed, after anything
    already in the box. Off, or while a turn is running, the words wait in
    the box with "Review the message, then Send."
  - `POST /copilot/transcribe` (owner-only like every `/copilot` route)
    takes either `audio` (with `audio_ms`), capped like voice plans at
    3 MB and 30 seconds, or `text`. Audio goes to the voice-plan Whisper
    transcriber (`app/engine/transcribe.py` `transcribe_bytes`). Whisper is
    primed with the owner's most-traded tickers, then Radar's. The clip
    sits in a temporary file only while it is read. Neither audio nor words
    are logged or stored. `text` is what the browser's own recognition
    heard: when `GET /copilot/status`
    `capabilities.transcriber.configured` is false the page uses
    `webkitSpeechRecognition`/`SpeechRecognition` instead (iOS Safari has
    it). With neither, there is no mic. An unconfigured server answers 503
    with the reason.
  - Spoken tickers (`app/engine/spoken_tickers.py`): "N-B-I-S", "en bee eye
    ess", "en bis", "N-BIS" and company names ("Nebius", "applied digital")
    become the symbol when it is in Radar's universe or the owner's traded
    tickers. Names come from the AI buildout seed. A phrase changes only
    when exactly one known symbol fits, so "I see you are why" and
    "coherent" stay as heard.
- **Read it back** (`frontend/components/copilot/SpeakAnswer.tsx`, every
  variant): a 44 px speaker beside the mic reads each finished answer aloud
  with the browser's own `speechSynthesis`. No server call is made. It is
  off by default and remembered in this browser (`copilot.speak`), with a
  Voice speed of 0.9×, 1.0× or 1.2× (`copilot.speak-rate`) beside the
  auto-send setting. The device's default English voice reads.
  - Speech starts when the turn's `done` event arrives, never on partial
    text. `lib/copilot.ts` `speechText` prepares it: markdown and the
    simulated-model head are dropped, and list items become sentences.
    Tickers are spelled ("N B I S"), prices become dollars and `95C` becomes
    "95 call". Tool rows and the metrics line are not part of the answer's
    text. A card adds one closing sentence ("There is a plan card to
    confirm."). Nothing is ever confirmed by voice.
  - A new turn, pressing the mic (before it listens), a hidden page or
    closing the panel stops speech at once. A tap on the speaker while it
    reads stops that answer and leaves it on. With auto-send and the
    speaker both on, the loop is hold to talk, hear the answer, hold again.
    A browser without speech synthesis shows no speaker.
- Entry points (nothing is ever sent until the owner presses Send):
  - **Plan a trade** (`frontend/components/copilot/PlanATrade.tsx`): the
    primary-styled way in, so an impulse gets pressure-tested before the
    entry. It deep-links (below) with `Plan a trade: <what the page knows>`
    as the context, owner-only and only while the lab is on:
    - Charts: in the toolbar beside the symbol and price, desktop and phone,
      with `<symbol> from the <interval> chart at <price>`.
    - Radar: first in an event's detail, ahead of "Ask copilot", with the
      event's time and summary.
    - Dashboard: at the top, beside Sync. Phone: a lit "Plan" tab beside
      Charts in the bottom tab bar. With no symbol, the context is just
      `Plan a trade:` and the owner names the ticker.
    - Charts' Plan trade sheet: "Pressure-test with copilot" beside Save
      plan carries what is chosen and typed so far (side, contract, note,
      template wording), cut to 300 characters. It leaves the sheet unsaved.
  - **Nav:** "Copilot" opens `/copilot-lab`. It is owner-only, shown only
    while the lab is on.
  - **Charts:** **Ask Copilot** beside the chart symbol opens the existing side dock, or its bottom sheet on a phone.
    - It opens on the chart's symbol, resuming that symbol's latest open
      investigation, or starting one with `Context: Charts · <symbol>
      <interval> chart` in the message box.
    - When the chart's symbol changes, an empty panel follows. A
      conversation is never retargeted: the panel offers "Switch to <symbol>"
      or "Keep <symbol>" (Switch waits for a turn in progress).
    - An unsent question stays with its investigation, or its ticker until the first answer is saved. The browser tab keeps it when switching threads or dock panels. If the chart changes symbols while a draft is open, **Switch** and **Keep** choose which conversation to show.
    - **Continue in Desk** opens the same saved conversation or the fresh symbol with its unsent text and attached screenshot IDs. A ticker heading on the Desk links back to that symbol in Charts. Navigation sends no turn.
    - Closing a panel mid-turn (the dock tab, the sheet, Radar's drawer, or
      leaving the page) stops the turn and saves what had arrived.
    - Above the conversation, for the chart's symbol only
      (`frontend/components/charts/CopilotLoop.tsx`, owner-only
      `GET /copilot/symbol/{symbol}`): its open position with the plan it was
      entered under (contract, P&L now, invalidation distance, time stop,
      give-back state), its armed plans not yet in a position (distance to
      entry and invalidation), and one line of what is new on it (a Radar
      event since the last Radar visit, or a thesis trigger fired today). The
      same read's `last_exit` (the symbol's newest answered exit review) feeds
      the plan card's lesson line, and its `setup` the plan card's setup
      record; the dock shows neither. Each
      is a dock section with its count, folded per device; an empty one is
      left out. A position opens its review (`Review this position: <trade
      id>`), a plan its investigation, and the new line a conversation about
      it with its origin, all in the panel and unsent. The route composes the
      Plans board, the Plans card and the Today screen's readers in-process,
      each section on its own (`unavailable` when its source fails), with one
      quote read for that symbol; the tab reads it on opening and every
      minute while open and visible.
    - **Plan a trade** there starts a new conversation with `Context: Plan a
      trade: <symbol> from the <interval> chart at <last price> · nearest
      automatic levels: above …, below …` (the chart's own automatic zones, so
      the copilot drafts levels without a chart read) and origin `chart`. The
      toolbar's Plan a trade still opens the lab.
    - **Plan this** (draw the plan; `frontend/components/charts/PlanFromDrawing.tsx`,
      pairing in `frontend/lib/drawPlan.ts`): two price levels drawn or
      selected on the main chart open this tab in place with `Context: Plan a
      trade: <symbol> from the <interval> chart, last <price>. Entry trigger
      <price> (my drawn level "<name>"). Invalidation <price> (my drawn
      level). Draft the plan around these levels; argue if they are wrong.`
      (one level: the invalidation, and the copilot drafts the trigger), with
      origin `chart`. The drawn prices also ride along structurally, so the
      plan card marks each price "From your drawing", or "Changed from your
      drawing: <price>" when the draft differs, and says so when the draft's
      side is not the one drawn. On Confirm the card tells Charts
      (`tradejournal:plan-confirmed`), which labels the drawn levels "Entry
      trigger" and "Invalidation" and draws the plan's alert bells; see
      [the Charts doc](charts-workspace.md#implemented-behavior).
    - **Explain this candle** (the chart menu on the main chart: right-click,
      or a long press on a phone) opens this tab in place with `Context:
      Explain this candle: NBIS 5m at 10:41 ET (O 94.10 H 94.60 L 93.95 C
      94.35, vol 41k, RVol 1.3). What moved it, and what did I do here?`
      (`on <date>` after the time for an earlier session's candle) and
      nothing sent; that conversation's first Send also attaches the chart
      as Look at my chart does (Explain this candle, below).
    - Charts' Symbol info Overview tab also keeps its "Ask copilot" link into
      the lab.
  - **Radar:** "Ask copilot" in an event's detail opens the same panel in
    place, as a right-hand drawer (full screen on a phone), on the event
    symbol, with its one-line summary as the context. Escape or the backdrop
    closes it, and focus returns to the button.
  - **Deep link:** `/copilot-lab?symbol=X&context=<short text>` opens a new
    investigation with the symbol set and `Context: <text>` (at most 300
    characters) in the message box. `&plan=trigger:95.90,invalidation:92.30,side:long`
    (no `trigger` part for an invalidation alone) carries drawn levels to the
    plan card as Plan this does; a malformed one, or a long whose trigger is
    not above its invalidation, is dropped.
  - **Trade page:** a closed trade offers "Review with copilot" next to
    "Open on chart", which deep-links with `Review this trade: <trade id>` as
    the context; an open one offers "Ask copilot about this position" with
    `Review this position: <trade id>` (Review a trade or position, below).
  - **Position alerts:** a position alert push's answer actions (Prompted
    review, Already aware) open the trade page, whose primary action is "Ask
    copilot about this position", prefilled with the alert's numbers (Review a
    trade or position, below).
  - **Phone:** the unplanned-entry nudge (`PLAN_NUDGE_ENABLED`) deep-links here with
    `Plan this position: …` when a new position has no plan. When a saved plan
    is suggested for the fill it sends a link ping instead, whose confirm page
    (`/plans/link`) offers the same **Plan it now** link after "Not this plan"
    (see the [feature map](agent/feature-map.md), "Plan pings for new positions").
  - Browser proof: `frontend/e2e/copilot-entry.spec.ts` (including a 375 px
    phone check), `frontend/e2e/copilot-panel.spec.ts` and
    `frontend/e2e/copilot-review.spec.ts`.
- **Thread list**, the desk's left pane (page only, lab on;
  `components/copilot/ThreadRail.tsx`). **Now** (filled in while open), pinned
  while the list scrolls on a wide screen, then one row per ticker, with one line for the day above it: how many
  rows need a decision, and the plan streak while one is running. The server still sends its rows
  in `DESK_GROUPS` order (Act now, Near a trigger, Waiting for you, New since
  you looked, Watching); the list regroups them by symbol in the browser.
  - **Now**: today's Main chat (below, § The desk). Pressing it opens it and sends nothing; the
    open conversation stays saved. Radar hits are in the desk's Feed and Review my
    week in ⌘K, not rows in the list. The row shows the Radar count ("18 Radar", an amber dot while one
    is unseen in this browser); alert and Radar ratings are optional and never counted here. Open conversations about no ticker (an older
    turn, a week review) are listed under it, title and date: today's, the open one and the latest automatic week
    review, the rest under **Earlier · N**. **What matters right now?** (one turn, the fixed `lib/copilot.ts`
    `WHAT_MATTERS_PROMPT`) and Review my week are ⌘K commands (Jump to or ask… on a phone).
  - **Tickers**: one row per symbol the owner has something on: an open
    position, a plan (armed, near a trigger, or exited with its exit review
    waiting), a plan or alert card waiting on Confirm, a thesis-watch trigger
    today, an open conversation, or a conversation closed since Monday (New
    York). A row shows the symbol, the position's unrealized P&L
    (an option's from its own mark; two or more open positions on one ticker show their sum) or the exit day, and the status line of
    its most urgent row (Act now's reasons, a plan's nearest level, "N to
    confirm", the close question) on one line, cut with the full text on hover; "Want a plan for this?" is muted, not amber.
    Its state (Held, Planned, Exited, Watching or Closed) is named to a screen reader, not drawn as a chip: the status
    line says it, and the plan's meter is the plan ladder in its thread. An amber dot means it needs the owner: an
    Act now position, a card waiting on Confirm, a fill to link, or a close
    or exit question not yet answered or skipped today; something new since the last look is a grey dot. The order is
    **Needs you** (the only heading), then held and planned, then the others (exited,
    watching, closed), the biggest loss first within each state, then the newest; six of the others show and
    the rest wait behind "+N more".
  - **Subthreads**: pressing a ticker opens its newest saved conversation in
    place (from the latest 50 in `GET /copilot/investigations`, open and
    closed) or, with none, follows its row's link (a position with a fill to
    link, an unplanned position, a trade) and shows its subthreads. A ticker
    with more than one conversation carries a count and arrow at the row's
    end, which show or hide them without changing the open conversation; any
    number of tickers can stay open. Beneath it, indented, title and date, its
    three newest open conversations and the open one, the plan's tagged
    **Plan** and the exit review's **Exit review** (a thread planned from a
    Radar hit or setup card is tagged **From Radar** instead of Plan: the list's
    `origin: "radar"` from `GET /copilot/investigations`, read from the plan
    capture's `radar_event` origin or the setup's own thread, else a title
    starting "Radar setup:"), then the other open ones
    under **Earlier · N** and the closed ones under **Closed · N**. A ticker
    with one conversation shows no children. Thesis news is remembered as seen in
    this browser (`localStorage`) once its ticker is opened.

  A **breadcrumb** tops any conversation but Main chat: "Now › <conversation>" for one about no ticker (Now goes
  back to the front door), or "NBIS › Neocloud group bounce · Oct 29" (the date the conversation was last saved).
  On a phone the tabs are **Now**, **Threads**, the open thread's (its ticker, or Main chat for an earlier day;
  shown only while it is not Now) and **Context**.

  **All | Plans** under the day line switches the list to the **Plans**
  view and back; the choice is remembered in this browser (`localStorage`),
  and on a phone it sits inside the Threads tab. The Plans view lists every plan
  from the same read (`plans` in `GET /copilot/desk/threads`), grouped
  **Planned**, **In position** (a fill waiting to be linked counts), **Exited
  this week** (its exit review waiting) and **Done this week** (the
  `plan_done` text: Exit reviewed, Exit review skipped or Marked done), the
  last two over the last seven days. One row each: symbol, instrument
  (contract, direction or stock), horizon, and on the right the distance to
  the entry (armed) or where the underlying sits in units of the plan's risk,
  `R`, 0 at the entry and −1 at the invalidation (in position); under it
  the entry, invalidation and time stop, or the distance to the invalidation.
  The tab counts planned and in-position rows. Planned can include a pending time stop alone. A row opens its thread
  in place; a done plan whose alerts and time stop were all deleted has no
  saved thread to find and opens by its symbol.

  **Plan a
  trade** sits under the tickers, then the key hint. It refreshes every minute while visible and
  reads one owner-only `GET /copilot/desk/threads`
  (`app/routers/copilot_desk.py`), composed in-process from the Plans board
  (`copilot_plans.board`), `plan_positions.positions` with the Today
  screen's Act now rule (`today._act_now`), the open investigations, today's
  day journal, the Today screen's Radar, thesis-watch, prep and week readers,
  and the market calendar for the phase, sharing one batched quote read.
  Each source stands alone: one that fails reads `unavailable` and the list
  names it. Read-only: no Radar visit, no pings. The only ids out are the
  investigation, trade and Radar event ids its rows link to. Browser proof:
  `frontend/e2e/copilot-thread-list.spec.ts` (with a 375 px phone check) and
  `frontend/e2e/copilot-home.spec.ts`; route tests:
  `tests/test_copilot_desk.py`.
- **Plans board read** (`GET /copilot/plans`, `app/engine/copilot_plans.py`):
  one row per confirmed copilot plan that is still armed: its entry or
  invalidation alert is armed, its time stop is pending, or the fill linked
  to its pre-trade plan is an open position. Each row has the symbol and
  direction, the thesis, the last price, the distance to the entry and to the
  invalidation in % and $ (or when it was hit), the time stop, and the fill:
  in position, fill to link (a matching open trade not yet linked to the
  plan), or waiting, and `confirmed_at` (epoch seconds of its newest part,
  which the desk compares with a `plan_done` entry). Rows sort nearest to an
  armed trigger first. It reads
  the `plan_role` alerts and time stops by investigation, the plan capture
  (the time stop's `client_id`, else the newest "Copilot plan" capture for
  the symbol made with them), its capture link, and one batched quote read
  (`chart_feed.quote_rows`, as `GET /copilot/quote`). An investigation with
  several plans shows its latest: the parts made within ten minutes of the
  newest. The only id out is the investigation's. A plan whose alerts have
  all fired or been deleted and with no open position drops off, and still
  shows in its investigation (Linked to this investigation). The desk's
  thread header reads the route; the thread list, the Charts dock and the
  Today screen read the board in process; route tests:
  `tests/test_copilot_plans.py`.
- **Plans card on the Dashboard** (`components/dashboard/PlansCard.tsx`),
  near the top of the owner Dashboard above Exit habits, owner-only and shown
  only while the lab is on. The collapsed summary shows plan coverage, fired give-backs, hit invalidations, time stops and recent alert counts. Refresh and pricing warnings stay visible. Expand **View positions** for one row per open position (Webull left out): the
  contract, open P&L in $ and %, then the plan it was entered under:
  "Invalidation 92.30 · 2.1% away" (or "hit"), "Time stop 15:30 · 41 min",
  "planned late" when the plan was saved after the fill, and the give-back
  watch (armed or fired) with the latest open-trade alert. A position with no
  plan says "No plan" with **Link plan** (the one-tap `/plans/link` page) when
  a saved plan is suggested for it, else **Plan it** (the same deep link as the
  unplanned-entry nudge). A tap on the row opens its position review
  (`Review this position: <trade id>`). With nothing open it says so beside the
  **Plan a trade** button. It refreshes every minute while visible and reads
  `GET /copilot/plans/positions` (`app/engine/plan_positions.py`): positions
  marked as `copilot_book.position_rows` marks them, the oldest linked plan
  capture, its plan card's invalidation alert and time stop (by the capture's
  investigation, made within ten minutes of it), one batched underlying quote
  read for the distance, and `position_alerts.for_trade`. The only id out is
  each row's trade id. Browser proof: `frontend/e2e/dashboard-plans-card.spec.ts`
  (with a 375 px phone check); route tests: `tests/test_plan_positions.py`.
- **Today read** (`GET /today`, `app/routers/today.py`): the retired Today
  screen's one owner-only read, kept for the desk's decision bar. It composes,
  each section on its own (one that fails reads `unavailable` and the rest
  stand): **Act now** (open positions within 1% of an armed invalidation or
  past a hit one, expiring today, with the give-back alert fired, or with a
  time stop due within 30 minutes), **Plans near a trigger** (armed plans not
  yet in a position within 1% of their entry or invalidation), **New since
  you looked** (Radar events since the last visit, thesis-watch triggers fired
  today, today's pre-market prep), **Held back** (pings the notification
  policy held today) and the week's planned/total entries and streak. It
  reads `copilot_plans.board`, then `plan_positions.positions` (one batched
  quote read), the Radar feed reader, `ThesisWatchTrigger`, `PremarketPrep`,
  `PhonePing` and `plan_streak.streak`. Read-only: it records no Radar visit
  and sends nothing. The Today page itself is retired: `/today` opens the desk
  (the Dashboard while the lab is off). Route tests: `tests/test_today.py`;
  browser proof of the redirect, the menu and the proxy:
  `frontend/e2e/today.spec.ts`.
- **Open threads read** (`GET /copilot/threads`): `{positions,
  investigations, watches, as_of}` from the no-symbol owner context pack
  (Owner context, below), each open investigation with its last three
  thesis-watch triggers. The desk showed it before the thread list replaced
  it; no page reads it now. A position is cut to symbol, instrument,
  unrealized %, give-back state and its clocks: no account, entry, mark or
  captured plan. Memories and habits are never returned, and the only ids are
  investigations'. It is a page read, not a turn, so the pack's size cap does
  not apply (`owner_context(None, bounded=False)`); each section keeps its row
  caps. Fixture mode serves the simulated pack. Replay says it is unavailable.
- `GET`/`POST /copilot/investigations` and `GET`/`PUT /copilot/investigations/{id}`
  hold saved investigations (below).
- All these routes are owner-only: they are in no assistant grant
  (`backend/app/access_manifest.py`), and `frontend/lib/backendProxy.ts`
  refuses `copilot` for the assistant profile.
- One turn (`backend/app/ai/copilot.py`) streams the answer and lets the model
  call twenty-nine read-only tools (`backend/app/ai/copilot_tools.py`): Radar group
  comparison, peer moves, symbol news, earnings dates (with the next dividend
  and recent splits), quotes (last, day change, volume), the market regime and
  Radar today, the symbol profile and the proof read-out, macro series and
  drawdown base rates, S&P 500 breadth and options positioning (all below), saved research,
  investigation changes (below), the chart and book tools below (including the
  trade review and the week review), option candidates (below), one moment on
  the chart (Explain this candle, below), and the owner
  context pack for another symbol (Owner context, below). It can
  also call `propose_plan`, which writes nothing (see Confirm a plan). Each tool
  reads an existing service in-process and returns a compact result with its
  source and as-of time. No market math is reimplemented.
- **Market regime and Radar today** (`backend/app/ai/copilot_regime.py`, since
  2026-11-02; the review of 2026-10-31 found the copilot had no way to say
  whether a move was the stock or the market):
  - `get_market_regime(symbol?)` is the backdrop: SPY, QQQ, IWM and RSP (day %,
    since open, opening gap, last 15 minutes) and, with a symbol, its sector
    ETF with the symbol's distance from it and from SPY, all from the latest
    recorded Radar pass (`app/engine/radar_regime.py`, the arithmetic Movers
    now uses, benchmark rows kept); VIX and the 10-year yield through the chart
    feed's index quotes (`chart_indices`, one bounded GET, 15 s cache); the
    macro calendar's FOMC, CPI and jobs releases for today and the next trading
    day; and the symbol's next earnings from the fundamentals cache only (a cold
    symbol says so and refreshes in the background; `get_symbol_events` waits
    for it). On a day Radar has not recorded, the newest recorded session stands
    in and the result says `prior_session`. Each block degrades alone: Radar
    off, the feed cooling down or an uncovered calendar day each read
    `unavailable` with a reason, never a guess.
  - `get_radar_today(group?, limit 1-12)` is the session's Radar feed as the
    screen shows it (`app/engine/radar_today.py`): saved events newest first
    with kind, symbols, benchmark, group, first-seen time, summary, measures,
    the latest revision, the latest news check's first three headlines (no
    links) and the owner's rating; and the latest pass's movers (SPY and QQQ
    day %, five leaders and laggards against SPY, six curated groups). `group`
    keeps one curated group's events or one symbol's. Longer feeds drop the
    oldest events, never cut JSON.
  - Both are market data only, so research jobs and the shadow book get them
    (`research_job.JOB_TOOLS`); the system prompt tells the model to read the
    regime beside the group comparison for "why is X moving" and to cite a
    Radar event by its summary and first-seen time.
  - In replay, every recorded read is cut at the frozen moment (events first
    seen, revisions recorded, news checks made and passes started after it
    never appear; ratings carry no time, so a cut never shows them) and VIX and
    the 10-year read `unavailable`: the snapshot has no index quotes. The
    fixture serves the NBIS scenario's backdrop and three simulated events.
    Tests: `backend/tests/test_radar_regime.py`, `test_radar_today.py`,
    `test_copilot_regime.py`.
- **Symbol profile and proof** (`backend/app/ai/copilot_profile.py`, since
  2026-11-02; the review of 2026-10-31 found the copilot could not answer a
  catalyst, valuation or "are the alerts helping" question from evidence):
  - `get_symbol_profile(symbol)` composes what the Symbol page's tabs already
    cache, each block read on its own: company and sector with a 240-character
    description, valuation (market cap, enterprise value, shares, P/E, price
    to sales and book, EV/EBITDA, 60-month beta, 30-day volume) and 13F
    ownership from `symbol_events.overview`; next earnings, last report, next
    dividend and recent splits from `symbol_events.events`; FINRA short
    interest (shares, % of shares outstanding, days to cover, change from the
    previous settlement, settlement date and its lag note), the short-volume
    share and the easy-to-borrow flag from `short_feed.view`; analyst targets,
    ratings, next-quarter estimates, the last three actions and recent report
    results from `symbol_analysts.view` (unofficial). Every block carries its
    source and fetch time, a cold or failed block reads `unavailable` with the
    rest standing, and the prompt tells the model to name the source and age
    of any figure it quotes. Market data only, so research jobs get it.
  - `get_proof(scope week|symbol, symbol?)` is the product's own proof as
    counts and verdicts: the exit-habit scorecard since the position alerts
    went live (`exit_habits.build`: verdict and reason, each habit's recent
    and baseline rate, alert responses and feedback coverage), the plan proof
    (`plan_proof.build`: verdict, caveat, planned and unplanned groups), the
    outcomes by kind (`outcomes.week` for this week, `outcomes.build` for one
    symbol) and the 30-day alert scorecard by the owner's decision
    (`alert_scorecard.scorecard`). No alert, trade or row ids leave; each proof
    fails alone. It is book context (`BOOK_CONTEXT_TOOLS`), never offered to
    research jobs, and the prompt says to quote its verdicts as they stand,
    "not enough data" included, and never to turn a count into a judgement of
    the owner. The Radar proof is not in it: `radar_proof.build` reads every
    pass of every event session and has no as-of cut, and the Proof page's
    Radar tile shows its verdict.
  - In replay both say `unavailable`: fundamentals are as they are now, and
    the proof is hindsight by construction. The fixture serves a simulated
    NBIS profile and proof card. Tests: `backend/tests/test_copilot_profile.py`.
  - `get_paper_book(symbol?, book?)` reads his paper book, or with `book: "strategies"`
    the QQQ strategy books, read only (§ Paper). Book context, never offered to
    research jobs. Tests: `backend/tests/test_copilot_paper.py`, `backend/tests/test_strategy_books.py`.
  - `draft_paper_order(action, symbol, …)` drafts a paper order card he fills with
    one tap; it never fills (§ Paper, "Tell the copilot"). Desk turns only.
    Tests: `backend/tests/test_copilot_paper_draft.py`.
- **Chart and book tools** (`backend/app/ai/copilot_book.py`):
  - `get_chart_context(symbol, timeframe 1m/5m/15m/1h/1D)` reads the same
    `chart_feed.workspace` as the Charts page. It returns:
    - the last 40 bars (New York times; OHLC, volume, relative volume,
      extended-hours flag);
    - the nearest three automatic level zones each side, with their
      tested, broken or reclaimed state;
    - the latest bar's VWAP and its 1σ band;
    - the relative-volume baseline;
    - the quote row: session open, high and low, and the previous close.
  - `get_positions()` lists open journal positions through
    `chart_journal.positions`, marked by the dashboard's quote engine: option
    mid, or the stock price. Each has stock or option (side, strike, expiry),
    quantity, average entry and mark (options per contract, i.e. premium ×
    100), unrealized $ and %, and days held. At most 15 are shown.
  - `get_trades(symbol, limit ≤ 10)` lists recent closed trades in one symbol,
    newest first: entry and exit time and price, P&L in $ and percent of the
    premium paid, hold time and up to 4 tags of at most 24 characters.
  - `get_trade_review(trade_id)` reviews one closed trade or open position
    (`backend/app/ai/copilot_review.py`; Review a trade or position, below).
  - `get_week_review(week_start?)` reviews one trading week (Review my week,
    below).
  - `get_level_history(symbol, level, side, entry?, lookback_days?)` or
    `(symbol, minutes, lookback_days?)` replays the owner's own closed trades
    in the symbol at a level like the one being drafted (Your history at this
    level, below).
  - `get_my_record(symbol?, setup?, dte_bucket?)` sums the owner's closed
    trades (Webull left out) joined to their AI review tags: count, wins,
    losses, win rate, total and median P&L, cut-rule breaks, top 5 mistakes
    and top 8 setups, capped at about 5,500 characters. `dte_bucket` is one of
    `0dte`, `1-3dte`, `4-7dte`, `8-21dte`, `22+dte`.
  - Journal times (`opened_at`, entry and exit) are New York wall-clock times,
    emitted with their offset (for example `-04:00` in summer, `-05:00` in
    winter), never as UTC. Days held count from that moment. Option marks
    are read in one batched quote call before the per-contract cache reads.
  - There is no memories tool since 2026-11-10: the owner context block
    carries the approved memories (§ Jobs). `get_positions`, `get_trades` and
    `get_owner_context` stay for what reaches beyond the block.
  - No account number, account id, broker id, trade id or fill id is ever
    returned. An account appears only by its name, with digit runs removed.
    Webull is left out (dormant).
  - The fixture serves simulated versions. In replay, the chart is
    unavailable (the snapshot has no bars) and so is the book.
  - Research jobs never get `get_positions`, `get_trades`, `get_memories`,
    `get_trade_review`, `get_week_review`, `get_level_history` or `get_my_record`: a job reads
    untrusted pages and can fetch URLs, which could carry the book out. Those
    aren't even registered for a job; `get_chart_context` is allowed.
    `get_option_candidates` and `get_moment` are kept out too: the job
    allowlist (`research_job.JOB_TOOLS`) grows only by decision.
- Limits per turn: 4 model rounds, 8 tool calls, a 10 s timeout per tool,
  120 s per turn, and 6,000 characters per tool result. Tool inputs are
  validated (ticker pattern, at most 8 symbols, no extra keys).
- A round's tool calls run side by side, each in its own worker thread with
  its own timeout and error handling, and their results go back in the order
  the model asked for them, followed by the answer-shape reminder; a failed or
  timed-out read keeps its place as an error block. Since 2026-11-08 the chart
  feed no longer queues them: its lock covers only its cache, budget and
  backoffs, a request already in flight is joined rather than sent twice, and
  different Tradier reads (this round's, the alert monitors', the Charts
  tab's) go out together, at most four at once so the alert monitors' quote
  reads keep room in the shared connection pool (`backend/app/engine/chart_feed.py`). Before, one
  lock was held across every Tradier call, so three 300 ms reads in one round
  took 936 ms; now 310 ms (§ Where the wait goes).
- Before the first round, the owner context and the carried evidence are read
  side by side, and a live turn with a selected symbol starts that symbol's
  quote read beside them (`copilot.prefetch`); when the owner's words name a
  price (`$142`, `142.50`, a whole number of two to five digits that is not a
  time, date or percent) it starts the symbol's 5-minute chart context too.
  These are the reads the first tool round nearly always makes. They fill the
  chart feed's own short cache (quotes and today's minutes 15 s, the daily
  tail 60 s), so the model's call for them is served from it with the feed's
  as-of, and a call after it expires reads again: nothing new is cached and
  nothing is kept across turns. The as-of the model sees is the prefetch's,
  at most the cache's 15 s before its own call. The turn never waits for a
  prefetch and drops its result. A prefetch that fails puts that read in the
  feed's usual 15 s backoff, as any failed chart read does, so a model call
  inside it reports the source unavailable (or the older data, marked) rather
  than trying again; a model call made while the prefetch is still reading
  waits for it instead of sending a second request. Fixture
  and replay evidence are never prefetched. What the model is told and asked
  is unchanged.
- The browser sends text-only history: at most 24 messages, 4,000 characters
  each, 40,000 in total. Tool results are never accepted from the browser.
  Evidence is re-read when the model needs it.
- On the Desk, `draft` events stream words into the current answer. A tool
  call clears its preamble. One final `text` event commits the answer and
  any evidence note to the transcript. Other jobs still stream `text`.
  Older clients ignore drafts and get the complete answer at the end.
  While nothing else is visible, a quiet
  status line shows the model's progress notes (`progress` events, from
  `thinking: {type: "adaptive", display: "updates"}` with the
  `thinking-display-updates-2026-08-18` beta) or what the turn is doing
  ("Reading evidence…", "Weighing the evidence…"). Under it, each completed
  read adds one small fact line as it lands, in arrival order ("NBIS +0.84%
  vs SPY +0.09%, 4 of 6 peers up (15m, 11:12)", "3 headlines since 08:10,
  latest 10:40", "Web: 3 results"). The server builds it from the result
  itself, never the model (`backend/app/ai/copilot_tool_summary.py`, the
  completed `tool` event's `fact`): numbers at the result's own precision,
  times New York, at most 90 characters, headlines counted and never quoted,
  and none for a read with nothing to summarise or a shape it cannot read
  (plans, the book and the owner context get none). Both disappear when the
  answer's first text arrives; the Sources line still lists every read.
  Telegram, the eval, the companion and the research job ignore the field.
- **An answer cut off** (the server restarts, the connection drops, the tab
  sleeps, or nothing arrives for 150 s, longer than a whole turn) ends in one
  quiet line, "This answer was interrupted.", with **Ask again** (the same
  question as a new turn) on the latest answer, never a progress line that
  stays (`lib/copilot.ts` `streamTurn`: a stream that ends without its `done`
  or `error` event). It is saved with `metrics.error` `interrupted`, and any
  older reply without words, cards or metrics reads back the same way on later visits (`fromSaved`).
  Other saved failures keep a warning even when partial text or cards arrived before the error.
  Only the answer streaming now
  shows a progress line. Proof: `frontend/e2e/copilot-desk-live-fixes.spec.ts`.
- Prompts and answers are never logged; they are stored only as a saved
  investigation. One metrics line per turn is
  logged: model, first feedback (first progress note, tool call or answer
  text), first text, longest wait between visible events, total latency, tool
  names, tokens and estimated cost. The UI shows the same metrics inside each
  answer's folded Sources line.

## The desk

The desk is the owner's home while the lab is on (2026-11-12): opening the app at `/` (the installed phone app's start
URL too) lands here, Desk leads the sidebar and the phone's tab bar (on the desk itself a phone's bar is the desk's own, § Phone), and Today and the Dashboard leave the bar. Today
already forwards here; the Dashboard stays one tap away at `/dashboard` under More → Journal for the journal tables,
all-time and weekly closed P&L and performance. Assistant and sample viewers, and the owner while the lab is off, keep
the Dashboard at `/` as before.

Open Desk to land on the **cockpit** (since 2026-11-10, stage 1 of the approved cockpit; it replaced the stacked Now
screen of #733): one screen that says in a few seconds what is going on and puts the best information one tap away
(`frontend/components/copilot/CopilotLab.tsx` lays it out, the pieces are in `Cockpit.tsx`, the look in
`CopilotLab.module.css`). From reads the desk already makes (`GET /copilot/desk/session`, `GET /copilot/desk/threads`)
plus one small one for the book's sparklines (`GET /copilot/desk/sparks`) and one for What's moving
(`GET /copilot/desk/moving`):

- **The desk he picked** (2026-12-08; eight choices he made one screen at a time, on the `rework` sandbox first).
  Where a bullet below still describes the Needs-you strip, the Right now box or the older row, this one wins.
  1. **Position rows** (`Cockpit.tsx` `RowFacts`, `CutBar`, `guardLine`, `cutOrder`). One line: the ticker and
     contract, P&L in dollars and percent, where it is against his cut line ("31% above cut", or "past cut $2.80" in
     rose; a planned position keeps "N% to stop"), time held, at most one amber tag (Past stop, Near stop, Giving
     back) and, on its last day only, "0DTE · 5h left". A bar runs from the cut line to the first buy with a dot for
     the price now, rose once past the line. A second line appears only when a guard fired, in the ping's words
     ("Cut, don't add · sell 2 of 4", "Over $1,000 cap · sell 2 of 4", "Held past the hour, under your cut · cut
     it"). Rows sort closest to the cut first. No exit order, size against his usual, earnings and days left are on
     the position card. The Chart seat's strip chips say the same.
  2. **The bell** (`DeskBell.tsx`, `GET /copilot/desk/notifications`). No banner and no Right now box. A bell in the
     top bar counts what needs him and is amber while a guard waits. It opens a wide dropdown on a laptop (a click
     outside or Escape closes it) and a full screen on a phone. **Needs you now** is pinned: positions past a cut
     line or stop or over the size cap, each with I cut it, Holding +15m and Robinhood (`DeskRightNow` in its `bell`
     form), then what else waits on a decision (`deskNeeds`), then any feed the guards are blind without. Under it,
     **Earlier today** and **Older**: every ping sent to the phone in the last 7 days (`PhonePing` rows with decision
     `sent`), each with what he did next once the fills said. Chips narrow it (All, Guards, Reviews, Other) and the
     pick is kept on the device. Since you looked sits under today's pings.
  3. **The chart** (`DeskChart.tsx` `setLower`). Volume is drawn inside the price pane, along its bottom fifth on its
     own scale. RSI is off until he turns it on in Studies (his Charts workspace no longer turns it on here). His cut
     line is drawn only on the option's own chart, as before.
  4. **The left column** is the book alone. Watching and What's moving wait behind **Watch** in the top bar (in the
     Chart seat it gives way to the Desk seat); Practice, the scorecard, the practice goal and his rules wait behind
     the top bar's menu ("Practice, rules and scorecards"). Both are kept per device (`desk.watch.v1`,
     `desk.extras.v1`). The day's block shows only before the open (the brief) and after the close (the day report).
  5. **The position card** (`DeskPosition.tsx`) is short: the contract and P&L, the price against his cut line with
     time held (or the plan's entry, stop and target), one warning line at most (only a take-profit working; else no
     exit order working; else "Worth $0 at expiry if NBIS stays here"), Open in Robinhood, and **Details** for the
     rest (the price and the stock now, tickets, More, his record, the option's standing), kept as he left it
     (`desk.position.details.v1`).
  6. **A phone's tab bar** is Positions, Chart, Alerts, Ask, then the app's More. Alerts opens the bell full screen
     and carries its count. Chain and Orders moved to the top row's ⋯ menu. The top row keeps its buttons and gains
     the bell.
  7. **The copilot column** starts folded on the Chart seat and stays as he left it per device
     (`desk.side.folded.v1`).
  8. **One red bar** (`DeskHealth.tsx` `blindFeeds`), only while the guards are blind: fill emails down, Robinhood
     not answering, or no option prices while he holds an option. The same line is pinned in the bell. A source that
     is only behind stays a dot in the status line.
  The older browser specs open with Details, Watch, Practice and the copilot column shown (`playwright.config.ts`);
  `frontend/e2e/copilot-desk-risk-badges.spec.ts` ("the desk he picked") checks the new defaults and the bell.
- **Where things live** (the layout pass of 2026-11-13; `frontend/e2e/copilot-desk-layout.spec.ts`). The order follows
  his day. What needs a decision keeps the top (the Needs-you strip) and his positions the left (the book, always
  first in its column). The centre is the selected ticker's tools and nothing else: the **Chart** always on top, and
  under it **the dock** (since 2026-11-16): **Position | Chain | Ticket | Notes** (Check a call left the strip on 2026-12-05: L and ⌘K open it, and its tab shows while it is open), with a **Grid** button
  at the dock's right that opens the Grid over the whole centre until **Back to chart**. Going from an idea to its chart,
  its chain, a contract and the ticket never hides the price. The right side is the copilot, with the **Feed**
  (his own items, ideas, the market) behind the tab beside it (**Copilot | Feed**), so the chart stays on show while he
  reads the Feed: a Feed row's chart, Scanner row or unusual contract changes the centre in place and the Feed stays
  where it was, on the pick he left (Mine, Ideas with its Radar / Scanner / Unusual pick, Market, All; kept while he
  stays on the desk). Picking a book or Watching row while the Feed shows leaves the Feed up (the copilot opens that
  ticker behind its tab, which names it); anything that asks the copilot (a Feed row's Ask or Plan it, the strip's
  answers, the palette, the thread list) brings the copilot forward. From 768 to 1179 px the Feed is a drawer on the
  right opened by the top bar's **Feed** button; a phone has it as a view, opened from the top row's **More** (§ Phone; since 2026-11-26 the Feed chip shows only while the Feed is open). Every place has a key while not
  typing and a ⌘K command (§ Keys and the palette). Nothing was removed: each piece is at most two taps from the desk.
- **The calm pass (2026-11-16).** After the close the owner found the desk "still sooooo much going on": every fact
  showed in two or three places. The rule since: every fact is shown once, in one place; anything secondary is a hover,
  a tap, the chart's ⓘ or ⌘K; nothing became copilot-only and nothing left the app; safety stays in view (positions,
  working orders, the Needs-you strip, a red money-source warning). What moved: the market's line (clock, SPY / QQQ /
  VIX) is ⌘K's **Today** command and the status line's hover; Realized today and Open are the book heading's hover (and
  the Today command's hint); the account line sits under the book's heading, only while Robinhood is live; Now and Plan
  a trade are ⌘K's (N for a plan; the chart, the Chain and the Feed keep their own Plan buttons); health is the status
  line's (the bar shows a dot only while a money source is behind); the book's sparklines went (the chart has the day);
  the chart's facts lines, its key and the library's attribution are the header's ⓘ; the corner read-out shows while
  the pointer is on the chart; an answer has one row under it; suggestion chips show only on an empty conversation
  (then the thread's ⋯ menu has them as Next steps).
  On the busy after-close desk the first screen went from 78 controls and 79 pieces of text to 60 and 46 at 1440 px,
  29 and 21 to 17 and 14 at 375 px (`frontend/e2e/copilot-desk-calm.spec.ts` counts them).
- **Top bar.** One row: Menu, Desk, the **mode switch** (Real | Paper | Replay, § Real, paper and replay; a phone has it at the top
  of Positions), in Paper mode the paper book's value, then at the right the health dot only while a money source is
  behind (§ Data health; a phone keeps its dot), the **Day button** (§ The day's checklist: "Start the day" before 9:30 on a weekday, "Close
  the day · N to review" after the close, a quiet "Day" in between; amber only while something is still to do and the
  Needs-you strip is not asking, so one amber thing asks at a time; on a phone
  an icon over one word), **Threads** (the
  thread list's drawer; no count on the button, since the strip counts what needs him) and Jump to or ask… (⌘K). The
  market's line ("Closed 16:00 · SPY −1.92% QQQ −2.67% VIX +18.70%", "Live 11:48 ET · …") is ⌘K's **Today** command,
  whose hint is the day's money (**Open**, every open position's unrealized P&L at the book's last read, and
  **Realized today**, the trades closed today, New York's day, Webull left out: the session read's `realized_today`;
  absent until it is not $0), and the status line's hover. Today's Main chat is ⌘K's **Now** (and the breadcrumb's).
  Under his positions, **the tax line** ("2026 tax · set aside ~$3,600"; `components/copilot/TaxLine.tsx`,
  `GET`/`PUT /copilot/desk/tax`, `app/engine/tax_line.py`): what to set aside from the year's realized P&L, each exit in the calendar year it
  happened, partial exits of open positions included. A tap opens that P&L, each account's part and the rate, which is his to
  change (saved for every device; 30% until he does). Only taxed accounts reach the set-aside: IRA trades do not, and
  Webull's do, unlike the rest of the desk. A losing year sets $0 aside. From January 1 through April 15 last year leads
  and the new one is in the detail. It is an estimate: no wash sales, carried losses, fees or other income, and a rolled
  option's result counts when its new leg closes, as the journal books it.
  **Closed P&L** by period (`components/copilot/DeskPnl.tsx`, `GET /copilot/desk/pnl`): Closed today, Week (from Monday),
  Month and Year, under the account value on a phone and in the top bar from 1280 px, where the account value and today's
  change stand beside it on every seat. Each trade counts whole on the New York day it closed, as
  `realized_today` counts it; Webull is left out (the review calendar keeps it) and the book's account filter applies. Open positions are not in it, and
  partial exits of open ones wait for the close (the tax line counts those per exit, so its year can differ). A tap opens
  Journal summary on that period, for the same account. The position card shows **Today** beside its P&L since entry: Robinhood's move today
  carried to the live price, left out when unknown or when the position was opened today.
  An open position's trade page (`/trades/<id>`, `components/OpenTradeNow.tsx`) leads with the same row's figures: P&L now,
  today's move, the price against the cut line, Open in Robinhood, and the Contract view's chart with the fills on it.
  Under the book's heading, **the account line** while the Robinhood feed is live ([the feed](robinhood-read-feed.md)): one tappable group
  per account (Roth IRA, MCP; Individual only while it holds something), its label and number masked to the last four,
  total value, today's change in dollars and percent, options value, cash, buying power and **open** (its positions'
  unrealized P&L). Today's change is not a figure Robinhood's portfolio read gives: it is each open position's move
  since yesterday's close (an option opened in today's session, since its cost; a weekend or holiday read is the last session),
  summed, so trades closed today are not in it (they are in Realized today). When Robinhood's order history shows an
  opening fill today on a position held from before, that account's change is left off (the new contracts or shares
  would count from yesterday's close); with the order history switched off it cannot be told. Whenever any position
  lacks a figure (an option's open date included) the figure is left off, never shown as $0. Between Robinhood reads the
  live prices move the total, today and open by what they move those positions' P&L. A small funnel in front of the
  chips says what they do ("Tap to filter the book", "Book filtered" while one is picked; the words from 1280 px, the
  funnel and its tooltip below). Tapping an account narrows the
  book (and its Orders group) to that account's rows, and the book says so under its heading: "Showing Roth IRA only ·
  **Show all**" (Show all clears it), and to a journal row carrying one of its orders; a journal row
  Robinhood does not show belongs to no account and waits until the filter is cleared. Tapping it again shows every
  row; the line going unavailable clears it too. Not live (signed out, expired, unavailable, stale): no account line
  and no money (the book's heading says "Robinhood stale · as of 4:30 PM"); with the feed switched off, no
  account line at all (on a phone the value block at the top of Positions takes its place, § Phone). Before it, **the day's value line**:
  total account value through the session (the tapped account's alone), change since the first reading, fills as dots,
  breaks as gaps; hover or tap for the high and low ([the feed § The value line](robinhood-read-feed.md#the-value-line)).
- **Right now** (`components/copilot/DeskRightNow.tsx`, since 2026-11-27). Before a conversation has a word in it, the
  copilot's column was an empty box with a hint. It now opens on what needs a look: each open position past its cut
  line or stop, near its stop, giving back, or expiring today or tomorrow, most urgent first (the book's own order),
  in one line of what is true now ("past cut $3.78 · now $3.35 · expires tomorrow", red while past a line or near a
  stop) and one question for the copilot (**Ask**; asked across everything, as the strip's Ask why is). Past a cut
  line or plan stop there is no question for Claude (since 2026-11-30: the Nov 27 leak replay found Claude's cut-or-hold
  calls lost to always cutting, so the cut stays a plain rule): the row's actions go on a line of their own, **Close
  ticket** (copy only, a lone long option), **Robinhood** (the contract, else its stock's page, `book.robinhood_url`
  from `position_alerts.robinhood_url`), and **Cut it** / **Holding +15m**, each one `decision` day-journal entry
  ("Exiting. …" / "Holding. …") that the alert scorecard reads; the row then says what was saved. A desk hold has no
  ping behind it to re-send, so it pings nothing; the phone's cut pings do. The line opens that position on the desk. With nothing needing a look, one grey line: "Nothing
  needs you · 3 open, none past a cut line or stop." A cut line with no price yet is never called clear: "No price yet
  for 1 position with a cut line: not checked against it." It reads nothing of its own (the thread list's rows and the shared
  live prices) and goes away with the first word of the conversation; the generic hint shows only without a book.
  Never in Replay or above the Feed; it is in the opened conversation. Proof: `frontend/e2e/copilot-desk-right-now.spec.ts`.
- **Status line** (from 768 px; a phone has its tab bar there): one thin row along the desk's bottom, under the
  cockpit and Replay alike, so it never covers them. The mode's mark and whose book ("Real · Roth IRA ••8267", "Paper ·
  real book unchanged", "Replay · real and paper books unchanged"), then only what is not fine, in words (§ Data
  health); with nothing wrong, "All live" or after the close "Market closed · all fine". A tap opens every source.
- **Needs you** (`NeedsStrip`), **the Needs-you strip**. Only what needs a decision now, in amber; most of the day
  there is none and the strip is absent. Nothing in it is dismissed and there is no Seen: the strip shows the single
  top item with its own answers, and **+N more** opens every other item at once, each with its own answers. The rules
  (`lib/desk.ts` `deskNeeds`), followed tickers only, in this order:
  0. (since 2026-11-27, after the leak replay found the plain cut rule beat the copilot's calls) a position trading at
     or under his cut line at the desk's live prices (the book's Past cut test): "ORCL 11/14/26 250C · now $3.35 · cut
     $3.78" and one button, **Review position** (since 2026-12-05: the position's panel, where the price, the cut line and
     Open in Robinhood sit together; the copy-only closing ticket stays on the panel and the Ticket). While it leads, the strip is red and says **Cut line** instead of Needs you. Opening
     the ticker does not clear it: only the price back over the line or the position closed does. A give-back or other
     alert on the same position is left out while it shows;
  1. a position alert that fired today and is not answered yet (give-back, wrong way, held an hour; the session
     read's `to_answer.alerts` rows marked `today`; a rating on the phone or the desk counts as the decision): "NBIS 11/14/26 105C: give-back alert at 10:31 AM", **Open it**, **Ask why** (sends "Why is
     NBIS moving today?" in today's conversation);
  2. a confirmed plan's level reached: a position past its invalidation (its book tag Past stop), or an armed plan
     whose entry or invalidation was hit today ("CRWV plan: entry 99.00 reached at 10:12 AM", **Open the plan**, Ask
     why); or a card waiting for Confirm or Dismiss (**Open the card**);
  3. before the close, an option that expires today, with or without a plan (**Open it**);
  4. before the close, the fills waiting to link to a plan, one item (**Link it**).

  An item clears itself when its condition ends (the alert's day ends, the level is no longer hit, the card is
  confirmed or dismissed, the option expires at the close, the fill is linked) or when the owner opens that ticker:
  its book row, the strip's own button, its thread or its desk view. Opening counts as having seen it for the rest of
  the day in this browser (`localStorage` `desk.opened.v1`, ticker to the time of the latest open); only an alert or
  a level reached after that open brings it back. Never in the strip: "no plan" on its own, a plan offer ("want a
  plan for this?"), an expiry later than today, Close the day (one quiet link under the after-close day report, and
  ⌘K) or anything about ratings. A position's P&L and distance to its stop are the book row's, so an item names only
  what happened. Amber on the desk means this strip and nothing else: tabs, tags, buttons and verdicts elsewhere are
  neutral. It shows on every desk view that shows the book: Now, a saved conversation (`?thread=`, Main chat included)
  and a position's desk view. A plan item appears only for a ticker with a followed row. Opening a ticker by a link
  (a phone ping's, `?symbol=`, `?thread=`) counts as opening it. When a read it depends on fails (the thread list's,
  its positions or plans section, the session read or its alerts), one quiet grey line says so ("Needs you could not check today's alerts just now; it will read
  again in a minute.") instead of an empty strip that looks like nothing waits.

  No longer in the strip (each can come back if the owner asks): an option expiring in one to three days with no
  plan; a plan near (within 1% of) its entry or invalidation; a position within 1% of its stop (the book's Near stop
  tag); a time stop coming due; Act now's give-back reason from an alert on an earlier day; Close the day and its
  count; and the Seen button.
- **What's moving** (`components/copilot/MovingStrip.tsx`, `GET /copilot/desk/moving`, `app/engine/desk_moving.py`,
  since 2026-11-12), under the Needs-you strip and across the book and the centre (on a phone, on Positions under the book): one thin
  row (36 px) that says where the action is today. It starts **folded** to a 24 px "Moving ▸" line (since 2026-11-13: it
  is the market's, not his book's), and opening or folding it is remembered in this browser's `localStorage`
  `desk.moving.collapsed.v1` ("0" open, "1" folded); folded, it still reads once a minute, so opening it shows today's
  tiles at once. It says where the
  action is today. Group tiles first: SPY, QQQ, IWM, the sector ETFs (SMH and the eleven SPDRs, biggest gain first),
  then his own groups: Watching (the median of his watched names) and the Research tab's AI-buildout groups (the
  median of their companies; a group with a change for fewer than half its members is left out). Then the movers: the
  biggest day changes among the names he holds (the journal's open trades; the strip never touches Robinhood) or
  watches, then Radar's recorded movers, each with a one- or two-word reason only when the app already has one
  (Earnings from the earnings cache: a report that day or the weekday before; a Radar setup card or event that
  session). Each tile is tinted by the size of the move and always writes out the arrow, sign and number, so colour
  is never the only signal. A tile selects its symbol in place, as a watched name does; a group tile opens its
  members (the sector's Radar stocks, the group's companies) to pick from. Nothing to rate, dismiss or count. Changes
  come from Radar's recorder first (the newest pass: live while it is under three minutes old in the session, else the
  last session's close) and one batched quote read for the rest, only in the session and after today's close (then
  the regular-session close); before the open those names have no change rather than a rolled-over one. Kept 45
  seconds. Outside the session the row starts "At the close" ("At Wed's close" for an earlier day); with nothing to
  show, one grey line says moves are unavailable, never zeros. A ticker set to Not following is in no tile or list,
  and if that setting cannot be read no movers or Watching group show. Placed above the book and the centre rather
  than atop the centre: it takes the same height from the chart either way, but here it is about twice as wide and,
  on a phone, first on the screen.
- **Left: the book** (`Book`). One dense row per open position the owner follows: ticker, contract, unrealized P&L in
  dollars and percent (no sparkline since the calm pass: the chart has the day), the bar placing it between the plan's invalidation (left)
  and entry (the tick) (nothing without both: no bar, no plan), the distance to the stop ("4.3% to stop"), on a short-dated long option with no plan how far over his cut line it
  trades ("31% over cut $5.60", `Cockpit.tsx` `overCut`; past it, the row's red Past cut line flag says so), days to
  expiry on every row and at most one tag (this year's expiry drops the year: "11/14 105C"). **The book's tag** says
  what is true now, and only when it tells him something. The backend's state, first match wins
  (`copilot_desk._book_state`): **Past stop** (the plan's invalidation was hit), **Near stop** (within Act now's 1% of
  it), **Giving back** (still in profit now, and the give-back alert fired with no new high since), **On plan** (an
  invalidation or time stop stands) or no plan. The row shows (`Cockpit.tsx` `bookTag`) Past stop, Near stop or
  Giving back, else On plan; a
  position with no plan shows no tag (its missing bar and the day report's "Open without a plan" line say so).
  **Risk badges** come before the tag: **0DTE · 1h 05m left** for an option on its last day (amber, red in the last
  hour; to the market calendar's close today, early on a half day), **No exit order** for a long option Robinhood holds now (the row
  matched or new in the live book) with no sell-to-close working (a buy to open is a scale-in, not an exit; only while
  every working order was just read whole: the live view's `orders_read`, from the order-history pass the no-exit alert
  uses; otherwise nothing is said), and **N× usual size** when a long option's premium paid is at least
  2× his median long option position over 12 months (`book.size_x`, `fill_interrupts.usual_size`: the large-size
  interrupt's usual, from 20 positions). An option down 90% or more gets no No exit order badge (`NO_EXIT_FLOOR_PCT`)
  and waits, unless picked, behind one grey line at the book's foot, "2 nearly worthless · −$1,140 ▾" (since
  2026-11-27: three dead options led his live book). A
  position under its entry is never Giving back, however recently the alert fired. While the Robinhood feed is live,
  "in profit" is Robinhood's P&L. The row's facts wrap onto a second line rather than run under the P&L, at any
  width. Its pen (a note) and eye (Not following) show on the row's hover or keyboard focus with a mouse; a touch
  screen always shows them. A phone row keeps only a full-size pen: the eye beside it hid positions by mistake, so on
  a phone a ticker is hidden from its thread's header. A phone's top row is the data health dot, the Day, Jump to and one
  **More** holding Threads, the Feed, Practice and the Real/Paper/Replay switch (since 2026-11-26 the phone's home is
  positions first, sorted by which need action, with a plain flag on any past its cut line or expiring today; the account
  table, orders, plan, plan streak and practice are off its first screen). These come from each position row's `book` (`copilot_desk._book`). Selecting a row shows it in the centre at once and, where the copilot sits beside it, opens
  its conversation (its own, else the ticker's newest open one, else its link; a position whose link leaves the desk
  opens the symbol's desk view). The desk never reloads for it: a symbol's desk view opens in place (see *The address*
  below), so the book, the top bar, the strip and the centre keep their data. Each row's eye sets its ticker to **Not following**; those sit behind "N not followed
  ▾" at the bottom, each with Show again. **The heading** is one line: "Your book · 8 · at risk $1,969" with its
  REAL mark. The at-risk figure (see Exposure) never folds; its full line ("At risk now: $1,969 in 5 options · usual
  day $1,068") is its hover, and Open and Realized today are the heading's hover (Open adds "(prices behind)" while a
  price in it is no longer live, as that row is greyed). "Robinhood stale · as of 4:30 PM"
  (red, as the status line says it) shows under it only while Robinhood is behind; live, a small ↻ reads it again.

  **The left column, top to bottom** (since 2026-11-16, money and safety first): the book (real positions and working
  orders, At risk now under its heading); **Watching**; the time of day's block (below: the morning brief, Since you
  looked or the day report with Close the day) with the practice goal under it; **How I'm doing · this week**
  (`DeskPractice.tsx` `HowImDoing`), one neutral block outside any paper frame: two labelled columns, REAL and PAPER,
  each with closed trades, P&L and win rate since Monday 00:00 New York (a weekend reads the week just ended; a side
  with no closed trade shows dashes). It reads the paper book's `score.week` (`paper_book.week_score`: paper positions
  by close day, real trades as the journal counts them, Webull left out), so it adds no read of its own; nothing shows
  until that read lands or while no paper run exists. Replay keeps its score in its own REPLAY line. It folds like the
  column's other sections (piece `scorecard`, a slim stub; foldable by hand, never suggested); **My rules** (`DeskPractice.tsx`
  `RulesAndGoals`), one neutral line outside any paper frame, since rules and goals cover real trades too ("My 4 rules ·
  followed on 3 of 5 trades · goals 1 of 2 this week ▸": followed counts closed paper and matched real trades together;
  goals count those met so far), opening in place to the followed / broken split, Edit my rules (the editor) and the
  goals line with its editor; then **Practice** (`DeskPractice.tsx` `Practice`), one block with a line each for his
  paper book ("PAPER Mine · 2 open · 1 working +$29.30 ▸"), QQQ overnight, QQQ momentum ("PAPER QQQ overnight · holding
  · +19.1 bp avg ▸") and Replay ("REPLAY 4 trades +$132.00 ▸" and **Replay a day**, which opens Replay). Each line
  carries its mark and opens its full section in place (`DeskPaper`, `DeskOvernight`, `DeskMomentum`,
  `ReplayPractice`); which are open is kept for the browser tab (`sessionStorage` `desk.practice.v1`). The paper line
  opens by itself while a paper position or working paper order exists, and closing it then is kept apart from closing
  it on a quiet day, so open paper risk never starts hidden. On the laptop (since 2026-11-27) the whole block is one
  folded line, "Practice · not real money ▸", until he opens it (`practice-toggle`, kept for the tab under `practice`, or `practice.risk` while paper risk is open,
  in the same store), so the real book leads the column; open paper risk, a line left open, a link into a line and
  ⌘K's places open it without asking, and a phone, which already keeps it under More, starts it open. Each line keeps its fold id (`paper`,
  `strategy.overnight`, `strategy.momentum`, `replay.practice`); the rules checklist at entry stays on the paper
  confirm and the Ticket. Reads are unchanged: the lines use the reads their sections already made.
- **Watching** (`components/copilot/Watching.tsx`, `GET /copilot/desk/watching`, `app/engine/desk_watch.py`), under
  the book: the names he watches and does not hold. The list of record is the app's own watchlist, the Charts one (the
  `chart_settings` row's `watchlist`, at most 30; never saved, both screens show Charts' starting names), so Charts and
  the desk show one list. One compact row each: ticker, last price, change today, the book's sparkline, and when he has
  one, the nearest armed level (a confirmed plan's entry or invalidation, or a chart alert: "entry 168.00 · 1.1% away")
  or a Radar setup card that fired today (a small "Setup 10:42 AM" mark). A name he holds is the book's row only; a
  ticker set to Not following is in neither (if that setting cannot be read the list says it could not be read). Order:
  near names first (a level within 3%, or a setup today), then today's biggest moves, a name with no price yet last;
  eight show and the rest wait behind "N more". No amber: facts only, nothing asks for a trade. Selecting a row is
  selecting a position: the centre's chart and, beside it, the copilot (the symbol's newest open conversation, else its
  desk view) switch in place. Its menu: **Ask the copilot**, **Plan a trade** (the plan form), **Open in Charts** and
  **Stop watching**. **Add** takes a ticker the app knows (Radar's universe or one he has traded, else one quote read
  must return a price). A phone folds the section to one line, "Watching · 16 ▾", until tapped.
  Adding and removing write the app's list, never Robinhood. **Import from Robinhood** (then **Sync from Robinhood**)
  reads his own lists only on his tap ([robinhood-read-feed.md](robinhood-read-feed.md)): it offers his custom lists by
  name and size, ticked (after an import: the ones he chose then, and any list made since); curated Robinhood lists and
  the options watchlist are not offered. The stocks and ETFs of the ticked lists are added; crypto pairs, futures and
  indexes are skipped and counted ("11 added, 4 skipped: 2 crypto, 1 futures, 1 index"). A name stopped here is kept in
  the settings' `watchRemoved` and a later sync does not bring it back (adding it by hand forgets that); the list never
  passes 30 (the rest are counted). With the feed off, signed out or expired the import says so and the list works by
  hand. Prices cost no new read: the watched names ride the book's sparks read (`watch=`): their last price and change
  come from its one quote read (or Radar's recorder), and their line only from the sources that make no call of their
  own (the recorder, a chart's cache, the batched Alpaca read), never a Tradier minute read each; before the open a
  watched row shows no change rather than a rolled-over +0.00%. The Watching read itself is database reads only. Being
  watched starts no model turn, alert or ping. The copilot is told the watched symbols in one line (§ Owner context).
- **Live from Robinhood** ([robinhood-read-feed.md](robinhood-read-feed.md); off unless `ROBINHOOD_READ_ENABLED=true`
  and a usable sign-in file). `GET /copilot/desk/threads` carries `robinhood`: its `state` (`off`, `signed_out`,
  `expired`, `loading`, `unavailable`, `stale` or `ok`), `as_of`, and each shown account's label, masked number, total
  value, cash and buying power. While it is `ok` (and `joined`): the top bar shows one chip per account (label, `••last
  four`, value); each book row carries its quantity, and its account tag when the book spans more than one account
  (one account is the chip's, not a word on every row); a journal position matched by contract (same
  account first) takes Robinhood's P&L, quantity and mark (`book.live` `matched`) and keeps its plan, meter, state and
  thread; a position only Robinhood shows (the fill email has not arrived) is a `robinhood:` row tagged **New · not in
  the journal yet** with no plan; a journal position Robinhood does not show stays as the journal has it, tagged **Not
  on Robinhood** (only when every account's positions read). Options come first; stocks with no plan wait behind
  "N stock positions ▾". Live, a small **↻** at the heading's end reads Robinhood again (its hover: "Live from
  Robinhood · as of HH:MM · read again"; `POST /copilot/desk/robinhood/refresh`, no input); signed out, expired,
  unavailable or stale, one line under the heading says so ("Robinhood stale · as of 4:30 PM"); then the book is
  exactly the journal's. The line and the status line come from one state: Robinhood is behind when the book's read
  or the health read says so (`DeskHealth.tsx` `reportBookLive`; a read whose join with the journal failed counts as
  unavailable). When the book's read was live but the health read says behind (a newer read, or only the
  order-history pass), the line says the status line's own words ("Robinhood behind since 16:30") and the ↻ stays. On 2026-11-16 they disagreed: the book's read
  started Robinhood's refresh and said stale, the health read eight seconds later saw the refresh done and said live,
  and the book kept "stale" until its next minute. Off, nothing changes and no line shows. Not followed tickers stay hidden. Display only: nothing is
  written to the journal. The copilot sees the same snapshot's numbers (§ Owner context), never a Robinhood tool.
  With the order-history pass on (`ROBINHOOD_FILLS_ENABLED` `shadow` or `true`), working orders and today's fills show
  on their book rows (`book.orders`) or, with no followed row, in a small **Orders** group (`robinhood.orders`); see
  [robinhood-order-fills.md § On the desk](robinhood-order-fills.md#on-the-desk).
- **Earnings and macro days** (`app/engine/desk_events.py`; `components/copilot/EarningsTag.tsx`, `ChartEvents.tsx`).
  Book and Watching rows carry a short tag, **ER Thu** (**ER 11/24** a week or more out, **?** when the date is only
  estimated): grey when the next report is within 7 trading days (weekends and the macro calendar's `market_closed`
  days skipped), amber when a held option on the ticker expires on or after the report date, however far off (the
  report is inside the contract's life; the calendar has dates only, so a same-day expiry counts). No tag otherwise, and
  none for a fund, a ticker with no upcoming date (nothing is projected from earlier quarters) or one he does not follow.
  One read for both lists, `GET /copilot/desk/events?symbols=…&held=SYMBOL:YYYY-MM-DD,…`, from the app's one earnings
  source (Tradier's corporate calendar through the symbol-info cache, `chart_earnings`: 12 hours on disk, stale ones
  refreshed in one batched background read, so `loading` makes the desk read again shortly); the desk reads it again
  every half hour. The chart read carries `events`: the next and last earnings as chips on the date axis (one past the
  right edge pins there with →; on 1D a report within ten sessions is kept in view), the next one also in the line above
  the chart ("Earnings Thu · ±5.2% implied"), and on hover the date, whether it is confirmed, "Time of day not
  published" and, when the option chain is already in memory today, the at-the-money straddle of the first expiry after
  the report (`options_implied`; never a read of its own). SPY, QQQ and IWM (the market chart is QQQ) show the macro
  calendar's FOMC, CPI and jobs days, faint; no other chart does. The Chain tab marks **ER** on each expiry that lives
  through the next report (on or after its date), with one line naming the report; its read carries `earnings` and each
  expiry's `earnings` flag, from the same cache (`desk_events.next_report`).
- **Centre.** The chart never leaves (since 2026-11-16): it sits on top of the centre, and the selected ticker's tools
  dock under it, one tab at a time in the order he works: **Position** (the Position panel, § Where a held option
  stands, with the tiles and Timeline below), **Chain** (see [Chain](#chain)), **Ticket** (see [Ticket](#ticket); a
  roll's ticket too), **Notes** (every note on the selected position's trade, newest last, and a line to add one,
  § Notes on a trade; a paper position's one note) and **Check a call** (§ Check a call). The dock opens on Position
  when he holds the ticker (real or paper), else on the Chain (a ticker set to Not following stays on Position, so
  nothing reads its chain unasked; so does a Chain he folded away); picking a book or Watching row puts it back on that
  default. Put on ticket from a contract picked in the Chain, the Position panel's Trim / Close / Roll / Close at target and a copilot ticket card switch
  the dock to Ticket without touching the chart. Selecting an unheld ticker so reads its chain at the Chain's own
  cadence without a tap; the chart and the Chain share the desk's ticker and walls reads, so nothing is read twice. From 1024 px the chart keeps a share of the centre's height (62% to
  start; the thin **splitter** on the dock's top edge drags between 40% and 80%, or the arrow keys on it, kept for this
  browser) and only the dock's content scrolls; from 768 px the dock's content scrolls in its own box under the
  chart; a phone runs the chart, then the dock's tabs and content, one after the other. **Grid** (below) is a button at
  the dock's right, not a tab: it opens over the whole centre with **Back to chart** (or C). The keys keep their
  meaning: C the chart (closing the Grid), O / T / L open Chain / Ticket / Check a call in the dock, G the Grid
  (Position and Notes have no key; ⌘K and the copilot's show reach them as places). On a phone a Ticket opened from anywhere scrolls the dock into view. A dock tab folded away (§ How I use the desk) waits in the dock's More. The Feed is
  not in the centre (since 2026-11-13): it sits beside the copilot. Chart: the selected ticker (the book's pick, else the copilot's, else the first followed
  position; none is QQQ, the market) as an interactive chart with the plan's entry and invalidation lines, the owner's
  fills, today's pings and Radar hits and a time stop still ahead, on 2m, 15m or 1D, with studies (VWAP, EMAs, SMAs,
  volume), his Charts levels and drawings (with a pencil to draw), the symbol's alerts and a level menu to act from
  the chart. Above the candles sits **one header row** (`components/copilot/DeskChartHead.tsx`, since 2026-11-16): the ticker, its last
  price and today's change (the figure alone; its basis is its hover), the held contract (from 1536 px only: the book
  row and the Position panel name it), the Stock / Contract
  switch when it applies, the timeframes, then **Studies · N** (a menu of the study toggles), the bell (the symbol's
  alerts, with the count), the pencil, **⋯** (More: **Replay a past day**, **Tape** (below), **Research <ticker>** (the symbol research drawer: Charts' Overview, News, Events, Forecast, Financials, Short and You tabs for the chart's ticker, the same `SymbolInfo` panel and reads; closed by default and mounted only when opened, so no research read before then; Escape closes it; a full-height sheet on a phone; also ⌘K's "Research NBIS"; `DeskResearch.tsx`), **Open in Charts →**,
  **Reset**) and **ⓘ**. The ticker and its price never shrink and never paint over the timeframes (they did on
  2026-11-16); `copilot-desk-calm.spec.ts` checks it at 1440 and 1280 px. The **ⓘ** holds what used to be the quiet
  lines under the header: the plan's lines (or "no plan lines saved"), a Scanner row's guides, a time stop, the next
  report, the change's basis, the reading's facts and their as-of; then the chart's key (unless it is in view) and the
  library's attribution (TradingView's link and notice, which the licence asks for on the page; the logo over the
  candles is off). The default view is the candles. On a phone the ticker and its price sit over the
  controls and the studies and the pencil wait in More, so with a held
  position selected the first candle starts inside the first screen (the selected book row above it drops its
  standing words, track and sparkline on that view; its P&L, tags, notes and Close / Roll buttons stay, and the full
  standing follows the chart).
  The candles are 280–420 px tall on a phone, 420 px on a tablet, and on a wide screen the chart's share of the
  centre over the dock (at least 200 px; about 330 px at 1440×900 under the sandbox's banner). A piece folded away on the desk (§ How I use the desk: chart studies, Tape, Replay)
  waits in More as a folded entry: one tap shows it for now, **Keep showing** unfolds it. The dock's Position tab holds a held option's standing (§ Where a held option
  stands) and, for a held position, two tiles the book row does not carry: vs SPY today (the stock's change today less SPY's, from the sparks
  read) and Held (its P&L, distance to the stop and expiry are the row's, beside it); and **Timeline ▾** folded under it. The sparks read takes at most 12 symbols (the centre's first), plus up to 30 watched names (Watching, above), and
  answers a repeat within 30 seconds from memory, so several open desks cost one chart-feed read a minute. The chart is
  its own small component on the library `/charts` uses (lightweight-charts), not the workspace's `PriceChart`: that
  chart is bound to the workspace's live feed, crosshair links, command bus and clock stores, so the desk draws from
  its own read instead of embedding it.
- **Tape** (`components/copilot/DeskTape.tsx`, owner only): **Tape** in the chart header's More opens the selected stock
  or ETF's Level 2 and time & sales above the chart, from the same manual moomoo session Charts' Level 2 uses
  (`useDepthSession`, `/api/level2-lab/session`; [Level 2 manual connection](level2-manual-connection.md#desk-tape)).
  Closed by default; open or closed is remembered on this device (`desk.tape.v1`). It streams only while open and the
  page shows: closing it, picking another symbol or hiding the tab ends the session (a reopen right after waits a few
  seconds for the bridge to finish closing the old one, then starts). One symbol streams at a time across the app: when
  another session holds the bridge (Charts, perhaps in another tab) it says so with **Try again** and never stops that
  one. Shown: the ARCA-labelled book's best bid and ask with size and the spread in cents and percent, five levels a
  side, and the newest 30 prints (price, size, time ET) kept from the last 200 in memory. A print is green "at ask" or
  red "at bid" only when it was at or through the ask or bid of the last book received before it (within a second;
  never a later book; the bridge sends only the newest book each quarter second); otherwise plain (the provider's direction flag is not used: it is not documented as the aggressor side). A print at
  least 10× the session's median print (after 20 prints) is bold. An index (SPX, NDX, VIX…) or an option says the tape
  covers US stocks and ETFs and starts nothing; on a held option it is the underlying's stock tape, and says so. A phone
  shows the spread line and the newest 8 prints, no book. No pings, nothing saved, no Tradier or Robinhood read.
- **Grid** (`components/copilot/DeskGrid.tsx`, `lib/deskGrid.ts`, `GET /copilot/desk/grid`, `app/engine/desk_grid.py`):
  4, 6 or 9 small charts at once (his choice; size, 1m/5m and pins kept in this browser's local storage,
  `desk.grid.v1`). Slots fill with the followed held positions (the book's order), then the Watching list in its order;
  a pinned name keeps its slot (pin or unpin on the tile, or **⋯** to put any ticker there); a ticker set to Not
  following never fills a slot, pinned or not, and the route drops it too. Each tile: ticker, last price and day change
  (the shared ticker, else the sparks read), the earnings tag, and today's candles (pre-market to now, extended ones
  faded) after the previous session's last 30 minutes (grey), with today's RTH VWAP and the symbol's armed plan and alert
  levels within 4% as thin lines, and his Charts levels and drawings one pixel wide (no notes, no price tags; read
  from the shared chart settings, `GET /charts/settings`, when the Grid opens and when the browser tab shows again;
  nothing is saved from a tile). No studies, zoom or crosshair: a click opens the name on the chart in place (the Grid
  closes), as its book or Watching row would. One read for every tile when the names or timeframe change, then at most once a minute
  while the Grid shows, the session is on and the browser tab is visible; between reads the ticker moves each tile's
  last candle and starts the next. Bars older than 150 s on a live day (their re-read failed or waited for the feed's
  budget) show greyed with their read time ("bars 10:50 AM") and the ticker does not extend them; a finished session's
  minutes count as the day only when read after its last window ended (20:00; 17:00 after a 13:00 close), else they show
  greyed with their time too, and the Grid looks again every 15 minutes outside the session so
  it moves to the next one. A name the server leaves out (Not following with no row here) leaves its slot. Server order for a symbol's minutes: the grid's own 55-second cache (a timeframe
  switch or a second desk costs nothing), a chart's cached minutes under a minute old, one batched Alpaca read for the
  rest (SIP, ten-minute back-off on refusal), then the chart feed's low-priority read per symbol only while the feed has
  made fewer than 30 of its 60 calls in the minute. The previous session's tail comes from stored sessions on disk, else
  rides the Alpaca read; it never gets a Tradier call. With a 9-tile grid open: one Alpaca call a minute and no Tradier
  call when Alpaca serves; at most nine low-priority Tradier calls a minute (two at once, shared with the Chart tab's
  own request) when it does not.
- **Feed** (`components/copilot/DeskFeed.tsx`, `GET /copilot/desk/feed`, `app/engine/desk_feed.py`): one stream of what
  the app already knows today, so there is a reason to open the desk that is not a ping. It sits beside the copilot
  (the **Feed** tab of the right side from 1180 px, a drawer from the top bar's Feed button from 768 px, a phone's
  third view), never over the chart, and keeps its pick while he stays on the desk. Its tab carries a grey count of
  his own items (Mine) new since the Feed was last opened in this browser; Ideas and Market never add to it. Each item is one row: its source (**Alert**, **Plan**,
  **Radar**, **Radar setup**, **News**, **Calendar**, **Copilot note**, **TradingView**), its time, its symbol and one or two plain
  sentences. Sources: the phone pings judged today, sent or held (position alerts; plan pings for an entry or
  invalidation reached and a time stop; the position companion's updates as Copilot notes), plan time stops still ahead
  and a plan level that fired without a ping, today's Radar events and setup cards (a card shows its level, contract
  and his record as the desk's Radar card does, and stands for its event), headlines since the previous close naming a
  symbol he holds or has a live plan on (catalysts first, two per symbol) and up to three market-wide ones (Fed, CPI,
  yields...), this week's earnings for those symbols (the earnings cache only) and FOMC, CPI and jobs reports today
  through Sunday, the morning brief's saved lines as Copilot notes, and his own **TradingView** alerts that reached the
  webhook today (stored rows only, at most 12: what fired as "ORB break long · 5m at 94.12", its time and how long ago;
  always under Mine and counted as new, with Ask, **Show on chart** (the ticker on the desk chart, where its
  marker sits) and **On Signals** (the stored alert); no sound, no pop-up). A day with none yet ends Mine with one grey
  line, "No TradingView alerts today. Last one Thu 15:42." (the newest stored alert on a ticker he follows; nothing if
  there has never been one), so a quiet webhook reads as quiet. The sandbox (`COPILOT_EVIDENCE=fixture`) shows two
  invented alerts instead of stored ones. Nothing calls a model. Order: items on his book,
  plans and day first, then the rest, each newest first, then **Coming up**, soonest first; at most 40 rows (8 ahead),
  with the total. **A row's actions** (since 2026-11-27): one first step stays in view, Show on chart for a row about a
  ticker (else its source: Read at the publisher, Radar's Open). Plan it and Paper it are only offered in Paper mode; Ask the
  copilot, Open in Charts, the source's links and On Signals are quiet links that show on the row's hover or keyboard
  focus with a mouse, or inside the ticker's story on touch (tickerless stories keep their source directly available)
  (`DeskFeed.tsx` `FeedRow`). A Radar row had six boxed buttons; the
  Feed read as a toolbar. A ticker set to not followed is left out of every source, including a headline, Radar event or
  brief line that names it among others (if that setting cannot be read, only the macro calendar shows). Each source fails on its own and is left out quietly. Four groups
  (since 2026-11-13; they replaced Mine / Market / Mine + Market / Unusual options / Scanner / Chatter side by side):
  **Mine** (the default: his book, plans and day); **Ideas**, what he could act on that is not his yet, with a small
  second row: **Radar** (the default: every Radar event and setup card), **Scanner** (only while the setup scanner is
  on, § Scanner on the desk) and **Unusual options** (§ Unusual options); **Market**, the rest (headlines and the
  calendar), with a second row **News & calendar** · **Chatter** only while a chatter source has rows; and **All**
  (Mine, Radar and Market's news together; never the Scanner, Unusual or Chatter lists). The Feed opens on the group
  he picked last in this browser (`localStorage` `desk.feed.group.v1`), Mine the first time; a ping's link that opens
  Ideas is not kept as his pick, nor is the Radar shortcut (**I**, ⌘K › Radar), which opens the Feed on Ideas › Radar.
  While another group is up, **Ideas** carries a grey count of the Radar rows in the Feed (none when there are none). Tapping a symbol shows only its story, with **All items** back. Actions: **Ask the copilot** puts the item, quoted, in the box unsent, in the item's plan thread,
  else the symbol's open conversation, else the symbol's desk view (an item with no symbol: today's conversation; a
  phone opens the sheet); **Open in Charts**; **Read at <publisher> ↗** for a headline (a new tab); **Open** for a
  Radar event or the brief; and **Plan it** only on a Radar setup card (it opens the desk's Radar card, whose Plan it
  is the setup's own) and on his own position or plan items, alerts and plan events (its plan thread, else the plan
  form); never on news, calendar, Radar events or a Copilot note. Headline text is
  third-party data shown with its publisher and time, never read as an instruction and never given Plan it. What
  matters right now? and Review my week are in ⌘K and the thread list, not repeated under the feed. The route reads the journal for his symbols (no
  quote read) and makes at most two news-provider reads (one batched for his symbols, one for the broad tape), each
  cached 120 seconds, plus the earnings cache, which refreshes stale symbols in the background; the screen reads it
  once a minute. **Chatter** (r/wallstreetbets buzz and NYT headlines, [§ Chatter](#chatter)), under Market, appears
  only while a chatter source is on and has rows; chatter rows never show under the other picks or a symbol's
  story and never count toward the tab's new number; what a chatter source did not deliver is said only under it.
- **Right: the copilot**, always open from 1180 px: today's Main chat or the open thread (its header, decision bar,
  close pass or checklist on top), scoped to its ticker, with **Why is it moving?**, **What changed since I looked?**
  and **What does my plan say?** first above the box (one turn each in that conversation; then at most two of the
  thread's own next steps), led by **Cut or hold?** on a ticker he holds. A new answer taller than the screen stops with its
  first line at the top, so the verdict is read first; his own scroll always wins, and only at the end does the view
  follow new text. "Draft · Answer may change" sits with the message box until the answer is done, and that box
  shrinks back once a question is sent (since 2026-12-29; it used to scroll to the end). Answers keep the verdict-first format: the verdict set off with a rule, the Thesis ·
  Timing · Contract read as three tiles, the body, **Against** and **Changes if** labelled; what is sent to or stored
  from the model is unchanged.

**Time of day.** The day's block (under Watching) follows the New York clock, one block each: before 9:30 on a weekday it is the
**Morning brief** (`MorningBrief.tsx`, cut to three lines with **Read the whole brief** a tap away; nothing before it
is written); after the close it is the **day report** (below), with a quiet **Watch today** link under it once Watch your
day kept today's replay; otherwise **Since you looked**: what changed since the
owner last left the desk in this browser (`localStorage` `desk.looked.v2`, by position, saved when the page is hidden
or left), four lines at most: the biggest open-P&L changes since then ("NBIS 11/14/26 105C −$235": the change, since
the row has the P&L now; a move under $25 and 10% left out), positions opened or closed since, and the fills, pings
and Radar events since (a ticker not followed counts in none). **Arm today's plans** is a ⌘K command and a step of the
Day button's checklist; **Close the day** is ⌘K, the Day button's checklist and, after the close, one quiet link under
the day report ("Close the day · 2 to review →"), never the strip. No mode shows
more than the session mode does.

**Day report** (`DayReport.tsx`), after the close on a weekday (16:00 New York, 13:00 on an early close): one compact card of up to four single lines, each
opening its rows on tap, in this order. The app scores everything itself; nothing asks him to rate a ping, a Radar hit
or a call. Facts and counts only (no line tells him to buy, sell or hold, and none says money was missed); a ticker
marked **Not following** is left out of every line; realized P&L is the top bar's, so the card does not repeat it; the
last line, **Open without a plan** (the laptop only; a phone leaves it and the Close the day link out), names the followed options with no invalidation or time stop (each opens on tap),
the one place the desk names them (the book shows no tag for it and the strip never asks); a line with nothing in
it is absent, and a day with nothing at all says so in one sentence ("Nothing to report today: …").

1. **Today**: how many entries were opened today and how many of them had a plan saved before the fill
   (`GET /copilot/desk/day-report`, `entries`, from the plan streak's per-entry state: planned, late, no plan). On tap,
   each entry with its time and which of those it was.
2. **How the pings did**, today's only (`GET /copilot/desk/pings?day_only=true`; without the parameter it still reads
   since the previous trading session): for each position alert, what its contracts fetched against selling at the alert
   (sold or expired for how much, still open, or not measured and why); for each alerted Radar stock hit or setup card,
   the stock's move against SPY the way Radar flagged it an hour on and at the close ("not measured" with why, as while
   its session is open) and a setup card's paper result. On tap, each ping, and **Last 30 days** unfolds the alert and
   Radar scorecards (the line, and so that button, shows only on a day with a ping). Example line: "4 alerts · selling at the alert would have been better on 2, worse on 1 · 2 Radar
   hits · 1 kept going".
3. **Calls checked, last 30 days, since you checked**: the running total leads ("14 · 5 up, 7 down, 2 not measured"),
   then today's. On tap, each call checked today with its verdict, whether he planned it, passed it or did neither, and
   the move since the moment he checked (below). A passed call is reported the same flat way as a planned one.

**Checked-call scoring** (`backend/app/engine/day_report.py`, `GET /copilot/desk/day-report`, `checks`). A call is scored from
the underlying's price **when he checked** (`call_check.underlying_price`), never the price in the Discord post, to the
underlying's regular-session close that New York day, and when the call named a contract and a quote of it was stored at
the check, from that quote's mid to the contract's mid at the close. **Up**, **down** or **flat** is the contract's move when
both its prices are known, otherwise the stock's (reversed for a put); a row prints the stock's and the contract's move
as numbers. **Not measured** (with why) when a price is missing: no ticker read, no price stored at the check, a check
from the fake backend, a check made after the close, or no closing price. The session's end is the market calendar's close (13:00 on an
early-close day), else 16:00, and a row says "reads up", "down" or "flat" so a put's reversal is never silent. Nothing is ever fetched for the card. The closing
price is the last regular-session minute of the completed session in the chart cache on disk
(`ping_images.stored_bars`) or, for today after 16:00, of the chart feed's cached minutes if they were read after the
close (`ChartFeed.peek_minutes`); the contract's close is the options feed's cached chain for that expiry, if it was read
after the close (`OptionsFeed.cached_contract`, today's chains only). A day's measured score is kept in memory per
check once final, so a past day is read from disk once; a score that is not measured is asked again each time. So a
call from an earlier day is measured only from the stock's stored session (a contract's close is not stored anywhere),
and a symbol whose session was never cached reads "not measured": more rows say so until the chart cache has the
symbols he checks. The 30-day total counts every check in the window, today's included. Radar's own quotes are not used
for a closing price.

**Phone (375 to 440 px).** A quick look at Robinhood, without opening it (since 2026-11-16; a view switch at the top
from 2026-11-13, one long page before). One view at a time, picked on **the desk's own tab bar** at the bottom, in the
app's tab bar's place on the desk only (every other page keeps the app's bar): **Positions** · **Chart** (named for the
selected ticker, "Market" with none) · **Chain** · **Orders** · **Ask**, then the app's **More** (Charts and Trades are
in its menu; Plan a trade is in the desk's top row). Each tab counts as its view's piece (`view.book`, `view.ticker`,
`view.chain`, `view.orders`, `view.ask`; § How I use the desk).
- **Positions** (it opens here): **the value block** first: REAL and the account (or "3 accounts") with the feed's
  time; the total value in large figures with today's change in dollars and percent under it, and the day's value
  line; Realized today whenever a trade closed (live or not); then one line of how the book is doing, counted from the book's own rows and tags: "12 open ·
  +$1,420 · 1 near stop · 2 orders working" (past stop, near stop, giving back, expires today and working orders, each
  only when there is one). A tap on the value opens each account as a row (its value and change today, options, cash,
  buying power, open P&L; numbers masked), under a hint ("Tap an account to show only its positions in the book"); a
  tap on an account narrows the book to it, as the account line does wider, with the book's "Showing … only · Show all".
  With the Robinhood feed off and nothing flagged the block would only repeat the book's heading, so it is left out
  (2026-12-07) and the book's heading shows the open P&L beside the count.
  Not live, the block says so in grey with its time ("Robinhood stale · from the journal · as of 10:40 AM") and shows
  no money, never a zero. Then the Needs-you strip, the book, Watching, the day's block and What's moving. Each book row
  adds the contract's price now and its move today under the contract ("$3.00 · today +$40"): the live tick of the
  contract, else Robinhood's mark at its read; today is Robinhood's move for that position (`book.day_change`, the
  account line's own formula, and unknown whenever its account's change today is) carried to the live price, or with
  the feed not live a share held since before today: its move from its tick. Unknown is "—", never zero. The top bar keeps the clock and
  SPY / QQQ / VIX on one line; Realized today, Open and the account line are the block's.
- **Chart**: the selected ticker's chart, then the dock's Position, Chain, Ticket, Notes and Check tabs and the Grid's
  icon (which fit the width), with a held position's own book row above the chart (its P&L and its standing line), so
  closing is row, then Close or Close at target. A Chain the Chain tab opened goes back to the dock's default.
- **Chain**: the same ticker's view on its Chain, with a row of ticker chips over it (the book's tickers, then the
  watched names; none set to Not following) and the chart and the dock's tab row out of the way: the held ticker's
  chain is one tap, another ticker's two. A contract's Put on ticket (or anything else that moves the dock) goes to the
  Chart view with the tab it opened.
- **Orders**: Robinhood's working orders first, then today's fills, each with its contract, from the book's own lines.
  Read only: no button places, changes or cancels an order. Not live, it says so.
- **Ask**: the copilot, as a full-screen sheet (its name says "about NBIS" when a picked position differs); **Desk**
  closes it. The open sheet covers the bar, which keeps only More under it. There is no round Ask button on a phone
  any more (it covered the Grid's icon). In Replay the bar keeps only More; Replay's own Leave returns to the desk.
- **Feed** is a chip at the start of the top row, which stays at the top of the screen with the health dot, Day,
  Threads, Jump to or ask… and Plan a trade: one tap from every view (pings land there with `?feed=`), its grey count never
  cut short, rather than two taps under More.

On any view but Positions the Positions tab carries an amber count of what needs him. A link that names a ticker (a
ping's `?symbol=`) opens on the Chart view, under the copilot's sheet; `?feed=` on the Feed; `?ticket=` on the Chart
view's Ticket; `?close=1` starts the close pass. A book or Watching row, a What's moving tile, a Feed row's chart and
a closing ticket go to the Chart view. Positions starts at the page's top; the other views start right under the top
row. The chart sets its default view again when it is first laid out (it had no width while another view showed).
What loads first (since 2026-11-30): the book's code. The chart is drawn only once the Chart or Chain view shows, but its
code (and the contract chart's) is fetched in the background a second after the book reads, so the first tap on a
position waits only for its chart's read. Practice, the scorecard and rules, Replay, the research and log drawers'
contents, Check a call, This week, earlier days and the day checklists load after the book or when opened
(`next/dynamic`), on every width.
Installed on the home screen it runs full screen: the desk's top clears the notch and the status bar, and the sheet's
message box clears the home indicator (`env(safe-area-inset-*)`). Behind the closed sheet the copilot never scrolls the
page: tapping a position keeps its chart in view while the copilot opens its conversation. Open, the sheet follows a
streaming answer and keeps the message box in view above the keyboard. A deep link or a saved thread opens on the
sheet; the bare address opens on Positions. Controls are at least 44 px tall on a phone; the row of canned questions
and the Chain's chips scroll inside themselves, never the page. From 768 to 1179 px the book and the centre sit side
by side, the copilot is a sheet on the right opened by the round Ask button, and the Feed a drawer there (the top
bar's Feed button; Escape or its Desk button closes it). The thread list is a drawer at every width (over the whole
screen on a phone). Browser proof: `frontend/e2e/copilot-desk-phone.spec.ts` (375, 393 and 440 px) and
`frontend/e2e/copilot-desk-phone-tabs.spec.ts` (the value block, rows, each tab, the chips, Orders, other pages' bars).

**Not following.** A ticker the owner does not follow (an old position no longer watched)
is hidden in one tap from its book row (the eye) or its thread header (**Not following**), and back with **Show again**
in the same places. It is saved as a `follow` day-journal entry ("Not following" or "Following"; the newest wins, on
every device; `day_journal.not_following`), separate from the horizon, so a long hold stays a long hold for Review my
week. A hidden ticker's rows carry `hidden` in `GET /copilot/desk/threads`: it leaves the book and the thread
list's groups for one collapsed "N not followed ▾" line at the bottom of each, every row with Show again; it is never
in the strip, "needs you" or the Threads count; it asks no close-of-day question and is not in Close
the day or the evening review. Its thread still opens normally. The setting belongs to the ticker, not one position:
a new position in a hidden ticker starts hidden too, until Show again. It leaves no mark on the market chart and is not
counted in Since you looked. Since 2026-11-11 it is also quiet off the desk:
its phone pings are held (§ Phone ping policy, **Not followed**), the position companion spends no model turn on it
(§ Position companion), the copilot's owner context, the morning brief and the week review name it once instead of
showing it, and the book's collapsed line reads "N not followed · quiet on your phone too ▾". Its held pings show in
Today's **Held back** list as "Not followed". The top bar's Open and "At risk now" (the money actually at risk) still
include it. The top bar's **Now**
comes back to today's Main chat; `?view=briefing` (the old Briefing address) and the evening review's `?close=1` land on
the cockpit too.

Main chat is the same saved conversation on desktop and phone. Unsent words belong to their browser tab. Returning to a saved link keeps its original
conversation, including after midnight. The heading names the day ("Main chat · Wed, Nov 4"; a busy day's next
part adds "(continued)"). The Rate yesterday card that used to open Main chat was removed on 2026-11-10 (the owner
did not rate from memory at the end of the day; the day report's How the pings did shows what followed instead). Its read,
`GET /copilot/desk/to-rate`, still answers but nothing on the desk calls it.
The morning brief card's **Ask about it →** puts the brief in today's Main chat's message box as context, unsent, so
questions about it stay in the day's conversation. Above the brief before the open, a **Futures** line shows ES and NQ
against the prior session's close (the level on hover), with the oldest quote's time and its source. No connected
provider carries futures, so `app/engine/futures_line.py` reads Yahoo's free front-month quotes (`ES=F`, `NQ=F`)
through `yfinance`, delayed about ten minutes: display only, read only in the pre-market, kept a minute, five minutes
after a failure. `GET /copilot/desk/session` returns it as `futures` (null otherwise); the status line's market words
add it before the open. **Previous days** (beside the Main chat heading) opens earlier days that have at least one exchange; a day the Desk was
only opened on is not listed. A busy day's full
segment stays in history when opening Main starts its next part. Opening, switching or browsing history
uses no model turn or automatic research job. Concurrent answers append separately, each beside its own question. A proposed trade plan opens in its own ticker thread for review and confirmation so it has a distinct place in Plans and its alerts link back to it. A blank conversation of its own is **New** (`?view=new`). In Main chat a proposed plan's
button also gives its levels in one line (side, entry, invalidation, time stop). Existing symbol, plan, chart and evening-review links still open their own workflows.


The cockpit's panes in detail:

- **Threads** (the drawer): the thread list (above), opened from the top bar or with `[`, closed with ✕ or Escape. A
  row or a pinned question opens or asks in the copilot through the panel's `desk` hand-off; beside the copilot the
  drawer stays open, over a phone's whole screen it gives way. **This week** sits folded at its foot (`ThisWeek.tsx`,
  below).
- **Conversation** (the copilot column): the page variant of `CopilotPanel.tsx` in `desk` mode. Its
  message box stays in reach while the conversation scrolls. One quiet line
  shows only what is unusual: the simulated model, simulated or replay data, the day's API spend once past half the
  budget, a missing key (read-only live data, the usual case, needs no label). The engineering detail (the model's
  name, the backend and model pickers, "follow-ups on Haiku 5.5") folds behind a small **Model ▸** at the line's start,
  closed on each load (nothing to open with the simulated model, which is a warning and always shows). It ends with **New** and a **…** menu (the
  thread's one-line conclusion or lesson, Save, Close thread / Reopen, and
  Mark plan done on a plan's thread; see Plans end below) at its end. There is no Recent row (the thread list does that) and no Symbol box:
  the message box carries a scope chip, "About NBIS ×", where × asks across
  everything and "add a symbol" scopes it again. Above the box, the three
  asks (above), then at most two of the thread's next steps: **Size it** (a plan card
  in the thread; fills the box unsent, the owner adds the dollars at risk), **More** (the full reasoning; one turn),
  **Look at my chart** (sends the centre's picture of today with the plan's lines; one turn) and **Close with a
  lesson** (opens the menu on the conclusion; the … menu always has it). Below
  768 px the box takes the full width; attach and read-aloud wait behind
  **+** (the speaker stays out while it reads, so its Stop is in reach),
  and the mic is the main round button (48 px) beside Send, above the tab
  bar. Each answer leads with its verdict and headline (see How the
  copilot reasons) and folds what it read into one **Sources · N** line that
  still names anything unavailable, stale, partial, simulated or a replay
  ("Sources · 4 · 1 unavailable · simulated"); opening it lists each source
  and the turn's model, timings and cost. The panel beside Charts and Radar
  keeps its own header and composer, with the same answers and Sources line.
  A waiting plan names the price alerts still armed and shows hit levels and a pending time stop separately.
  With a pending time stop alone the header says “No active price alerts”. The reminder does not guarantee delivery.
  Above the conversation, the
  open thread's header (`ThreadHead.tsx`): a status chip (In position,
  active entry or invalidation alerts, Draft · not armed, Not planned), the Horizon menu for a position or
  a plan (see Horizon below), one meta line (an option's strike,
  expiry and days left, or a stock's days held), the symbol, the thesis on
  one truncated line (full text on hover) and the price. An option shows its
  own mark (a share's premium; the journal keeps a contract's) and P&L %,
  with "NBIS 87.74 · underlying" beneath, so the underlying's price is never
  read as the option's; a stock shows its last price, P&L % and average cost.
  Under it, the plan ladder (`PlanLadder.tsx`): one scale from the
  invalidation through the entry to 1R and 2R past it (R is the
  entry-to-invalidation distance; these only measure, they are not exits; a
  plan's own optional target is listed in Details with its R multiple), the live price, "3.1% above invalidation", the current R multiple,
  one quiet line with the time stop or expiry, and the rest (alert conditions,
  1R in dollars, entry premium, size, open P&L) behind Details. For an option
  the levels are the underlying's, said in its title. `compact` draws it as
  one line ("3.1% above invalidation", invalidation · bar · 2R, the R multiple,
  with a time stop on its own line when the plan has one), `dimmed` for a plan
  not armed yet. The thread opens on that one line so the conversation stays in
  view; **Full plan** unfolds it and **Fold plan** folds it, remembered in this
  browser.
  Both read `GET /copilot/plans` (the plan is the row for the open
  investigation) and `GET /copilot/plans/positions` (the open position in its
  symbol, matched by the plan's invalidation; none for an armed plan not yet
  entered), once a minute; a thread with no plan shows only the header.
- **Centre** (above): the chart (`components/copilot/DeskChart.tsx`, its header row `components/copilot/DeskChartHead.tsx`) and its folded timeline
  (`components/copilot/Inspector.tsx`), reads in
  `backend/app/engine/desk_context.py`. A ticker with no saved conversation (a position or plan from the book or the
  thread list, a `?symbol=` link, a Radar hit) reads them by the symbol at once, as `symbol:<SYMBOL>` on the same
  routes: its plan's lines when it has one (in a position first, else armed), else the fills of its open trade; a
  position whose plan has a conversation, or the open conversation's own ticker, reads by that conversation. The
  timeline reads only when unfolded, and again when something is confirmed in the conversation; nothing here arms or
  sends.
  - **Chart** (`GET /copilot/desk/{id}/chart?timeframe=`, `desk_context.chart`): the symbol's candles as data, drawn
    in the browser with lightweight-charts. Timeframes **2m** (the default: today's minutes from 04:00 to now, from the
    same cached chart-feed read as a ping picture, as 2-minute candles on the even minute; pre-market and after-hours
    candles are shaded), **15m** (regular-session 15-minute bars of today and the two completed sessions before it,
    those from the chart history: disk, or fetched once and stored) and **1D** (the last two years of the chart feed's
    daily bars; it opens on the newest four months and scrolls back). The intraday charts scroll back too: the read carries the stored
    sessions before the first candle it opens on (**2m** three, **15m** twenty; from disk only, `first` marks where the
    chart opens), with the averages run through them; VWAP and RVol are drawn for today only. The buttons keep their choice for the tab's session (`desk.chart.timeframe.v1`), across positions
    and tab switches. On every timeframe: the plan's **entry** and **invalidation** as labelled dashed lines (named in
    the row above the chart too; a line more than 10% from the last price does not stretch the price scale and says
    "(off the chart)"; "no plan lines saved" without a plan); the owner's **fills** in the symbol since the first
    candle shown (amber arrows, up for a buy and down for a sell; at the fill's price for shares, at the underlying's
    recorded price for an option, else on the candle; a mark with no candle of its own, such as an extended-hours
    fill on the 15m candles, sits on the nearest one; Webull left out; at most 40); today's **phone pings** sent on
    the symbol (light grey circles, the session strip's ping reader), **Radar hits** (blue squares, the Radar store
    read-only, none when it is off) and his **TradingView alerts** today on the symbol (pink circles, stored rows only,
    what fired on hover; none on a ticker he does not follow); and on 2m and 15m a **time stop** still ahead as a dashed vertical line at its
    time past the last candle, labelled, with room kept for it on the right. Hovering a mark (within 10 px, so a full
    day of 2m candles still answers) shows what it was and its New York time; the readout row shows the candle under
    the crosshair (time in New York, OHLC, pre-market or after hours). Drag or a horizontal swipe pans, the wheel or
    a pinch zooms, a vertical swipe on a phone still scrolls the page, and **Reset** returns to the whole range. A
    full 2m day fits a 375 px screen (candles down to half a pixel; zoom in for candles). The chart reads again each
    minute while bars can still change (`live`: a weekday 04:00 to 20:00 New York, the tab visible); no stream. A read
    is at most 600 candles and 60 marks and costs what the picture's does: one cached Tradier minute read (15 s
    cache, shared with ping pictures and Charts) for 2m and 15m, plus the two earlier sessions from disk for 15m; the
    day's daily history once per New York date and a 60 s tail read for 1D. No bars, a failed read or a read past 6
    seconds shows **No chart data** with the reason, never an empty box; a once-a-minute re-read that fails keeps the
    chart already shown. The picture route
    (`GET /copilot/desk/{id}/picture`, `chart_render`) stays for **Look at my chart** and the phone pings.
  - **Studies** (2026-11-12) ride in the same read as `studies`, one value or null per candle, computed on the server
    with the Charts workspace's own math (`chart_math.ema`, the EMA its `indicators` uses for any length, and
    `chart_math.sma`; the RTH VWAP from minute HLC3 and the RVol of C2.4, both as of each candle's last minute). 2m
    and 15m: **VWAP** (regular session only, restarting each day), **EMA 9** and **EMA 21**, **volume** in its own
    pane under the price with the session's RVol, and the **previous close** and today's **pre-market high and low**
    as faint dotted lines. 1D: **EMA 21**, **SMA 50**, **SMA 200** and volume with the day's volume against the 30
    days before it (none on today's candle before the close: part of a day against whole days would mislead). The averages are warmed on the candles before the first one shown, so they are right from it: 2m
    on the whole session before today, 15m on three regular sessions before its first, both from the chart history
    on disk only (never fetched for this; read once per process), 1D on the rest of the daily history the read
    already holds. Without stored sessions an average starts empty and fills in after its length (the workspace's
    convention), never a flat line from a made-up start; a study with no value (VWAP before the open, RVol before 20
    sessions are stored, SMA 200 on a young listing) draws nothing. The previous close is the official daily close
    from the daily series the chart feed already holds for today (any daily chart of the symbol read today), never a
    minute's last trade and never a new request; without it no line is drawn and the reading line falls back to the
    book's change today with its own as-of. Studies are thin, faded and outside the price scale's fit, in the
    workspace's colours (EMA 21 takes its EMA 20's, the SMAs its EMA 50's and 200's); the plan's lines are two
    pixels and stay the boldest thing after price. The header's **Studies · N** menu (on a phone, in More) has one
    toggle per study with its value; while the pointer is on the chart (the crosshair) the values there are also in the
    **read-out** over the chart's top-left corner, under the headline dots: the candle's time and OHLC (pre-market or
    after hours said), then each study shown with its value (without the pointer it is gone: the header has the price).
    A **PAPER fills shown** chip sits there whenever paper marks are
    drawn; since 2026-11-27 they are drawn on the PAPER desk only (the REAL desk had paper squares among his real
    fills). Off drawing, his Charts levels and drawings show only within 15% of the last price (`DeskDraw.tsx`
    `NEAR_REACH`): his live desk stacked six old levels and their notes far above the price. Drawing shows every one. It never takes the pointer, so values changing never move the chart. The choices are kept per timeframe in this browser
    (`desk.chart.studies.v1`, localStorage), all on at first. `backend/tests/test_desk_chart_studies.py` holds the
    values against the workspace's for the same candles (VWAP exactly; EMA 9 and 21 within half a cent from the first
    15m candle shown; EMA 21 and SMA 50/200 against `indicators.py`'s pandas forms). One difference with Charts:
    the workspace's today panel starts its EMAs at today's first candle, so its EMAs for the first hour or so of
    today differ from the desk's warmed ones; its completed sessions agree.
  - **The reading**: the newest price and its change in the header row beside the symbol; in the header's ⓘ,
    the change's basis (against the previous close, or the book's change today with its time when the read has
    no previous close), its distance from VWAP and from the plan's invalidation when there is one, and volume against
    usual for the time of day, with the as-of (and VWAP's and RVol's own time when they are the regular session's and
    the price is after hours). A part with nothing behind it is left out. The tiles below are unchanged (none repeats
    a figure the line shows).
  - **The legend** keys every kind of mark drawn: your fills, **P** paper and **M** the momentum
    paper book whenever they are drawn (any ticker), pings, Radar, TradingView. It sits under the chart only while
    paper or momentum marks are drawn or the desk is in Paper mode; otherwise it is the ⓘ's **Key**.
  - **Earnings and macro chips** on the date axis open their card on hover, a tap, or keyboard focus; a chip that keeps
    the focus after a click (or gets it back when the window does) does not reopen it, and a tap elsewhere closes it.
  - **An empty timeframe** says so in words over the chart ("No 2-minute candles yet today", "Market closed · no
    2-minute candles today" on a weekend, "No 15-minute candles") with the read's reason, and offers the next
    timeframe (**Show 15m: earlier sessions**, **Show 1D: the last few months**). It sits above the library's
    canvases, which stack at z-index 2. No date for the last session is claimed: the desk's read does not know
    holidays.
  - **Alerts and the level menu.** The symbol's other armed level alerts come with the read (`alerts`; the plan's own
    are its entry and invalidation lines) as thin dotted lines. The bell in the chart's header (with the count) opens
    their list (`DeskAlerts.tsx`, the same rows Charts' Alerts panel shows): **Move** arms one at a price he types
    (the existing `POST /charts/alerts/{id}/rearm`, which side judged from the last price) and **Remove** deletes a
    plain alert (`DELETE /charts/alerts/{id}`), each with **Undo**; a plan's alert shows without either. A tap
    on the price scale, a long-press (half a second, a finger held still) or a right-click on the candles opens a
    small menu at that price, with a dashed line at it while open: **Alert when price crosses here** (the existing
    `POST /charts/alerts`, crosses, regular hours, labelled "From the desk", which side from the last price; the
    confirmation names it and offers **Undo**), **Plan from here…** (entry trigger or invalidation, his choice: the
    plan form's deep link, the level in its unsent message and, for an invalidation, as the drawn plan the plan card
    compares with; nothing is saved), and **Ask the copilot about this level** (the copilot on the symbol, its own
    conversation when it has one, with the level, where price is against it and when in the question's context line,
    unsent). A short tap or a swipe opens nothing.
  - **Dragging a line** (`lib/deskLineDrag.ts`). The plan's entry, invalidation and target lines and his own alerts
    move by dragging them on the candles, as in TradingView: a mouse grabs one within a few pixels (the cursor turns to
    a resize arrow over it); a finger holds the line still for under half a second (a small buzz where the phone has
    one), then drags; a finger that moves first pans as before, and a hold lifted without moving opens the line's
    level menu. The press never reaches the chart, so it does not pan under the line. On the drop: an entry or stop is
    its alert armed again there (`POST /charts/alerts/{id}/rearm`, which side judged from the live price when fresh,
    else the chart's last), a target is the plan's saved target (`PUT /copilot/plans/{id}/target`, the thread from the
    read's `plan`), and an alert is armed again; each says so ("Stop moved to 412.50 · alert re-armed") with **Undo**,
    and the desk's panels read again. A long's stop dragged above the price (a short's below) would fire at once, so it
    is refused and the line goes back; Esc mid-drag puts it back unsaved. Another plan's alert, guides, walls, the
    reference lines and the option's cut line (on the Contract chart) do not drag: the cut line stays a fixed rule.
    Nothing drags while the pencil is on.
  - **Drawings.** His Charts levels and drawings (horizontal levels, rays, trend lines, zones, notes; hidden ones and
    hidden groups stay hidden) draw on the desk chart from the same shared chart settings (`useChartSettings`,
    `GET`/`PUT /charts/settings` with its revision merge), on Charts' drawing layer (`lib/drawings.ts`); placing,
    selecting and dragging are Charts' own gestures, shared in `lib/drawingGestures.ts`. Nothing to edit shows until
    the **pencil** in the header: a draw bar (`DeskDraw.tsx`) with **Line** (a Charts level), **Trend line** and
    **Zone**, **Delete** for the selected one, **Undo** and **Done**; Delete, Backspace and Cmd/Ctrl+Z (Shift to redo)
    work as in Charts, Esc drops the tool, then the selection, then the bar. On a phone the bar has the line and Delete
    only, and a deleted line's message offers Undo. What he draws, moves or deletes here is saved where Charts reads
    it, so each shows the other's. A right-click or long-press on a drawn line (pencil or not) opens the level menu at
    the line's price — a zone's edge nearest the price, a trend line's value at the last candle — with **Delete**
    added; its alert is tied to the line as Charts ties one (`source_kind` level or drawing, `source_id` the line's),
    so Charts' menu on that line lists it, and **Plan from here… → Invalidation** on a level, ray or zone sends
    Charts' "Plan this" message (`lib/drawPlan.ts`). A trend line's alert is a horizontal one at that price: it does
    not follow the slope. A trend line with an anchor off the candles shown (drawn on an earlier day) gets no line
    price: its menu works at the price pressed, since before the first candle the desk's axis counts clock time as
    candles and would make one up. A line held for its menu stops dragging (unsaved), as in Charts. The desk keeps the
    symbol and recent list this browser stored for Charts (`useChartSettings(…, { borrowed: true })`). Known gap: the desk's read carries no split record, so a drawing made before a split draws
    at its saved prices here (Charts moves it). Off the pencil, trend lines and rays draw one pixel wide and a little
    faded (`calmShapes`), so candles and the plan's lines lead; levels, zones and notes keep their look. **Your
    drawings** in Studies (offered when the symbol has any; one choice for every timeframe, kept in this browser) hides
    them without deleting; the pencil always shows every one to edit.
  - **Side chart and layout per ticker** (since 2026-11-30). From 1400 px wide the header's **Split** button (two
    columns) opens the same ticker on another timeframe beside the chart, about 3 : 2, so 2m and 15m (or 15m and 1D)
    sit side by side. It is a second `DeskChart` (`side`), mounted only while open, with its own read each minute: the
    plan's lines (price tags only, no names), fills, alerts, drawings, the level menu and line drags work there as on the
    main chart; the studies follow the main chart's choices; it has no header, key or list of its own (its timeframe
    sits in its corner). Picking the side's timeframe for the main chart swaps the two. The timeframe and the side
    chart are kept per ticker in this browser (`lib/deskChartLayout.ts`, `desk.chart.layouts.v1`, the 60 most recent):
    a ticker opens as he left it, and one with no layout keeps what shows. Narrower windows and phones have no Split
    and never mount the side chart. `copilot-desk-chart-layout.spec.ts`.
  - **Cost.** The studies add no provider request: 2m and 15m read today's minutes through the same cached feed read
    (with C2.4's RVol baseline from disk), the warm-up from disk (kept in memory once all its sessions are there), the
    previous close from memory; 1D takes today's minutes for the reading line only from the feed's cache (any age;
    the 2m or 15m chart, a ping picture or Charts read them), so it makes no request it did not make before, and
    without them the reading line shows the daily candle's price and date. Measured in the UX sandbox against Tradier (after hours, four symbols × three timeframes, each read
    first after a backend start and again straight after, origin/main and this change alternating, four runs each):
    2m, the desk's first paint, 103–106 ms before and 104–112 ms after cold, 10 and 12 ms warm (within Tradier's
    noise); 15m 13 and 18 ms; 1D 313–343 and 298–307 ms cold, 28 and 34 ms warm; the route's recorded p50
    (`GET /copilot/desk/timings`) 24–26 and 30–31 ms. A 2m read is 63 KB, was 50 KB. Not yet measured during market hours.
  - **Headlines on the chart** (2026-11-13; `GET /copilot/desk/{id}/news?timeframe=2m|15m`,
    `app/engine/desk_news.py`, `components/copilot/ChartNews.tsx`). The selected symbol's headlines sit as small
    markers along the top of the 2m and 15m charts, at the candle where each was published: a pre-market or after-hours
    headline on its own extended candle on 2m; one published between candles (the 15m chart's pre-market, a gap between
    sessions) on the next candle, "(before this candle)"; one since the previous regular close and before the first
    candle on the first. Headlines on candles under six minutes apart share one marker with their count (markers that
    overlap at the current zoom merge too). A marker is amber when one of its headlines came within five minutes of a
    big move: a candle, or the stretch of about five minutes ending at it, at least three times the day's median
    (regular candles, else the day's extended ones; at least ten candles) and at least 0.3% of price. A move with no
    headline gets no marker; no reason is ever invented. Hover, focus or tap opens the headlines (newest first) with
    publisher, New York time, session and a link out, the move above them when there was one; a tap pins it, Esc or ×
    closes. **Ask** puts the headline (quoted, shortened to fit), its time and the move into the copilot's context line
    on the symbol, unsent, as the level menu's Ask does. A **News** toggle in the Studies menu (default on, kept with the
    studies' choices) hides them and stops the read; none on 1D, the market chart, the Grid's tiles or a ticker he does
    not follow (and a headline naming one is left out, as in the Feed). Source: the Feed's own (Alpaca's news API,
    Benzinga's wire), one read per symbol covering seven days, kept 180 seconds and shared by both timeframes; candles
    from the chart feed's response cache and the stored sessions on disk only, so the route never asks for a bar.
    Chatter is not used. A refused read is "unavailable" (the toggle's tooltip says so), never "no news".
    `backend/tests/test_desk_news.py`, `frontend/e2e/copilot-desk-news.spec.ts`.
  - **Timeline ▾** (`/timeline`): one list, newest first, New York time on the
    right and a dot by kind: the investigation's alerts (armed, hit; a sent
    ping for one rides on its row, a held one shows with why), time stop (set,
    pinged, skipped with the reason; whether time-stop pings are off), revisit
    jobs, the fills of the trade
    linked to its plan, and for the symbol over 7 days its thesis-watch
    triggers, phone pings (sent or held back) and today's `decision` journal
    entries. A source that cannot be read is named under the list.
  The `/history` route (`copilot_review.level_history` at the plan's invalidation) still answers; the desk no longer
  shows it (a draft plan card carries "Your history at this level").

  With no ticker (no position, and Main chat or a conversation about no symbol) the centre charts QQQ on the same
  timeframes with the day's fills (any symbol, on their candle) and phone pings sent, from the reserved id
  (`GET /copilot/desk/market/chart`, fed by the session timeline's own fill and ping readers); no plan lines.
  When no book row is selected, the centre charts the ticker Main chat's latest answer is about (`lib/desk.ts`
  `answerSymbol`): the one in its verdict headline first ("Pass — IREN Dec-18 calls…"), then one named with a
  contract ("IREN 12/18 30C", "IREN Dec-18 calls"), then the one mentioned most among the owner's desk tickers and the
  market and sector funds such as SMH, and only then the first of those mentioned. An answer with no clear subject
  leaves the centre on the market. A selected book row always wins. The chart's default view keeps 30 px clear at
  both ends, so its first and last time labels draw whole.
- **This week** (`ThisWeek.tsx`, folded at the foot of the thread list's drawer): the copilot's week ("Copilot: Helped
  7 of 9 rated · 23 answers · first text 4.1 s median · $0.38", `GET /copilot/answer-scorecard?days=7`), the morning
  brief's (`GET /copilot/brief-scorecard?days=7`), then the two proofs as /proof reads them, read-only and
  never recomputed: "Alerts: <habit label> · based on 9 of 14 alerts
  answered" (`GET /analytics/exit-habits`, its feedback counts, or its trade
  sample when there are none) and "Radar: <label> · 6 hits rated"
  (`GET /radar/proof`, or its reason when there is no verdict), each saying
  "could not load" when its read fails; under them the Radar setup cards, one
  line per kind and direction from the same read's `setups` ("Dip turning up:
  6 cards · 2 planned · paper 3 of 4 green, +$210", all cards so far, or "No
  setup cards yet."), and Open Proof →; then the plan
  streak's record (`GET /charts/captures/streak`): a tile per
  entry this week in time order (+ planned before entry, − no plan or a plan
  saved late, · a suggested plan waiting to be linked), each titled like
  "NBIS 100C · Tue 10:31 · planned" and opening that trade's page, where its
  linked plan shows; then the counts, the streak and best, and what one more
  planned entry makes. The desk's day timeline (the old Context pane's day Timeline tab) is gone: the centre's
  Feed lists the day's pings and Radar.

**Link a fill where you are** (`components/copilot/FillLinkBar.tsx`). A row
whose open trade has a fill waiting for its plan carries `fill_to_link` (that
trade's id): the unplanned position the link ping would offer plans for, and
the armed plan its fill is suggested for (matched by symbol), so both open on
the same bar. At the top of that symbol's thread (the plan's conversation, or
the symbol alone) one compact bar reads "Bought NBIS 10/23/26 100C 10:05 ·
Link to plan "…" / No plan", with the plans the linker suggests: the link
ping's confirm page data (`GET /trades/{id}/plan-link`), each plan named by
its desk thread when a plan card saved it. **Link** calls the capture link
route (`POST /charts/captures/{id}/link`) at once, so every linking rule
holds, and offers **Undo** (the unlink route) for 8 seconds; then the list
reads again and the plan's thread top reads its position (header, ladder).
**No plan** writes nothing, as the confirm page's "Not this plan" does: the
fill stays unplanned in the plan streak and This week, and this browser
remembers the answer (`localStorage` `desk.no-plan.v1`) so the desk stops
asking. The thread list and the Needs-you strip count the fills
still waiting, one per trade ("2 fills to link"); pressing it opens the first,
and each Link or No plan opens the next. Proof: `tests/test_copilot_desk.py`,
`frontend/e2e/copilot-desk-fill-link.spec.ts`.

**Pings open on the decision.** A position alert's phone ping opens the
desk thread for that position (see Review a trade or position), so a tap
lands on the decision bar: on the plan's conversation when there is one, else
on the symbol alone, where the bar shows without a saved conversation.

**Alert scorecard** (`components/copilot/AlertScorecard.tsx`, under How the
pings did › Last 30 days in the day report; `GET /copilot/desk/scorecard`,
`app/engine/alert_scorecard.py`). For each position alert sent to the
phone in the last 30 days: what was decided after it (the first `decision`
journal entry for the symbol that New York day, before the position's next
alert; the journal keeps the symbol, not the position) and what its
contracts then fetched, against selling them at the alert's bid (its mark
when no bid was quoted). Entries at detection minus the recorded holding gives the quantity already sold,
including sales booked in the alert minute. The remaining FIFO exits use fill time and source key for ties.
A derived roll close consumes its own quantity and is excluded from both sides of the comparison.
A conflicting holding is unmeasured. Contracts that expired fetched nothing; a position still open is "still open"; a short position, an alert
with no price, or a trade that cannot be found is "not measured". One line
sums it ("You held 5: 3 better than selling at the alert, 1 worse, 1 still
open (net +$412)"): the counts are per alert, the net counts each position
once, from its first measured alert with that decision, because several
alerts on one position are measured on the same contracts. Each alert is
behind "Each alert". Alerts are prompts
to decide, not exit rules (the 2026-10-24 exit study), so their value shows
here, in what was decided after them. Read-only; it changes no alert or
threshold. Proof: `tests/test_alert_scorecard.py`,
`frontend/e2e/copilot-scorecard.spec.ts`.

**Radar hits open on a decision** (`components/copilot/RadarDecision.tsx`).
A stock Radar hit (its row in the Feed, or its ping) opens the desk on that hit: what
Radar saw (its kind, direction, first-seen time and summary, with Open in
Radar) and one choice. **Watching** or **Pass** logs a `decision` day-journal
entry for the symbol ("Watching. Radar vs SPY: …", "Passing. …") after the
decision bar's Undo window; **Plan it** logs "Planning. …" and opens a plan
conversation whose origin is the hit (`radar_event`), so a confirmed plan
carries it to Radar's Planned and Traded marks. Ask about it puts a question in
the message box, unsent. A hit from an earlier day offers only Plan it: a
decision counts on the hit's own New York day. Once logged it is one line, with
Plan it still offered after Watching. Advice only. Proof:
`frontend/e2e/copilot-radar-decision.spec.ts`.

A hit that has a [setup card](radar.md#setup-cards-off-by-default) shows the
card under the summary, worded as the phone ping words it
(`GET /copilot/desk/radar-setup?event=<id>`): the setup in words, "In near 61.20 · out below 59.85 (−2.2%)", how
far the latest recorded Radar price is from the level (today's session only),
the candidate contract or "No liquid contract found.", the owner's record line,
the paper record for the setup once there are enough, and this card's own paper
result. Its **Plan it** does what the ping's button does
(`POST /copilot/desk/radar-setup/{id}/plan`, the same claim and refusals: an earlier
session, a price through the level, a stale quote), stays on the card and
shows the reply, and wakes the alert monitor as the ping's tap does; once
planned the card says so and links **Open its thread →** instead of offering
Plan it again, and a refused card shows why. A plan made today also logs
"Planning. …" as above (if that entry fails to save, **Log planning** retries
it). A card from an earlier session is shown, but its Plan it opens a plan
conversation as for any older hit, since its level no longer applies. Ask
about it asks about the setup.

**Radar scorecard** (under the alert scorecard, from the same
`GET /copilot/desk/scorecard` read, its `radar` part;
`app/engine/radar_scorecard.py`). For each stock Radar hit of the last 30
days: what was decided (the first Watching, Passing or Planning `decision`
entry for the symbol on the hit's New York day, before the stock's next hit;
the journal keeps the symbol, not the hit), whether a plan names it and was
traded, and how far the stock then went against SPY in the direction Radar
flagged, an hour on and at the session's last pass (the outcome scorer's
`60m` and `close`, `scripts/radar_outcomes.py`). A hit whose pass or prices
are missing, or whose session is still open, says why it is not measured.
One line sums it ("You watched 4 (2 kept going, avg +0.8%)"), and each hit is
behind "Each hit". Group events name no one stock to decide on and stay on the
Radar page. While Radar is off the section is left out; an unreadable Radar
file reads unavailable and the alert scorecard stands. Read-only. Proof:
`tests/test_radar_scorecard.py`, `frontend/e2e/copilot-scorecard.spec.ts`.

**Answers for /proof** (`components/copilot/ProofAnswers.tsx`). The two answers
the [/proof page](product-roadmap.md#end-goal--october-22-2026) measures are
optional, offered only where the item itself is seen and never counted as
waiting (since 2026-11-10). A position's thread (a ping opens the desk on its
decision bar) lists the alerts sent today for its symbol under the decision
bar, each with Prompted a review, Already aware, Too late and Not useful and an
optional reason saved with the tap. They are one folded line until opened, and
no longer make a conversation open at its top. A Radar hit's thread puts Useful, Already
knew, Too late and Irrelevant in its own box under the hit's decision, not
inside it. The Telegram ping buttons stay too. Now, the thread list, Close the
day and the evening review never ask for them. An answer is a line with
Change. Saves go through the routes the trade page and the Radar feed use
(`PUT /trades/{trade_id}/phone-alerts/{id}/feedback`,
`POST /radar/events/{id}/feedback`), so /proof counts each one at once. The
thread's rows come from the session read's `to_answer` (below), which still
carries /proof's counts. Proof: `tests/test_copilot_desk_session.py`,
`frontend/e2e/copilot-proof-answers.spec.ts`.

**One main element per thread.** The thread's top reads header, then its
main element, then the conversation: while the decision bar (below) is
asking, it sits between the header and the plan ladder, and the ladder stays
one line, without Full plan; once a decision is logged, or when nothing needs
one, the ladder can be unfolded again. The bar reports whether it is asking
through `onActive`; `DeskThreadTop` places it (`hero`, `compact`).

**A saved conversation opens on its latest question.** When that question
would sit under the message box, the pane scrolls it to the top, under the
breadcrumb (pinned on a wide screen), and a short conversation stays where it
is. A decision still asking keeps the thread at its top instead
(`DeskHooks.holdTop`); an alert's optional rating does not. The reader's own scroll or
send stops this. The idle message box is one line, in a row with its tools; a
tap in it or any words in it open it to its full size, with the settings and the
read-only note (on a phone, Send too, and an "Across everything" scope).
Browser proof: `frontend/e2e/copilot-decision-bar.spec.ts`.

**Decision bar** (`components/copilot/DecisionBar.tsx`, between the thread
header and the plan ladder). While the market is open and the open thread's symbol has an
Act-now row on `GET /today` (give-back fired, invalidation near or hit,
expires today, time stop due), one bar says what fired and when ("Give-back
fired at 10:31."), what the plan says ("Your plan says hold while NBIS is
above 85.00. It is 3.1% above.", from the row's `invalidation`, `time_stop`
and `latest_alert`), and offers **Holding**, **Exiting** and **Ask why**. Ask
why puts a question in the message box unsent (the `fill` desk command).
Holding and Exiting save one day-journal entry of kind `decision` with the
symbol and a sentence such as "Holding. Give-back fired at 10:31; plan says
hold above 85.00 (3.1% above)." Entries are immutable, so the save waits 5
seconds behind "Logged holding · Undo" (leaving the thread inside the window
still saves); a double tap or retry reuses one `operation_id`. Afterwards the
bar is one quiet line ("You logged holding at 10:44. Next check: a close below
85.00."); a decision logged before a later phone alert, an invalidation hit
or a time stop coming due does not hide the bar. The hold side is read from
where the level sits (a long put's invalidation is above the price), not from
the lot's direction.
Advice only: Exiting places, sizes and sends nothing; its line says to close
the position in Robinhood, where the fill links to the plan on its own.
Logging what was decided after each alert is the data that shows whether
position alerts help.

**Horizon.** Every plan and open position has a horizon that sets how often
the desk checks in after the close: **Day trade** (every trading day),
**Swing** (only on a day something happened to it: a phone ping judged, sent
or held, a level alert fired, a fill, or the decision bar asked or was
answered) or **Long hold** (never day to day; `get_week_review` lists it under
`long_holds`, and Review my week gives each a line). It is kept per symbol as
a `horizon` day-journal entry (text `Day trade`, `Swing` or `Long hold`; the
newest wins, `day_journal.check_ins`), so no new store or route: the plan card
saves one at Confirm (its default from the time stop: due today is a day
trade, otherwise a swing; the owner can pick another on the card), and the
thread header's Horizon menu saves a new one. A symbol with none is a swing.
An invalidation hit still raises the decision bar during the session, whatever
the horizon.

**Close of day.** After the close on a weekday, 16:00 New York or 13:00 on a published early close (by `/today`'s `as_of`;
full holidays are not known here) the thread list's rows its
horizon asks about today carry `close` (`GET /copilot/desk/threads`): a
position asks "Review: did you follow the plan?" and an armed plan not yet in
a position asks "Added or not, and why?". A position with no plan instead asks
"Want a plan for this?" once (not for a long hold): **Plan it** opens planning
it and **Not now** keeps it quiet, both saved as a `plan_ask` day-journal
entry, so the answer holds across devices; an answer from before the position
opened does not count. The open thread's decision bar shows its row's
question instead of the bar. Answer opens a one-line input that saves a
`reflection` entry for the symbol; Skip hides it for the day in this browser.
The row's status line says the same in a muted amber, beside the first words
of the symbol's first `reflection` (or `plan_ask` answer) today: "Reviewed ·
<first words>" once one is saved, or "Skipped today".
**Close the day** (the quiet link under the day report, or the ⌘K
command) is a pass through them: it opens the first unreviewed thread in list
order on its question (a position with no conversation opens by its symbol,
`/copilot-lab?symbol=…`, and the pass carries on in this tab), and each answer
or Skip opens the next. Then, in the conversation pane (`ClosePass.tsx`), it
asks the fills waiting to link one at a time (the link bar). An answer or Skip
moves on, the ✕ ends the pass, and the last one ends it. Alert and Radar
ratings are never asked (since 2026-11-10), and a ticker not followed asks
nothing. With nothing left it puts the day's question in
the message box, unsent. Nothing is sent to the model, and the answers go
through the same routes as everywhere else. The day report's link counts all of it
("Close the day · 3 to review", less what was skipped), and the pass itself shows "N of M done": the close questions
(one per symbol) and the fills to link, a skip not counting as done.
`/copilot-lab?close=1` (the [evening review ping](#phone-ping-policy)'s link)
starts the same pass once the list and the session have read, after the close
only: the first unreviewed thread by its link, else the fills; with nothing
left, or read before the close, it opens the desk as usual.
Browser proof:
`frontend/e2e/copilot-decision-bar.spec.ts` and
`frontend/e2e/copilot-desk-keys.spec.ts`.

**Plans end.** A plan goes Draft → Armed → In position → Exited → Done.
It is **Exited** once its position is over: the trade linked to its capture
is closed, or, with no link, every trade in the symbol opened in the two
weeks after the plan is closed (`copilot_plans.exits`; Webull stays out). For a week after the exit
its thread list row leads Watching with "Did you follow the plan? One lesson?"
(`close.kind` `exit`, at any hour, so Close the day walks it too) and its
header chip says Exited. The decision bar asks it once: Answer saves the line
as a `reflection` entry, and the answer or Skip saves a `plan_done`
day-journal entry, so the plan is **Done** on every device and never asks
again. A week on, an unanswered review stops asking (a plan with an alert
still armed goes back to a quiet plan row). **Mark plan done** in the thread's
… menu (a plan's thread, not a held position's) ends a plan that was never
entered or was given up on the same way. If its entry or invalidation alert is
still armed it says so and asks first; Remove alerts and mark done removes
just those alerts through the alerts route (`DELETE /charts/alerts/{id}`, the
only way the route disarms one), Cancel changes nothing. The plan's capture,
its conversation and the journal stay. A Done plan (a `plan_done` entry for
its symbol at or after its newest part) leaves every group of the thread
list, and so does an owner conversation about the symbol not touched since;
closing the conversation puts it in the drawer's This week record. A
plan confirmed after that is a new plan.

**The last lesson comes back to the next plan.** A new plan on a symbol shows
that symbol's newest answered exit review as one quiet line, "Last NBIS exit
(Oct 21): didn't follow · “No, sold the give-back too early.”"
(`LastExitLine.tsx`): the date of that plan's last exit, what the answer opens
with (followed, partly followed or didn't follow; left out when it says
neither) and the owner's own words, cut at 200 characters. It sits under a
draft plan card (not a confirmed or dismissed one), read from
`GET /copilot/symbol/{symbol}`'s `last_exit`, and on each Arm today's plans
row, from the Plans read's `last_exit` on an armed plan.
`copilot_plans.last_exit_lessons` reads it as Review my week does
(`copilot_review.exit_reviews`'s pairing and helpers): of the symbol's exited
plans, newest exit first, the first whose `plan_done` says Exit reviewed, with
the `reflection` saved just before it. A skipped or unanswered review falls
back to the one before; a symbol with none shows nothing. Read-only, no model
call; a failed read leaves the line out (`last_exit` unavailable).

**Your record for this setup.** A draft option plan (calls or puts, not stock)
also shows how the owner's own closed option trades opened in the session's
first hour went in the same setup (`SetupRecordLines.tsx`), from the same
read's `setup` (`setup_record.for_symbol`), which the card asks for with
`?setup=true` so the Charts dock's polling never computes it:
- **Gap.** "Gap −2.4%. Your opening calls bought against a gap down of 1%+:
  12 trades, 67% won, +$1,240." Against, with or a gap under 1%, from today's
  gap.
- **Trend.** "NBIS is 3.1% below its 20-day average. Your opening calls bought
  below it: …"
- **Size.** Once Size it for me prices the plan, its sizing lines add "This
  plan: $1,384 of premium, 2.8× your usual $500", and the owner's record at
  that premium or more when it is in his largest quarter.

History is each trade's first entry fill and its market context
(`entry_gap_pct`, and the entry price against `entry_sma_20`). Today's gap and
20-day average are from the chart feed's daily bars, so before today's daily
bar there is no gap line. A cohort under 5 trades, or a size record under 20,
shows nothing; Webull is left out. These are lines of history, never a verdict.
Read-only, no model call; a failed read leaves the lines out (`setup`
unavailable). This is the app's half of the October 29, 2026 opening review;
the Check service's pre-trade check does not see it.

**The day in words** (`marketWords` in `SessionTape.tsx`, `dayMoneyWords` in `Cockpit.tsx`; off the top bar since the
calm pass): **Live** with the New York clock in the regular session, **Pre-market** with the clock, **Closed 16:00**
(the calendar's close) after it, or **Market closed**; SPY, QQQ and VIX's change. ⌘K's **Today** command says it with
Open and Realized today as its hint; the status line's hover says it too. The phase actions are ⌘K commands (Jump to or ask… on
a phone) and steps of the Day button's checklist (below): **Arm today's plans** and **Prep the day** before 9:30 on a
weekday, and **Close the day** after the close (also one quiet link under the day report), which walks each thread's close
question (see Close of day).

**The day's checklist** (since 2026-11-16; `DayChecklist.tsx`). The top bar's Day button (⌘K, **D**) follows the New
York clock and opens one checklist in the copilot column, where Arm today's plans and the close pass open (below 1180 px
it opens the copilot sheet). Before the open on a weekday it reads **Start the day**, amber until its list is opened
that day in this browser (`localStorage` `desk.day.started.v1`); after the close **Close the day · N to review**, N being
the close pass's count (close questions and fills still to answer), amber while N is above 0; in the session and at
weekends a quiet **Day** that opens Start the day's list. Each step is one line with its state and opens the piece that
already does it; every piece also stays where it lives, so this is a second, shorter way to each:
- *Start the day*: 1 the morning brief ("written 08:30 ET", opening `MorningBrief` in place, or "not written yet");
  2 Arm today's plans ("2 plans armed", opening its checklist, whose Close comes back to the list); 3 this week's goals
  (the goals line with its editor); 4 Prep the day (its question in the box, unsent).
- *Close the day*: 1 your day (the day read at the top of Now: the list gives way to it); 2 to review ("2 to review",
  starting the close pass); 3 paper next to real (the paper book's score line, with its marks); 4 rules followed vs
  broken (the rules split line); 5 goals; 6 one thing for tomorrow (the close question in the box, unsent).
Opening it reads nothing new (the session read, the thread list's plans and the paper book are already on the desk) and
sends nothing to the model; only a step that already sends something would, and none does. Opening a thread or a link
closes it, as it does Arm's checklist.

**Arm today's plans** opens a checklist in the copilot column
(`ArmChecklist.tsx`; below 1180 px it opens the copilot sheet): each armed plan
from the thread list's Plans read, with its contract, entry, invalidation and
time stop, flagged (⚑) with any thesis-watch trigger fired today on the
symbol, earnings first, the symbol's last exit lesson (see Plans end), and
three answers. **Still good** logs a `decision`
day-journal entry, "Armed for today. Entry … · invalidation … · time stop …."
(the decision bar's Holding/Exiting parser does not read it). **Change** opens
the plan's thread with "Change my <symbol> plan before the open: … What should
change, and why?" in the box, unsent. **Drop** is Mark plan done: while the
plan's alerts are armed it asks first, then removes them. "N of M checked"
counts the plans answered (Still good is read back from today's journal; a
drop counts on that visit, and the plan leaves the list on the next read).
**Ask the copilot instead**, at the foot, puts the old question in the box,
unsent (check each plan against the pre-market and propose what is missing).
Opening a thread or Close leaves the checklist. Nothing in it arms, sizes or
sends an order. On a
phone Jump to or ask…, Threads and Plan a trade show as icons in the top row. One
read, `GET /copilot/desk/session` (owner only, refused while the lab is off),
once a minute while the page is visible, read once by the desk
(`useDeskSession`) for its top bar, strip and lower block, composed in `copilot_desk.py` from readers
that already exist: `day_replay.traded` (Webull left out), the notification
policy's `PhonePing` rows, the Radar store's events for today,
`decision` day-journal entries, scheduled `PlanTimeStop` rows, `today._prep`
and one `chart_feed.quote_rows` read of SPY, QQQ and VIX (the feed's index
mapping), and `realized_today` (the trades closed today, New York's day, Webull left out). Under `to_answer` it adds the position alerts and Radar hits still
waiting on an answer (see Answers for /proof), with the alert, trade and Radar
event ids those answers save against; no other ids go out. Each source fails on
its own. No futures quote is read yet.

**Keys and the palette.** ⌘K (Ctrl+K off a Mac; either works), or the desk bar's
"Jump to or ask…" button, opens a palette over the desk (`CommandPalette.tsx`, a
modal dialog): a search box, then Threads (the thread list's rows in list
order, each with its status line and value), Conversations (from two letters
typed, every saved conversation whose title, symbol or conclusion holds the
words, up to the newest 50 matches, from `GET /copilot/investigations?q=`, so a
closed or old thread stays reachable) and Commands (Plan a trade, Review
my week, What matters right now?, the day's phase commands: Arm today's plans
and Prep the day before 9:30 on a weekday, Close the day after the close; the Day button's checklist (**D**: "Start the
day" before 9:30, "Close-of-day checklist" after the close, "Day checklist" otherwise); then every place on the desk with its key:
Chart, Chain, Ticket, Check a call, Position, Notes, Grid, Feed, Copilot, Book, Threads; then Now, and the book side's places, each of
which also has its own button where it lives: Paper book, My rules, This week's goals, Watchlist, Note on this position,
Data health (the health list), Replay a past day and Redo one of my trades; Paper mode and Real mode, the mode
switch's; How I use the desk; then four pieces of the old pages: **Journal summary** (closed P&L today / this week / month / year / all time, its bars by day or month, win rate, average green and red, profit factor and the trades behind it, a drawer from ⌘K and More → Journal, `DeskJournal`; the Dashboard's other pieces were already on the desk), **Data sync** (the Dashboard's Data Sync Center,
unchanged, also under the Data health list's "Data sync" line), **Scanner history** (past days, setups, shadow
decisions, scorecards and scanner tickers, in a desk drawer `DeskLogs`), and **Radar log** (Developments, event detail
with revisions and ratings, Outside your list, movers and the Shadow book, in `DeskLogs`), and Practice's four lines (**Daily practice**, **Saved decisions**, **9:40 scalp shortlist**, and
**Decision replay lab**)). A command
that spends a model call says "Asks the copilot now" in its hint. A book-side place brings the phone's Positions view
forward, shows a piece folded away (§ How I use the desk) for now, opens the line it lives in (Practice's paper line, My rules), scrolls to it and opens it when it is an editor (rules,
goals, the note line). The places come from one list, `lib/deskPlaces.ts` (id, name, key, hint), which the copilot's
`show` also takes (§ Desk actions). *Go to* (since 2026-11-16): a short phrase naming a place goes straight there
without a model call, as the top option under "Go to", so Enter takes it: a place's word alone ("rules", "paper",
"replay") brings that place's command to the top, and a ticker the desk already shows (a book or thread-list row, the
Watching list; never one set to Not following) with a place that shows a ticker (chart, chain, note, replay) is "Go to
NVDA · Chain" for "nvda chain" or "chain nvda". An unknown word adds no Go to. *Ask* (since 2026-11-16): typed words
that match no place, command or thread make the top option **Ask the copilot: "…"** with the hint "Asks the copilot
now"; when something else matches it is the last option instead, and saved conversations found by the search list
under it, so a search landing a moment later never changes what Enter does. Enter or a click on it sends the words
through the desk's ask path, in the open conversation and on its ticker, as the message box would; nothing is sent while
typing, and Escape sends nothing; while a turn is still running the words wait in the message box, unsent. A place phrase ("nvda chain", "rules") still goes to its place first.
Type to filter, arrows and Enter to choose, Escape or a click outside to close. A thread opens through
the list's own path (in place, or its deep link); Plan a trade opens the same
unsent "Plan a trade: " link as the desk bar's Plan a trade; Review my week and What
matters right now? send their one turn exactly as their pinned rows do; Prep
the day and Close the day only put a question in the message box, unsent.
The open thread is in the address (`/copilot-lab?thread=<id>`), so Back returns
to the thread before it and a reload stays on it. The bare address opens Main chat for the current New York date.

*The address* (since 2026-11-12). A page load of a desk link (a phone ping's `?symbol=…&context=…`, `?radar=`,
`?investigation=`, `?close=1`, `?ticket=`, Plan a trade) mounts the desk on it, as before. A link the desk follows
itself is handled in place instead: a book row, a strip answer, the close pass, a feed item's Ask or Paper-mode Plan it and Plan
a trade change the address with the History API (`lib/desk.ts` `deskLinkIn`: only a symbol, its `context`, `origin`
and drawn `plan`; a link with anything else is a navigation) and the copilot starts that conversation exactly as a page
load of the link would (the `link` desk command), so nothing else on the desk remounts or reads again. Now (the top bar's
and the breadcrumb's) opens today's Main chat in place the same way. Back and Forward walk the same steps in place, and
a reload lands where the address says. While a turn runs, a position picked in the book waits for the answer before
the copilot moves to it. A Radar hit's link (`?symbol=…&radar=…`) and a feed setup card's Open link still load the page.

The desk's last good reads (the book's rows and Robinhood line, saved conversations, sparklines, the session read,
and each thread's header and "Since you entered" facts by symbol) are kept in memory for as long as the owner stays on
`/copilot-lab` (`components/copilot/DeskMemory.tsx`, held by `app/copilot-lab/layout.tsx`; never in storage, gone when
he leaves the desk), so a remount or a return to a symbol shows them at once while the fresh read is on its way. Kept
prices are marked: the book shows **Updating…** with its P&L dimmed and the top bar's Open waits for the fresh read;
a thread header's price block is dimmed until its read lands; "Since you entered" keeps its own as-of time. Only the
very first load shows "Reading positions…". While not typing in a field: J / K open the next or previous
conversation as the list shows it (those under Main, then each ticker's
subthreads when shown, else its newest; folded ones are skipped), N opens Plan a trade (not while the message box holds unsent words), `[` opens or closes the thread list's drawer, a place's key opens it (**C** Chart, **O** Chain, **T** Ticket, **L** Check a call, **G** Grid, **F** the Feed and back to the copilot, **I** Radar (the Feed on Ideas › Radar, from any group or a symbol's story; also ⌘K › Radar), **B** the Book, **P** the paper book, **W** the watchlist, **R** Replay, **D** the day's checklist, **/** the copilot's message box), and Escape closes the drawer, else the Feed's drawer, else the copilot's sheet. No desk key fires in an
input, text area or editable field, ⌘K included, and no other browser shortcut
is taken (**/** is Firefox's quick find outside a field; on the desk it goes to the message box). A one-line key hint sits at the foot of the thread list on a wide
screen. Browser proof: `frontend/e2e/copilot-desk-keys.spec.ts` (palette,
J/K order, the drawer, keys ignored while typing, the cockpit by the time of day at 1440 and
375 px, the strip's items and +N more); `frontend/e2e/copilot-desk-live-fixes.spec.ts` (the strip's rules,
self-clearing and views, the book's tag and layout, interrupted answers, the chart's subject and edges).

The layout follows the screen's width (above: three columns from 1180 px, two from 768 px with the copilot as a right
sheet and the Feed as a drawer there, one view at a time below that with the copilot as a full-screen sheet). While the lab is off only the conversation shows, saying so. On
a wide screen (1024 px and up) the desk takes the whole screen, as Charts does (`AppMain.fullScreenRoute`), and the
book, the centre and the copilot each scroll on their own. From 768 px the
app's navigation folds into one **Menu** button at the left of the top bar
(`useFoldedNav` / `openNavMenu` in `Nav.tsx`), so the desk gets the full
width; it opens the labelled menu (every page, sync, phone notifications), whose
**Keep the sidebar open** shows the full sidebar instead, remembered in this
browser with the same key as Charts' expanded rail (its Collapse folds it
back). A phone keeps its tab bar. Every icon in the Charts rail names itself
on hover or focus (`NavHint`), the sync dot included. Plan a trade is not on the bar since the calm pass: N and ⌘K
start one, and the chart's level menu, the Chain, the Feed and the Position panel keep their own Plan buttons. The read-only note sits under the message box.

**The desk is home.** While the lab is on, the desk takes the Dashboard's
place: it is first in the menu and the phone's first tab ("Desk",
`withDesk` in `frontend/components/Nav.tsx`), and the Labs entry for the same
page goes. The Today screen is retired: what it showed sits on the desk (the
pings held back today in the Feed, each saying why, and after the close Watch
today under the day report once a replay was kept), so `/today` opens the desk,
or the Dashboard while the lab is off, and the menu no longer lists it.

The message box (desk and side panel alike) is one box: on the desk the
"About <symbol>" chip, then a full-width text area that starts three lines
tall and grows with what is typed (up to 40% of the page, or about 14 lines in
a panel), then a toolbar inside it (attach and read aloud; mic and Send). A
streaming answer is followed only while the reader is at the bottom of the
conversation: scrolling up to read stops following, and the end follows again
on their next send.

The whole app now uses the desk's look: its graphite surfaces, text and
borders, amber as the one accent (`frontend/app/globals.css`) and its type
(Instrument Sans, with IBM Plex Mono for anything set in `tabular-nums`,
loaded once in `frontend/app/layout.tsx`). `CopilotLab.module.css` restates
the same tokens inside the desk so it reads the same under either theme.
`frontend/lib/desk.ts` holds the shapes the desk's pieces share (the conversation hand-off, the strip's order
(`deskNeeds`), Since you looked, thread-list rows and groups, logged decisions,
the decision bar's wording).
Browser proof: `frontend/e2e/copilot-home.spec.ts` (including a 375 px phone),
`frontend/e2e/copilot-thread-list.spec.ts`,
`frontend/e2e/copilot-thread-head.spec.ts` (option and stock, 375 px),
`frontend/e2e/copilot-answer-format.spec.ts` (the answer format, Sources,
the cleaned conversation and the 375 px composer) and
`frontend/e2e/copilot-desk-context.spec.ts` (the centre's chart and timeline: the plan's lines, the marks, the time
stop, the timeframe buttons and their memory, the no-chart-data state, 375 px, the market chart and This week).

### Live prices

In the regular session the desk's prices move every few seconds instead of once a minute: the book's P&L (and its
sparkline's newest point), the top bar's Open total, the Watching rows' price and change, and the chart's reading line
and forming candle. Nothing else on the desk is read again for it, and no row is rebuilt.

- **One read for the whole desk.** `GET /copilot/desk/ticks?symbols=…` (`backend/app/engine/desk_ticks.py`) takes the
  book's underlyings, the held contracts (OCC symbols), the Watching names and the chart's symbol, and answers each one's
  last price, change today and the time it was read. Stock and ETF rows also carry the provider's
  last trade time when available. A recent read can contain an older trade. Every symbol any open desk asked for in the last 30 s goes into one
  batched Tradier quote call through the chart feed (its single-flight, its four places, low priority), kept 4 s, so
  several tabs and the phone share it. The ticks stop asking once the chart feed has made 45 of its 60 calls in the last
  minute, so a chart or the copilot never runs short because of them. Robinhood is never read here.
- **Regular session only.** Outside it the read asks no provider and answers `closed` with the next open today; the desk
  waits for it (at most half an hour between checks) instead of polling.
- **P&L by the positions' own formula.** Each book row carries `book.tick` (`_tick` in `copilot_desk.py`): the symbol
  to quote, 100 a contract or 1 a share, the cost, quantity and side. A contract's price is its bid/ask midpoint, else its
  last trade, as the book's marks are. A Robinhood-matched row ticks from Robinhood's own quantity and the cost that gives
  its P&L at its mark, so the first tick does not jump to the journal's cost.
- **The shared ticker** (`frontend/lib/deskTicks.ts`, `useDeskTicks`) polls while any piece is mounted and the tab is
  visible, every 5 s; a failed or refused read backs off (5, 10, 20, 40, 60 s), a slow one waits three times its time,
  and it stops when the desk unmounts. A changed number tints green or red for 0.6 s (`components/copilot/Ticks.tsx`).
- **Honest when it stops.** A price whose last good read is older than 20 s in the session is greyed, and the book's and
  Watching's heading say `prices 10:04:31`. A symbol with no price shows what the desk already had, never a zero.

Cost: one tab in the session adds at most 12 Tradier calls a minute (one every 5 s), however many tabs are open; the
minute reads above are unchanged. Proof: `backend/tests/test_desk_ticks.py` and `frontend/e2e/copilot-desk-ticks.spec.ts`
(rows change in place without a remount, the grey and its time, the back-off, no polling when closed, 390 px).

### Where a held option stands

Selecting a held call or put shows, under the centre's chart (and in one line under its book row), what Robinhood's
position screen shows: break-even (strike ± the cost a share) and how far the stock is from it in $ and %, days left
(0–2 days in words: "Expires today", "Expires Friday"), what the position is worth at expiry if the stock stays where it
is (intrinsic value × contracts × 100) against what it is worth now (the difference is time value), decay a day
(theta × 100 × contracts), "moves about $X per $1 up in the stock" (delta × 100 × contracts; a put's is negative), IV,
and a small P&L-at-expiry line with the stock now (white) and break-even (amber) marked.

- **Breakeven floor (since 2026-11-30).** Once a long option arms the give-back watch (+10% and +$50 at the midpoint,
  `position_alerts.breakeven_floors`, on its current cost basis), the book row carries `book.breakeven_floor` (his
  cost a contract). The Contract chart draws it as a green dashed line beside the red cut line, kept in view, and the
  Position panel shows "Cost floor" with how far the price is over it and a **Breakeven stop** button that copies a
  stop-limit sell of all of it (stop at his cost, limit 5% under), to paste into Robinhood, offered only where Close
  is (a single long leg) and while the price is above the floor; under it the line says so. Nothing is sent. Buying
  more hides it until the new basis arms. The optional `POSITION_RATCHET_PING` phone alert (off by default) asks once
  per arming, at +20%, to move the stop there.

- **Cut stop and take-profit-only (since 2026-11-30).** A short-dated long option above its cut line with no stop
  working gets a **Cut stop** button that copies a stop-limit sell of all of it at the cut line (limit 5% under,
  `cutStopText`). With the order feed live, when every working sell on it is a limit 10% or more over the price
  (`onlyTakeProfit`), an amber line says only a take-profit is set and nothing sells if it drops; Robinhood holds the
  contracts for one sell, so the copied stop says to cancel the take-profit first (or split them). Nothing is sent.
  The optional `POSITION_NO_STOP_ALERTS` phone alert (kind `no_stop`, off by default) says the same once per
  position, re-reading the orders before it sends.

- **Terms from the book read.** Each option row carries `book.option` (`_option_terms` / `_live_terms` in
  `copilot_desk.py`): side, strike, expiry, direction, quantity, multiplier, the cost a contract and the Greeks with
  their source and time. A Robinhood-matched or Robinhood-only row takes Robinhood's cost, size and the Greeks its last
  snapshot kept (no new Robinhood read); a journal-only row takes the app's own option quote's hourly Greeks from the
  quote cache the marks just filled (`quotes.cached_option_quote`, never a provider call).
- **Math in one place.** `frontend/lib/optionStanding.ts`, drawn by `components/copilot/OptionStanding.tsx`. The
  stock-price figures and the value now move with the live prices; the Greeks refresh with the book read. Robinhood's
  Greeks older than 3 minutes, and the app's hourly ones always, are greyed with their time.
- **Nothing rather than a wrong number.** A short contract, or a ticker that also holds a short option (a spread or a
  calendar the journal keeps as separate trades), shows a one-line note and no figures. A missing input leaves its
  figure out, never a zero; a partial set of Greeks names what is missing. With no Greeks at all, or no What if (no IV
  or price), the standing shows nothing for them (since 2026-11-27: two grey "unavailable" lines under every position
  read as clutter in both desk reviews). Stocks get no standing (their P&L and day change only).
- **What if…** Folded by default under the standing (open or folded is remembered on the browser): a stock-price and
  a date slider (today to expiry) give the position's estimated value and P&L in $ and %, with the P&L across stock
  prices on that date (now, break-even and the plan's entry and stop marked; click or drag it to pick a price). Presets:
  at the plan's stop, at its target (from the chart's target line; greyed when the plan has none), and "If earnings is flat" (the first weekday
  after the report from the desk's earnings tags, the stock unchanged, IV assumed 30% lower, stated on screen). Priced
  with Black-Scholes (`whatIfModel` in `lib/optionStanding.ts`: European exercise, no dividends, a 4% rate, IV held
  steady; the caveat sits in a tooltip) from the standing's own IV, checked against today's mark: more than 5% off, it
  uses the IV the mark implies and says so. No IV or no stock price: one grey line, no what-if. No new data reads.

Proof: `frontend/e2e/option-standing.spec.ts` (calls, puts, 0DTE, missing Greeks, short and unknown structures),
`frontend/e2e/copilot-desk-option-standing.spec.ts` (the header on a held call and put, live movement, a spread leg),
`backend/tests/test_copilot_desk.py` and `test_robinhood_book.py` (the terms on each kind of row).

**The Position panel.** The standing sits inside one panel under the chart for the selected position
(`frontend/components/copilot/DeskPosition.tsx`, its arithmetic in `frontend/lib/deskPosition.ts`), where every way
of managing it has a button. It takes props only (the desk shell wires it), so it can move into a dock tab unchanged.
It shows the REAL mark with the account, the contract and size, the P&L, the price now (an option's premium a share:
the live tick, else the book's contract mark over 100) and the stock's change today, the plan's entry, stop and target,
the standing (break-even, days left, …) and any working Robinhood order on it. Then one row of buttons:

- **Stop / target**: two stock prices in place. Saving moves the plan's stop through its own invalidation alert, armed
  again at the new price from a fresh quote (`POST /charts/alerts/{id}/rearm`, the route the copilot's `plan_stop`
  card taps; the alert must still be at the stop the panel shows, a stale quote or a stop already past the price is
  refused) and its target through `PUT /copilot/plans/{investigation_id}/target` (the plan capture's target price, a
  line with no alert; on the winning side of the stop). A position with no plan levels shows no prompt to plan (since
  2026-11-27): its plan line gives his **cut line** a share and whether the price now is past it or how far above
  (`book.cut_line`, a short-dated long option only), the time left when the standing does not say it, and **his
  record in the ticker** ("Your ORCL record 12 closed · 5 won · −$1,240", closed trades in every account from
  `GET /charts/symbol/{symbol}/you`; nothing with no closed trade or when the read fails). A quiet **Plan it** (the plan
  flow) ends the button row. Nothing is sent to Robinhood. Since the desk re-review of 2026-11-27 the panel reads in
  the order he acts: one bold line, "Now $3.35 · Cut $3.78 · past it" (or "· 31% over it"), then the buttons, then his
  record and the option's details (break-even, at expiry, Greeks, What if). Past his cut line or the plan's stop,
  **Close** is a solid red button, larger than the rest; it still only opens the closing ticket. The contract's own
  chart draws the cut line as a thick red dashed line labelled "Cut $3.78" and always keeps it in view.
- **Open in Robinhood** first when the book has the position's Robinhood address (solid red past the line): he sells
  there, so since 2026-12-07 Trim and Close are not shown beside it.
- **Trim** (a count, half by default) and **Close** (all), only without a Robinhood address: the Ticket's close-now view
  at the mark (`closeNowTicket`, as the copilot's close and trim cards). A single long call or put the book reads as one
  leg only.
- **Roll**: the roll ticket. A real position's note is the book row's pen (and the Notes tab), not a panel button.
- **Close at target / Close at stop**, when the plan has those levels: the closing tickets below.

The book row keeps only its short standing line; the buttons are the panel's. A paper position in the same ticker has
its own panel, marked PAPER (§ Paper). On a phone the panel sits under the chart on the ticker view. Proof:
`frontend/e2e/copilot-desk-position.spec.ts` (the panel on a real option and on paper, Stop / target through the rearm
route, Trim with its count, the book row without buttons, a phone; the arithmetic's signs and units),
`backend/tests/test_plan_target.py`.

### The contract's own chart

With a held single-leg call or put selected, the centre chart's header offers **Stock / Contract** (remembered per
contract in the browser). A contract his cut line applies to (`book.cut_line`) opens on Contract, since that is the
chart that draws the cut line; Stock, once picked, stays his choice for it. Contract draws the option itself, as Robinhood's position screen does: its price for the
latest session with trades, his fills as lines at their premium, and at the cursor the price and which it is, his P&L
in dollars for his size (the book's own formula, `book.tick`) and the stock's price at that moment. The closing
tickets stay in the Position panel under it.

- **Where the price comes from.** `GET /copilot/desk/contract?symbol=&occ=` (`backend/app/engine/desk_contract.py`):
  one Tradier time-and-sales read of the OCC symbol (1-minute trades, the last five calendar days to today's 20:00)
  through the chart feed, kept 55 s while the market can move. Polygon's option aggregates are end-of-day on the app's
  plan (a same-day request is refused), so they are not used. Trades become 2-minute candles when they fill at least
  60% of the slots between the first and last; else a line through the prints, the time axis kept linear.
- **The mark where trades are sparse.** The live prices remember each held contract's mark (bid/ask midpoint) once a
  minute in memory (`desk_ticks.marks`, no extra call; its last trade when it has no bid/ask, as the book does); today's come back as a dotted line, broken where the desk was
  not open, and the shared ticker moves its newest point every few seconds. Labelled as the mark, never mixed into the
  trades.
- **Fills.** The journal's fills on the contract in its open trades and on the shown day (Webull and a roll's derived
  price left off), and Robinhood's not-yet-emailed fills from the book's order lines (dashed, "prov."). No Robinhood
  call is made for this view.
- **Nothing invented.** No trades and no marks, a refused read, a hidden ticker, a row without a quotable contract, a
  stock, a Watching name or one leg of a structure: no toggle, the stock chart. One read when the row is selected,
  then once a minute only while Contract is shown, visible and live.

Proof: `backend/tests/test_desk_contract.py` and `frontend/e2e/copilot-desk-contract.spec.ts`.

### Ticket

**The Ticket copies; it never sends.** It fills in what the owner types into the Robinhood app by hand. No order is
placed, previewed or staged, no broker API or Robinhood connection is called, and its two routes only read
(`GET /copilot/tickets`, `GET /copilot/tickets/{investigation_id}`; `app/routers/copilot_ticket.py`,
`app/engine/desk_ticket.py`, `frontend/components/copilot/DeskTicket.tsx`). `backend/tests/test_desk_ticket.py` checks
that nothing in it places or sends anything.

- **Only a saved plan has a ticket:** a confirmed plan on the Plans board with its pre-trade plan capture (a plan card's
  Confirm, a Radar setup's Plan it, a checked call's plan), still armed and not yet entered (no fill linked to it and no
  open trade in the symbol opened since the plan, linked or not). Anything else (no capture,
  an open position, a feed item, a chat message) gets 404 or 409. It opens from the Ticket tab's list of those plans,
  newest first, and **Open its ticket** on a confirmed plan card (Confirm opens that ticket by itself for option plans; the button is the way back) and on the plan thread's header (the book's rows carry
  no ticket icon: a held row is not a new order). With none, the tab says so and offers **Plan a trade**.
- **Contract:** the capture's own strike and expiry, else the plan's "Contract: …" words when they state one strike,
  one type and one date plainly ("NBIS 11/14 105C", "Nov 14 '26 105C"; a year only as "'26" or four digits, so
  "Nov 21 30 calls" is the 30 strike); a strike range or anything vaguer is not guessed (a vertical spread stated
  plainly is read as one, see Vertical spreads below), and the plan's own
  words show under the contract. Then the tab
  offers three real contracts from the option-candidates read (the expiry first at or after the horizon: a pending
  time stop's day, else the symbol's horizon) with the premium a contract, spread, break-even move and the expiry's
  expected move; none is picked for him. A long call or put only; any other plan says so.
- **Quantity** comes from the capture, else the plan's size note (a contract count, else "risk $X" at the default
  limit, rounded down); otherwise blank. **Limit** defaults to the contract's mid, only from a fresh quote, and is
  editable; cost, the most he can lose (the premium) and break-even with the move it needs follow what he types.
- **Quotes:** every figure carries its quote time. A bid or ask older than 15 minutes (or with no time), or a chain or
  price read older than 5, reads **stale** with no number (and no default limit); an open ticket keeps judging the
  quote's age and turns stale on screen (taking back the default limit unless he typed his own), with **Read the quote
  again**; no usable bid and ask reads **missing**. Fixture mode
  shows the copilot's simulated NBIS chain, labelled; replay shows no ticket.
- **Your record** is the plan card's setup lines (`SetupRecordLines`) and the premium against his usual size.
- **Accounts:** the plan's journal account selected, then the Roth IRA and the MCP account, by journal label and the
  last four digits only (Webull stays out; an MCP account not yet in the journal shows as "MCP"). Roth IRA: he places
  it himself in Robinhood. MCP: **Send to Robinhood for your approval** is drawn disabled with the reason (Robinhood
  has not given his account the approvals setting, and the account is empty); there is no sending code behind it.
- Each of contract, quantity and limit has **Copy**; **Copy all for Robinhood** puts them on the clipboard in the order
  Robinhood's option order screen asks for them (symbol, Buy · Call/Put, expiration, strike, limit price, contracts),
  with a fallback copy where the page has no clipboard API. **I placed it** records nothing (the fill arrives by
  Robinhood's email as today) and returns to the symbol's chart; **Not now** closes the ticket.
- **A pick from the Chain tab** (`?expiration=&strike=`, Put on ticket) replaces the contract the plan names, on the
  plan's own side; the plan's own words still show under it.
- **The contract a plan was started on** (since 2026-11-16): a plan card whose conversation opened on a Chain contract
  (Plan it or Put on ticket, one contract or a spread) or on a checked call's Plan it reads that contract back from the
  conversation's opening line (`DeskChain.planPick`), and its **Open its ticket** opens the Ticket on it as the Chain's
  pick, saying "with NBIS $100 Call 11/13/26, the contract you started from" beside the button. Only on the plan's own
  side, and only while the card's contract words name no other strike or date; otherwise the plan's own words decide as above.
  Client only: no route changed.
- **Copy all stays in view** (since 2026-11-16): from a tablet up the dock scrolls in its own box under the chart, and a
  plan ticket's Copy all row sits at that box's foot until its own place scrolls up, so it shows as soon as the ticket
  opens (at 1440×900 with the contract row above it). Your rules' checklist stays just above its own place.
- **Vertical spreads** (two legs, same expiry and type: call or put, debit or credit). On the Chain tab, **Make it a
  spread** makes the picked contract the leg bought and the next contract tapped on the same side the leg sold; the row
  shows both legs, the net at the mid and at the natural price, and per spread the most it can lose and make. **Put on
  ticket** (`?expiration=&strike=&short_strike=&option_type=`) opens the newest armed plan in the ticker on the
  spread's direction (a bullish spread on a long-call plan, a bearish one on a long-put plan); **Plan it** puts the
  spread's words in the plan ("NBIS 12/19/26 100/110C debit spread"), and a plan whose contract words name one vertical
  plainly opens on it (`desk_ticket.read_spread`: one strike pair, one type, one date; a debit unless the words say
  credit). The ticket shows each leg's bid, ask and mid with its time; the net debit or credit at the mid (the default
  limit) and at the natural price (buy at the ask, sell at the bid); the width; and, following the limit and count he
  types, the most he can lose and make, break-even at expiry (a call spread's lower strike plus the net, a put
  spread's higher strike less it) and the spread's worth and profit at expiry at the plan's entry, target and stop.
  A stale or missing leg is grey with its time and gives no net number; a wide leg (the Chain tab's 10%) gives one
  marked **rough**; a limit at or over the width gives no figures and says why. A spread against the plan's direction
  says so. **Copy all** puts the legs, then the net limit as a debit or credit, then the quantity on the clipboard;
  there is no Send button. The Play check reads the plan's parts as for any ticket, says in grey that the habit rules
  (written for one long option) are not run on a spread, and works out holding overnight for the spread as a whole.
  Straddles, strangles, condors, butterflies and calendars are still refused, and a plan's words naming a roll are not
  a plan ticket (a held position rolls from its own Roll, below).
- **Roll** (`GET /copilot/roll`, `app/engine/desk_roll.py`, `frontend/components/copilot/DeskRoll.tsx`,
  `frontend/lib/rollTicket.ts`). A held single long call or put in whole contracts shows **Roll** in its Position panel
  under the chart, and a closing ticket offers **Roll it instead**. It opens
  the Ticket in roll mode: leg 1 is the contract held, **sell to close**, all of it by default (fewer if he types
  fewer; never more than held, and the rest is said to be kept); leg 2 he picks in the Chain shown under it, opened on
  the held expiry and side (**Roll to this**; the other side or the held contract itself says why not), **buy to open**,
  the same count by default. The route takes the held contract's terms as the book row shows them (strike, expiry,
  contracts held, cost a contract) and reads both expiries' chains in one paced options-feed pass; Robinhood is never
  called. The ticket shows each leg's bid, ask and mid with its time; what closing brings in (mid, bid) and the new
  contract costs (mid, ask); the net at the mid (the default limit, with a Debit/Credit switch) and at the natural price
  (sell at the bid, buy at the ask); the dollars at the limit he types; the new contract's break-even at expiry at its
  mid, and the whole trade's (the money still in it spread over the new contracts, or "ahead" when he has taken out more
  than he put in); days added; money in the trade (the rolled contracts' cost basis, then that plus the roll's net) and
  at risk from here (what his contracts are worth now, then what the new ones cost); and one line, "Roll NBIS 100C
  Nov 21 → 105C Dec 19: pay $1.40 a share more ($140.00), break-even 110.40, 28 more days." A stale or missing leg is
  grey with its time and gives no net number; a wide one (10%) gives one marked **rough**. **Copy all** puts Robinhood's
  roll screen on the clipboard (the close leg, the open leg, the net limit as a debit or credit, the quantity); with a
  different count on each leg Robinhood's roll cannot take it, so the ticket says so and copies two orders in order
  (sell to close first, then buy to open), each with its own limit. No Send button. The plan stays with the old
  contract's trade: it says to plan the new contract after the roll fills. Short options, spreads and other
  multi-leg positions get no Roll (their standing says Roll covers a single long call or put only).
  Proof: `backend/tests/test_desk_roll.py` (every money case, the quotes, the refusals, one feed pass, no send),
  `frontend/e2e/roll-ticket.spec.ts` (the same cases in the browser's math), `frontend/e2e/copilot-desk-roll.spec.ts`.
- **Close and Trim at the mark** (the Position panel's **Close** and **Trim**, and the copilot's close and trim cards):
  the Ticket's close-now view (`closeNowTicket`), a sell to close of all or a count of the contracts held at the mark
  now, priced from the book row's own worth (a contract's mark is its premium a share × 100; proceeds are that × the
  count), quantity and limit editable, copy-only with no Send button.
- **Closing tickets: Close at target / Close at stop.** A held single long call or put with a plan shows these in its
  Position panel under the chart. Each opens the Ticket as a **sell to close** of the
  contracts held, filled in the browser from the book row (`frontend/lib/closingTicket.ts`): the account holding it
  (Robinhood's label and masked number, so a position the live feed does not show gets no closing ticket), the contract, the quantity held, and a limit
  estimated for the stock at that plan level, mark + delta x (level − stock), never below the contract's value at
  expiry there, rounded to the cent and at least $0.01, labelled **Estimate, not a quote** with the sum shown (and
  when a floor set it) and today's mark beside it; with the stock already at or past the level (through the stop,
  beyond the target) the limit is today's mark instead and the ticket says so, never a sell priced above the market.
  **When to place it** says what a sell limit does: at the target it can wait in Robinhood until the option trades up
  to it; at the stop the limit is under today's mark and would fill at once, so it says to place it only once the stock
  is at the stop ("Mark now 4.10", or "(last read)" without a live option tick). Quantity and limit are
  editable; **Copy all for Robinhood** puts Sell · Call/Put in place of Buy. It reads no route and has no Send button
  at all. A missing input (no plan level, no target, no mark, no delta or a delta on the wrong side for the contract,
  no stock price, no account, a fractional size, a short or multi-leg structure) leaves that button out: never a zero
  or made-up price. Proof: `frontend/e2e/closing-ticket.spec.ts` (the math for calls and puts, the floors, every
  missing input), `frontend/e2e/copilot-desk-close-from-plan.spec.ts` (the target line, both buttons, the ticket, no
  request and no Send, a phone), `backend/tests/test_plan_target.py` and `test_desk_ticket.py`.
- **Play check** (`app/engine/play_check.py`, `frontend/components/copilot/PlayCheck.tsx`, the ticket's `check`), one
  compact block above Copy all: two lines when clean, opening up only for a missing part, a habit that fired, or a
  hold past today's close. No model call, no extra route, nothing placed or staged, no Robinhood read.
  - **Play:** stop (the invalidation), target (only once plans carry one), time (the time stop, else the horizon
    check-in), size (contracts or dollars at risk), each ✓ or a plain "missing", with what to add and **Edit the
    plan**. Missing parts never block the ticket.
  - **Your habits:** the fill interrupts' own rules (late short-dated, put entry, adding to a loser in this exact
    contract, large size against the same median and multiple, day already green in the plan's account, losing
    ticker record) judged on this order as if it filled now, each with the after-fill message's record line and
    "Your record, not advice."; nothing fired is one quiet line. The records are the same `load_history`, cached on
    the same signature. The size rule is judged again in the browser on the count and limit he types. A ticker he
    set to Not following shows no habits. The after-fill pings are unchanged. Back in within 5 minutes of a losing
    close in the plan's account fires here too (`quick_reentry`, its after-fill line).
  - **Guardrails (since 2026-11-30):** the habits' `guards` carry the open position in this contract (contracts,
    average cost, premium paid in, first buy), whether the contract is short-dated (3 calendar days or less, or the
    next session over a holiday weekend), the
    size-by-adding median and record, and this morning's day plan (`day_plan`). The browser judges them on the count
    and limit as typed: **Size by adding** (an add below cost taking the position to 2x his median), **Over your day
    plan** (premium in the position over the plan's max), **Past your exit time** from the plan; and the Ticket's
    **At your cut line** row: what the whole position (held plus this order) loses at the cut line, 30% under the
    first buy (only where that first buy was short-dated, as the cut line itself), or that the limit is
    already under it. The holding is the selected account's own (`by_account`). Facts only; nothing blocks the copy.
  - **Holding overnight:** shown when the time stop (else a swing or long horizon) runs past today's close, else
    folded under "If you held it to the next close". Time decay a day from the chain's theta (with the greeks' as-of)
    and as a share of the premium; at the end of the hold, what an unchanged price costs and the break-even price,
    against the move the contract's implied volatility gives over that time. Beside it the same-delta alternatives
    `expression_recorder.choose` picks (deeper, debit spread, later expiry, shares; a put's short shares say "not in
    a Roth IRA"), each with cost, the most it can lose, decay a day and the same break-even, at the mid. Repricing is
    Black-Scholes at the volatility each leg's own mid implies (so it prices at what it costs; the provider's hourly
    IV only when the mid implies none), rate zero, price and volatility held, and says so. The later
    expiry's chain is read in the ticket's own options-feed pass (one more chain at most, under its pacing). Dollars
    are per contract from the server and scaled by the count he types. A stale or missing quote is grey with its
    time, never a number. `backend/tests/test_play_check.py`, `frontend/e2e/copilot-desk-play-check.spec.ts`.

### Market Lens

Market Lens keeps the original 09:45, 10:00 or 10:30 ET stock reference and forecast hour.
The two percentages describe that whole hour, even when SIP arrives late. The page displays
the remaining minutes and the signed relationship to the original ±0.5% levels as distance
to or past each one. It preserves fractional cents at those boundaries. A new trade moves
the marker only. It cannot reveal any earlier touch, reset the hour or refresh the odds.

The marker requires a current active panel, a desk read within 20 seconds on the latest
successful response, and a stock trade within 45 seconds during the same forecast hour.
Missing or stale times, failed reads, review windows and expired forecasts suppress the marker.
Contract Lab uses the stock print already checked with its own fresh chain for these distances.
The heatmap and an editable Copilot question use the same fractional-cent reference levels.
The blind first-pick screen still hides Lens.

**Morning changes** keeps the price, eligible names, relative volume and odds from the first
successful request for each checkpoint in this API process. The Read column shows when that
request started in Eastern time, including the date on a later-day review. It does not prove
when a particular screen saw the forecast. A late first visit can populate several rows at
once. The cache clears on a new session or process restart. New checkpoints and the current
chart use the latest validated bars. If an earlier close differs, the table flags the revised
price without overwriting the original row. This is a display history in memory only.

#### Stock choices

Open **Market Lens → Compare stocks** to record two different stocks you are considering now.
This separate owner-only page needs the live desk. Nothing is saved until **Lock**. Choose both
directions, each distance to invalidation, a shared budget and planned risk, one holding period and
whether you had prior help. Pick one or pass on both. A note is optional. The server validates a fresh
regular-session trade for each name and locks the pair together. Reusing a receipt cannot change it.
The same pair in either order cannot overlap its prior hold. The ledger lives in
`backend/data/stock_choices.sqlite3`, apart from Contract Lab, First Pick, replay and Morning call.

**Check results** reviews due records from oldest to newest. This works after leaving the page
and returning. There is no timer. Entry is the first whole minute at least 60 seconds after the server
lock. Exit is the minute 15, 30 or 60 minutes later, strictly before the confirmed close. After the exit
plus 17 minutes, the first successful review uses raw Alpaca SIP minute opens at exactly those times.
A provider failure leaves the review due. A missing opening print or a leg that cannot fit one share
leaves the whole pair unscored. No nearest-minute replacement or order is involved.

Each side costs a hypothetical 3¢ per share. Compare signed price change less 6¢ divided by the raw
entry open. Dollars use whole shares, limited by both the budget divided by entry plus 3¢ and planned
risk divided by the entry times the distance fraction plus 6¢. The distance sizes exposure. No stop
is simulated and actual losses can exceed that amount. Shorts assume availability. Fees, borrow and
option prices are excluded. A pass keeps cash. Only scored, same-direction picks contribute to the
head-to-head count. Opposite directions and passes stay visible separately. Repeated dates, assistance,
discretionary omissions and different holding periods limit inference. These are descriptive comparisons.

### Contract Lab

Open **More pages → Contract Lab**, bring the ticker from Market Lens, or select a single contract on the
desk’s Chain tab. The owner-only page at `/contract-lab` uses the same enabled desk chain API, for up to
two expiries. It polls visible pages at the Chain cadence. The session must be open, with a stock or ETF
trade and chain reads within 45 seconds and a two-sided option quote within 90 seconds. Simulated quotes,
unverified 100-share contract sizes, adjusted roots, zero bids and failed refreshes cannot qualify.
The Stock trade time is the provider print, separate from the time the cache was read.

Choose calls or puts and use moves relative to the current stock price, or pin dollar levels.
Exploration starts on the top affordable contract unless a specific strike was supplied.
**Pin contract** or select a row to keep that strike and expiry through changes to the goal
or quotes. The prices still update. **Follow ranking** returns to the automatic selection.
The blind first pick never follows the ranking.
The intraday horizon must fit inside today's regular session. The calculator fits volatility to the
bid/ask midpoint using a European model with zero rates and dividends, calendar seconds over 365 days,
today’s session close or 16:00 Eastern for later expiries. A midpoint at intrinsic value cannot
identify volatility. A missing solution up through 600% IV or a nonpositive stressed volatility
also excludes that quote. Future early closes, dividends and early exercise
can affect results. See [Options Industry Council pricing factors](https://www.optionseducation.org/optionsoverview/options-pricing).

Whole contracts are bought at ask plus the editable per-side fee. Model the exit at the horizon
less a stressed half spread and the fee, with proceeds floored at zero. The entire debit can be lost.
The summary shows whole-lot P/L and the table compares dollars per $100 of premium including entry fee.
The required stock price is the first cent that meets the goal for calls or the last such cent
for puts. The search expands past spot and strike when necessary. A sufficiently large IV change
can move that boundary across spot. A put goal above the modeled proceeds even at zero stock price
is unreachable.
Among affordable rows clearing both limits, the first has the smallest modeled downside per $100
at the adverse price. This is a scenario screen with no expected-return claim. The active Lens
checkpoint retains its own reference price and clock. Neither probability estimates direction or
the chance of hitting a custom target.

**Plan check** keeps the chosen strike and default ranking intact. It solves for break-even
on stock cents at the chosen exit. The Lens gap compares the goal price to the directional
edge of the original hour, even when the two clocks differ. No custom odds are estimated.
Per $100 paid, compare the target on time, 15 minutes late, and late with a further three
cents worse on each side. The last case adds $3 per contract to the debit and subtracts
$3 from late proceeds with a zero floor, holding quantity fixed. The highest stressed
target among loaded rows requires base and combined gain, loss and budget tests and
enough displayed ask size. Ties preserve default order. It cannot guarantee a fill.
Late scenarios beyond the session are unavailable. This panel stays outside first pick.

**Morning call** at `/contract-lab?mode=morning` opens separately from the workbench.
The existing owner-only decision endpoint accepts `GET ?morning=true` and a strict
`kind=morning` POST. The server reads an optional read-only board from
`/var/lib/tj-morning-board/` with a sessions.json array of ISO dates and one YYYY-MM-DD.json
per session. Each includes day, watch digest, published timestamp, and prices for four
tickers (open and 15 minute closes through 09:45 ET). The app has no access to the
collector. No board means no call. Current prints use the shared visible desk quote feed.
There are no contract rankings, forecasts or auto-submissions in this view.
Choose one ticker up or down over the 30 minutes following the 10:04:30 ET stock quote,
or explicitly pass. The server accepts only the first matching call from publication
at or after 10:02:10 until strictly before 10:04:20 ET. It saves a separate receipt in
`data/morning_decisions.sqlite3` with server time and source digest. Repeating the same
choice returns its original timestamp. Unanswered sessions stay distinct from passes.
Any comparison with the matching locked contracts and actual quote receipts is offline,
after the full study. Opening the regular Lab after locking shows current chains only.

**Max entry** is the highest premium per share that meets the gain goal at the target, the loss
limit at the wrong price and the budget for one contract at the chosen horizon. Divide modeled net
proceeds at the target by one plus the desired return. Divide net proceeds at the wrong price by
one minus the allowed loss fraction, omitting that test at 100% loss tolerance. Take the smallest
of these debit limits and the budget, subtract the entry fee, then round down to whole dollars per
100-share contract. A result under one cent per share has no positive entry.

The detail names the tightest constraint, shows the gain-only price when it differs and flags
limits below the bid. When paying the one-contract maximum would shrink the displayed quantity,
the smaller price to keep that quantity uses the budget divided by those lots before the entry fee.
The comparison and tracking still use the quoted ask. The heatmap can try the base plan limit as
a hypothetical price while retaining its other overrides. Prices can move, the tick size may differ,
and a modeled limit guarantees neither execution nor a maximum loss.

**Qty / Ask size** compares the modeled whole contracts with the number displayed at the ask.
The Lab highlights a shortfall on the selected strike, in the table, in locked comparisons and in
the Copilot preview and draft. Sizes come from the existing Tradier chain during regular hours.
Both quote sides must be current within 90 seconds on a fresh read. Missing size stays unknown,
distinct from a reported zero. Displayed size can change. It proves no fill and does not change
the ranking, fit, modeled quantity or returns.

**Heatmap** shows modeled net return on debit across stock prices and elapsed minutes. Select a cell
for per-contract and whole-lot dollars. The map can try a different entry, IV shift or spread without
changing midpoint IV, the live comparison, saved decision or base Copilot challenge. Overrides clear when
leaving the map or changing contracts. A dash means the exit is outside the session or IV is invalid.
Lens levels come from the active checkpoint's own base and hour. They are reference prices only.

**Option exit** uses the map entry, independent of the modeled stock path, elapsed time, IV or
spread. For a standard long option, multiply the entry premium by 100 and add the entry fee.
Multiply that debit by one plus the return required and add the exit fee. Round up to whole
dollars per contract to get cents per share. The three prices correspond to staying within the
loss limit, breaking even and meeting the gain goal. At 100% loss tolerance the modeled zero
proceeds need no floor. These are arithmetic thresholds. A contract's tick size or available
liquidity may prevent a sale at that price.

The editable question uses the selected contract's ask or the chosen map cell's hypothetical
entry, when the sale note fits the question. The history uses the saved ask for explorations
and recomputes from the one-minute ask for first picks. A missing or unaffordable entry has
no history threshold. When both quotes are complete, history also shows the midpoint change
per contract, less both half spreads and fees, reconciling to buying at the ask and selling
at the bid. The exit fee is capped by gross sale proceeds, consistent with the zero floor.
An improving midpoint with a negative net result is highlighted. This changes neither what
is saved nor the quote-based outcome.

**Stress** changes one input at a time from the live comparison. Exit 15 minutes later, reach 70%
of the target move, subtract five IV points, double the modeled exit spread or pay three cents more
per share. The count includes only scenarios meeting the gain, wrong-price loss and whole-lot budget
tests. Unavailable checks stay explicit. The count carries no probability estimate. Sorting by passes
changes table order only and preserves the original alternative selection rule.

**Challenge with Copilot** opens the in-page panel with an editable snapshot of the selected row and
up to two affordable alternatives at the quoted asks. It includes gain-only and joint entry limits, stress counts, the
selected contract's failed checks and available Lens context. **Ask about this cell** adds a separate
hypothetical entry, stock level, elapsed time, IV shift and spread. Compare its per-contract result
with paying the ask under the same exit assumptions. Quotes refreshing never rewrite an open question.

**Build with Copilot** accepts an idea in your own words for the loaded ticker. Review the draft
and send it to ask for suggested inputs. Opening any of these drafts makes no model request.
The latest complete answer can include one plain bullet such as
`LAB NVDA call target 145 wrong 139 minutes 45 budget 500 goal 20`. The two prices are fixed stock
levels. The preview keeps your loss limit, IV shift, exit spread and fee. Lab checks the proposal
against the current stock price and session, then calculates contract choices locally on fresh chains.
The answer can suggest assumptions only. The calculator supplies prices, lots and modeled returns.
An incomplete, ambiguous or wrong-ticker line offers a draft to request a valid preview. A stale feed
suspends application. **Draft a challenge for these strikes** puts the locally priced choices into
the same conversation for review before you send. Both shortcuts leave an existing draft alone.

Choose **Apply inputs** on a preview row to pin the proposed prices and select that contract.
**Restore previous inputs** restores the prior thesis and selection at current quotes. Temporary map
overrides clear on application. Neither action saves a decision or places an order. The blind first-pick
flow stays separate.

#### Tracked decisions

**Track first pick** from the Desk Chain carries your strike and expiry into a blind comparison.
You can change the contract and levels before locking. Indicate whether you already consulted Lens, Lab
or Copilot. Starting from the ordinary Lab comparison is automatically labeled assisted. The first-pick
screen hides the ranking and Lens until you lock the idea. The app saves the original and the highest
ranked qualifying contract under the existing downside rule. Agreement and no qualifying match stay
distinct. Prior assistance and the ranking are client context. The server checks identities and quotes.
On lock, focus moves to the frozen comparison. When there is an alternative, both strikes appear
side by side above the timed choice, including on the phone.

Record Keep, Switch, Pass or Undecided once within 60 seconds of saving. Switch requires an alternative.
The response is a separate receipt. The same response can be retried idempotently. No response remains
missing. A minimum two-minute horizon leaves room for a new ask at one minute. Compare that ask with
each subsequent bid after fees, using the same budget and the affordable number of whole contracts at
entry. Report the difference for the final choice versus the original, with pass keeping cash. Missing
marks or an unaffordable entry cannot produce a simulated return. The actual observation times can lag
the scheduled checkpoints. Quotes cannot establish achievable fills or a causal benefit.

New first picks include the displayed one-contract maximum for each leg as client context, in cents
per share. Zero means no positive cent price. The review compares the observed one-minute ask to
that original maximum without repricing the idea. It shows the affordable quantity at save and at
entry, and flags an entry ask size or later bid size below the **entry** quantity. The server records
sizes from the matching quotes. Legacy records stay unknown where values are absent. The comparison
remains hypothetical even when the ask clears the limit and both sizes cover the quantity.

In the ordinary Lab, expand **Tracked decisions → Review first picks**. The comparison uses
only first picks among the latest 50 saves across tickers. The blind screen omits the review.
Previously assisted picks and picks reporting no prior help appear separately. Switches and
passes compare the recorded choice with the original. **All Lab alternatives** compares every
saved alternative with its original, even on a keep, pass, undecided or unanswered pick.
These groups overlap. A pass holds cash. Keeps, undecided and unanswered picks never count as
switches or passes.

Each decision uses its one-minute ask and the bid at its own planned exit. Average dollar
results include the recorded fee on each side and the whole contracts affordable under that
decision's budget. A smaller average loss is labeled explicitly. Each priced decision
gets equal weight. The day count uses Eastern save
dates. Pending, missing and over-budget comparisons stay in the denominator, outside the
averages. A price or size warning on either required leg counts once per comparison for that
warning. Missing limits or sizes stay unknown. These warnings can overlap and do not filter
the results. Missing bids can hide losses.

The separate stress raises entry by 3¢ per share and lowers exit by 3¢ per share for every
option, with proceeds floored at zero after fees. It recomputes each whole-contract quantity.
Both the original and stressed differences in that line use the same subset affordable at
both prices. An unaffordable entry never becomes a pass. This uses existing quotes only.
Overlapping decisions, different budgets and missing marks make these comparisons unsuitable
for estimating account returns or assigning a causal benefit to Lab.

**Track decision** freezes the selected contract and up to two affordable alternatives shown in the comparison,
including their expirations, strikes, bid/ask, modeled IV, available provider Greeks, stock reference, targets,
wrong price, debit and fee assumptions, horizon and active Lens reading as displayed. The latter is client
context with its own clock. The server validates the live stock print and each displayed option quote against
its paced Tradier feed. Changed prices, fixtures and stale marks cannot start tracking. Repeated submissions
of the same operation are idempotent. The limit is 12 new saves per rolling hour.

**Tracked decisions** lists the last 50 saves, including after reload or outside trading hours. Each save also requests
server observations at 5, 15, 30 and 60 minutes and the planned minute, once per distinct time. Allow 12 seconds
to collect a fresh quote before the regular close. Only a quote with both sides updated at or after the due
time, received within 45 seconds, qualifies. Both prices must be positive. A zero bid leaves the return
unavailable, so summaries using only observed returns may omit losses. Missing, partial, outside-session
and missed readings stay visible.
These are snapshots. A crossing between readings is unknown. For ordinary explorations, return per $100 of debit uses the saved ask and
later bid with the selected per-side contract fee, a verified 100 multiplier and liquidation proceeds floored
at zero. Neither spread stress nor IV changes are applied to observations. Greeks can lag the quote.

The private on-demand ledger lives in `backend/data/contract_decisions.sqlite3` on the single server's persistent
data volume. Saving schedules bounded timers. A restart restores outstanding checks without backfilling missed
ones. No active decisions means no market polling by the tracker. The owner-only `GET` and `POST` routes at
`/copilot/contract-decisions` require live Copilot. They never submit orders, write fills, contact a model,
or activate paper trading. The original Lab simulator and unsent Copilot draft work independently.

### Chain

**The Chain tab reads; it never sends.** One expiry of the selected ticker's option chain, to pick a contract without
opening Robinhood (`GET /copilot/chain?symbol=&expiration=`; `app/engine/desk_chain.py`,
`frontend/components/copilot/DeskChain.tsx`). Market data comes from Tradier through the options feed, never
Robinhood; `backend/tests/test_desk_chain.py` checks that nothing in it sends anything or reads Robinhood.

- **Expiries** nearest first, today's 0DTE first when listed; third Fridays are marked monthly, and an expiry where he
  holds a contract has a dot. The nearest is shown until he picks another.
- **Strikes:** ten either side of the strike nearest the price (marked ATM), only the primary root (SPXW for SPX).
  Calls and puts side by side when the tab is wide enough, else a Calls / Puts toggle; in-the-money cells are shaded.
  The price line sits between the strikes and moves with the desk's shared ticker (§ Live prices). Without a price
  the window centres where calls and puts cost the same, and says so.
- **Per contract:** bid, ask, mark (the midpoint), spread, volume, open interest, delta and IV (columns drop on a
  narrow tab; the tapped contract's row shows all of them). A spread at or over 10% of the mark is **wide**, in plain
  words with what crossing it costs a contract. A missing bid or ask shows a dash and no mark, never a zero.
- **Marks:** his open journal contracts (Webull out) with their count, the contract a saved plan names (**plan**), and
  a live plan's entry or exit price within half a strike step of a strike (**entry**, **exit**).
- **Quote age:** the read's time beside the price. In the regular session a chain whose last good read is more than
  45 s old is greyed with that time and why; a contract whose older quote side is more than 15 minutes old is greyed
  with its own time. Outside the session it says **Market closed** with the read's time. Fixture mode shows the
  copilot's simulated NBIS chain, labelled; replay shows none.
- **Cadence and budget:** one chain read per expiry through `options_feed.chains` (its cache, its single pass at a
  time, its 24-a-minute share of the options budget's 30). A read serves for 12 s in the session and 5 minutes
  outside; the tab asks every 15 s while it is open and the page is visible in the session, and once a minute
  outside it (answered from the kept read, so at most one chain request per five minutes). With the tab open that is about 4 option-chain requests a minute, plus the stock's quote from the chart
  feed's shared 15-second cache (at most 4 a minute) and the expiry list every 30 minutes. A read the pacing refuses
  answers from the chain already kept, greyed once it ages. `Server-Timing` names `chain_read` and `chain_spot`.
- **Tap a contract:** a row with its numbers and **Check it** (opens Check a call with the contract in the box, e.g.
  "NBIS 11/14 105C"; nothing runs until he taps Check it), **Plan it** (the plan flow with the contract and its mark
  as text he edits) and **Put on ticket** (the newest armed saved plan in that ticker on the same side opens its
  ticket with this contract; a stock or sell-side plan has no option ticket and is not offered). With no such plan
  (since 2026-11-16) Put on ticket starts the plan flow for this contract, exactly as Plan it does, and says so; once
  that plan is confirmed, its card's **Open its ticket** opens the Ticket on this contract (or both legs of a spread)
  with no second pick (§ Ticket). No order path of any kind.
- **Unusual marks:** a contract on the desk's unusual-options list (§ Unusual options) is marked **unusual** on its
  strike, with its volume and open interest in the tooltip. A Feed row opens here on its expiry with the contract
  selected; a strike outside the ten-a-side window widens it (`strike=` on the chain read).
- **Walls:** a line above the strikes reads the shown expiry's walls, flip, max pain and expected move ("Walls 600 /
  615 · flip 607 · max pain 610 · expected move ±4.20 · dealer side assumed"), and the put-wall, call-wall and
  max-pain strikes are marked (§ Walls). A read that is not current is grey with its time and why.

### Walls

**The Charts strike ladder's read on the desk, off by default.** `GET /copilot/desk/walls?symbol=&expiration=`
(`app/engine/desk_walls.py`, `frontend/lib/deskWalls.ts`) answers with the put wall and call wall (most put and call
open interest), the gamma flip (SPY, QQQ and SPX only), max pain and the at-the-money straddle's expected move for the
nearest expiry, or the Chain tab's shown one. There is no second model: it is `options_feed.ladder`, signed, the same
call the Charts ladder makes, so it shares that chain cache, budget and pacing; the stock's price is the chart feed's
shared quote. Never Robinhood, nothing written; a ticker set to Not following answers `none` without a read.

- **Chart:** **Walls** in the Studies menu (off until turned on, then on for every timeframe, remembered in this browser) draws the four as thin
  labelled dashed lines in the ladder's colours and the expected move as a faint grey band. Hovering one says what it is in
  plain words and that the dealer side is assumed (long calls, short puts); a long-press, right-click or price-scale
  tap near one opens the level menu at its price (alert there, plan from it, ask about it).
- **Assumed, never fact:** every hint and the answer's `assumption` say the dealer side is assumed; open interest does
  not say who holds a contract.
- **Stale or missing:** in the regular session a read more than 3 minutes old is `stale`; the chart draws nothing for
  a stale, loading, unavailable or failing read, and the Chain line greys with its time.
- **Cadence:** once a minute while the page is visible, as the ladder; the chart and the Chain tab share one request a
  minute for the same ticker and expiry. Fixture mode reads the simulated NBIS chain (walls 90 / 100); replay none.
  The Chain tab and walls fixtures shift call open interest up and put open interest down so the walls differ; the
  Unusual and Ticket fixtures keep the unshifted chain, so a sandbox contract's open interest can differ between them.

### Unusual options

**Where the volume is piling in, on his own names, without leaving the app.** `GET /copilot/unusual`
(`app/engine/desk_unusual.py`, `frontend/components/copilot/DeskUnusual.tsx`), shown behind the Feed's **Ideas ›
Unusual options** pick and as marks in the Chain tab. Read-only: no ping, no count on the strip, nothing to rate, never
Robinhood.

**A log for later testing.** Each flag (a contract, or a ticker's call or put side) is written the first time it is
seen in a session to `backend/data/desk_unusual_log/<day>.jsonl`, one JSON line with the time of the read and the
numbers shown, so whether unusual activity came before a move can be tested on flags as they appeared. It covers only
the minutes the desk was asking (above), is not read back by the app, and adds no read, ping or screen.
`UNUSUAL_LOG_ENABLED=false` stops the writing; it is on by default.

- **Names:** the underlyings of his open journal trades (Webull out), then his Watching list, at most 12; never a
  ticker he set to Not following. When that setting cannot be read nothing is shown.
- **Rules** (stated in the section's info tooltip): a contract whose volume today is at least 3× its open interest
  (last night's count) and at least 500 contracts (no open interest at all counts); a ticker whose call or put volume
  so far today, on its nearest two expiries after today, is at least 2× its average full day on the same expiries
  over its last 20 recorded sessions (the nightly option snapshots, `app/engine/options_recorder.py`) and at least
  1,000 contracts. Same-day (0DTE) expiries stay out of that comparison on both sides, since the nightly snapshot may
  not list them. A name with fewer than five recorded sessions, or whose read came back short, gets the contract rule
  only, and the section says so. The chain has no trade-side data, so no bid/ask lean is shown.
- **Reads and budget:** each name's nearest three expiries through `options_feed.chains` (the same cache as the Chain
  tab and the chart: a chain read in the last five minutes costs nothing). A pass starts only while the desk asks
  (once a minute while the lab is on) and only in the regular session, one name every 30 s: at most 8 option reads a
  minute (6 once the expiry lists are cached), inside the feed's 24-a-minute pacing. The feed now keeps 20 symbols'
  chains (was 8) so the pass does not push the chart's names out.
- **Honest gaps:** a missing volume or open interest is skipped, never read as zero; a name not read yet or whose read
  failed is named in a grey line; in the session a name read more than 15 minutes ago is greyed. Outside the session
  the last session's list shows **At the close** with its date and its last read time (a desk closed at 10:05 shows
  10:05), kept across restarts in `backend/data/desk_unusual.json`.
  Fixture mode shows invented NBIS contracts, labelled simulated; replay shows none.

### Scanner on the desk

**What the setup scanner found today, without leaving the desk.** `GET /copilot/scanner`
(`app/engine/desk_scanner.py`, `frontend/components/copilot/DeskScanner.tsx`), shown behind the Feed's **Ideas ›
Scanner** pick while the scanner is switched on. Display only: it reads the candidates and paper events the scanner already
saved (as the Scanner page does) and changes nothing about its rules, scoring, schedule or records. Database reads
only: no provider, no Robinhood, no ping, nothing counted as new; read once a minute while the lab is on.

- **Rows:** today's candidates, newest bar first: ticker, setup (opening-range break or VWAP fade, long or short),
  the setup bar's close as the trigger, the stock stop and target, the contract the scanner chose and its rules paper
  status and result, as the Scanner page shows them. A ticker set to Not following is left out (nothing is shown when
  that setting cannot be read); a name he neither holds, watches nor plans is marked **new to you**.
- **Radar too:** a candidate on the same name, day and direction as a Radar setup card is one row carrying that card's
  levels and its own **Plan it**, not a second card.
- **Freshness:** the Scanner page's monitoring line. When the scanner is stale the rows grey and the head says when it
  last judged a bar.
- **Tap a row:** the ticker opens on the desk chart in place with the trigger, stop and target as thin lines (the
  level menu snaps to a line pressed on it, so Plan from here and Alert work at those prices); another ticker drops
  them. Fixture mode shows two invented candidates (NBIS held, CRWV new), labelled simulated.

**Server time (2026-11-12).** Each desk read (every `GET /copilot/desk/…`, the thread header's
`GET /charts/journal/positions/{symbol}/context` and `GET /copilot/symbol/{symbol}`) answers with a standard
`Server-Timing` header: each section's name and milliseconds and the `total`, nothing else
(`backend/app/engine/request_timing.py`; the browser's network panel shows it under Timing). A read slower than 1.5 s
logs one `slow desk read` line naming its slowest sections. The owner-only `GET /copilot/desk/timings` gives, per route,
the p50, p90 and slowest of its last 50 timings since the backend started, each section's p50 and p90 (slowest first),
and the newest ten (`first`: the route's first request since the start, the cold one); it answers while the lab is off.
Within a read, the waits on a provider or the Radar file run beside the journal's sections and beside each other
(§ Where the wait goes); each section still fails on its own, and every figure keeps its own as-of. At startup the
backend reads the market calendar on its own thread (`copilot_desk.warm_at_start`), the one cache nearly every desk read
needs that a fresh process lacks; startup and `/health` never wait for it.

The positions section reads each position's captures, notes, alerts and lots once for the whole book (the `for_trades`
and `positions_for` readers), and the list hands its database connection back while it waits for the position marks.
Measured 2026-12-22 on a made-up 12-position book with instant quotes: `GET /copilot/desk/threads` 330 ms before, 180 ms
after. Not yet measured on a trading day; its slow-read log line and `GET /copilot/desk/timings` show it.

### What an open desk asks

Measured 2026-11-13 in market hours (UX sandbox with live market data, production build, one tab idle on the Chart tab,
2 minutes): 35 requests a minute before, 20 after (17.5 on the Grid with nine tiles, 17 on the Chain tab). Live prices
are 12 of them (`GET /copilot/desk/ticks` every 5 s, § Live prices); the rest:

- **One clock, one request a minute** (`frontend/lib/deskMinute.ts`). The book, session, Watching, what's moving,
  sparklines, Feed, unusual options, scanner picks, armed plans, exposure, saved conversations, data health, the paper
  book and the centre chart each read on mount as before (a cold page never waits on the slowest), then re-read on one shared minute beat
  (`everyDeskMinute`); what they ask during the beat goes out as `GET /copilot/desk/minute?read=…`
  (`backend/app/engine/desk_minute.py`), each read dispatched through the whole app with the browser's own headers and
  answered exactly as its own route would (status and body, its own `Server-Timing` and timings entry), in order. Only
  those reads are accepted (400 for anything else, without dispatching it; the chart id in the characters the frontend
  proxy allows); owner-only; no cache or provider call of its own. A read past 8 s answers 504 for itself and the next
  minute asks again, so one stuck provider never holds the others. A backend without the route (404) gets the reads one
  by one.
- **Feed-only reads wait for the Feed.** Unusual options and the scanner are read the first time the Feed (or the
  Chain, for its unusual marks) opens, not on load, and then join the minute as above. Measured 2026-11-24 on a dev
  build at 375 px: a cold desk made 38 API requests before this change and its server-read on/off, 28 after (42 → 32
  wide): these two reads, and nine reads (the book, what's moving, practice and others) that a cold load sent twice
  while the lab read as off first now go out once.
  The first reads stay separate requests (batching them would hold every piece to the slowest read).
- **Nothing while the page is hidden.** The beat skips; showing the page after a skipped beat turns one at once (one
  request). Before, the Feed, unusual options, scanner and armed plans kept polling a hidden tab.
- The app-wide job dot and Gmail health read once a minute, not every 30 s.
- The Grid and the Tape load their code the first time they open (the desk's JavaScript: 1,413 → 1,382 KB, 429 →
  421 KB over the wire).

Provider calls did not move: Tradier ~15 a minute with one tab and the same with two (every desk shares the server's
caches; 12 are the live prices' one batched quote every 4–5 s), Alpaca news ~1. Before this week's desk builds
(2620deaab, 2026-11-09) the idle desk made 12 requests and ~2 Tradier calls a minute: live prices are the difference.
Cold load did not change (first paint ~50 ms; a usable book ~0.9 s, bound by the book's own read). Main thread 4–5%
busy, no dropped frames, before and after. `frontend/e2e/copilot-desk-load.spec.ts` pins the idle rate (≤ 20 a minute,
the minute's reads only inside the one request) and the hidden page's zero.

### How I use the desk

The desk counts quietly which of its pieces he uses, so after two weeks it can offer to fold away what he never opens
(`frontend/lib/deskUse.ts`, `frontend/components/copilot/DeskUse.tsx`, `backend/app/engine/desk_use.py`).

- **What is counted.** Each piece in `PIECES` has a stable id (centre tabs, Feed groups, chatter, the book's sections
  (Paper, its rules and weekly goals), the strategy books, What's moving, the account line, the health dot, chart studies, Tape and Replay, Ticket actions,
  ⌘K and the desk keys, the phone's tab bar and Feed chip). A tap anywhere inside an element marked `data-use="<id>"` is a tap;
  a tab chosen, the Feed or thread list opened, the palette opened is an open; every 15 seconds while the page shows,
  each marked piece with a box on screen gets 15 seconds. No keystrokes, no message text, no tickers.
- **Where counts go.** They wait on the device (localStorage, by New York day and device size) and are sent to
  `POST /copilot/desk/use` at most once every five minutes, checked on the desk's own 15-second counting tick (which
  sends nothing by itself), when the desk loads and when the page shows again; never while the page is hidden. A
  visible desk always has new seconds on screen, so an open desk saves once every five minutes: about 0.2 requests a
  minute on top of the pinned idle rate (§ What an open desk asks), whose 3-minute window ends before the first save. A
  lost answer after the server saved can count those minutes twice (over-counting only, which never suggests a fold). Daily totals per piece and size live in the app's own `desk_use_day` table;
  nothing goes to an outside service. A failed save keeps the counts on the device, and "How I use the desk" says
  "Counts paused since 10:42" (with those device counts included) instead of showing zeros.
- **How I use the desk** (⌘K, or More → Journal): every piece's last-14-day opens, taps and time on screen and its
  last use, least used first, each with a Fold / Show switch. Safety pieces (the book's positions and working orders,
  Needs you, the health dot, the "at risk now" line under the book's heading) and pieces counted only (the Chart tab, the
  copilot, Ticket actions, the phone's views) say "Always shown"; a safety id in a saved fold list is ignored. While
  the list reads, or if it cannot be read, no numbers show.
- **The suggestion.** Once this device size has 14 calendar days with desk use, one quiet card under the book lists
  the foldable pieces opened at most once and tapped at most once in the last 14 days (and on screen at some point,
  so a book switched off is not "unused"; Watching, which shows plan levels, and How I'm doing, read at a glance with
  nothing to tap, are foldable by hand but never suggested):
  "You haven't opened Grid or Tape in 2 weeks. Fold them?" with Fold all /
  Pick (the view) / Not now (14 days' snooze). Nothing folds without his tap.
- **Folded is one tap away.** A section folds to a slim labelled stub; a dock tab (or the Grid's button), a chart tool (studies, Tape,
  Replay) or Chatter moves into its row's More. One tap shows it for now (nothing saved); "Keep showing" unfolds it.
  A folded tab's key and ⌘K still open it, and ⌘K lists every other folded piece. Folding the Account line ends a
  narrowed book, so no account's positions are hidden unsaid. A folded piece stays mounted while
  hidden, so its reads do not change. Folds are saved per device size (`desk` from 768 px, `phone` below) as the
  `chart_settings` row `desk-folds` (`PUT /copilot/desk/folds`, `GET /copilot/desk/use?size=`).

The copilot does not see folds or counts (no tool change).

### What's working

Where his money comes from and where it leaks, from his closed real trades and his closed paper trades, kept apart
(`backend/app/engine/whats_working.py`, `frontend/components/copilot/WhatsWorking.tsx`). Read only: the journal's
`trade` rows and the paper book's events folded by `paper_book.fold`; no quote, no Robinhood.

- **Buckets.** Call / put / shares (paper also call and put spreads); entry time in New York (before 10:00,
  10:00–10:30, 10:30–12:00, 12:00–14:00, after 14:00); hold (same day, overnight = closed the next weekday, multi-day);
  days to expiry at entry (0–1, 2–7, 8–30, over 30); option type with entry time ("Puts before 10:00"); paper only,
  whose idea it was (mine, copilot, Radar, scanner) and rules followed, broken or unclear. Each reports trades, wins, losses,
  total and average dollars and win rate, over the last 30 days (by close time) and all time.
- **Money.** A real trade's dollars are its FIFO `realized_pnl`, summed as `/stats` sums them (a half-cent total can
  differ by a cent when rows come back in another order; closed or expired; a
  win is above zero, every other priced trade a loss); Webull is left out, as in the paper scorecard. Under 5 trades a
  bucket is too few to judge and never in a top 3. A missing fact (no P&L, close time, expiry or rules check) is
  counted as missing, never as zero.
- **Where it shows.** "What's working ▸" at the foot of How I'm doing (and ⌘K's "What's working") opens the top 3
  buckets making money and the top 3 losing it, REAL beside PAPER, each with its sample
  (`GET /copilot/desk/whats-working`). The real option ticket's "Your record" row adds the paper record for its option
  type entered at this time ("Paper · puts before 10:00: 2W 7L, -$1,140", `GET /copilot/desk/whats-working/record`):
  informational, it never blocks.
- **The Friday paper review** ends with one line written from these buckets, never by the model: the single biggest
  leak in the last 30 days of real trades with 5+ trades, as one change to try on paper next week ("Try: no puts before
  10:00 next week, on paper."). It suggests only; it changes no rule and tunes no strategy book, and it rides the
  review's one ping.

### Data health

Health is said once (since the calm pass): from 768 px the status line along the bottom says it, and the dot at the
left of the desk's buttons shows only while a money source is behind (red, named); a phone has no status line, so its
dot always shows, as below. One dot says whether every source behind the desk is live, so a quiet desk on a bad
morning can be told from a dead feed. A green dot alone when every running source is live ("All live" is its name and
tooltip); red naming it when a source that leaves positions, fills or prices wrong is stale, down or low (the `MONEY`
set: Robinhood, Prices, Fill emails, Phone pings; "Robinhood down", or "Robinhood + 1 behind" when others are behind too, the money
source named first); amber naming any other ("Chatter behind", "2 sources behind"); a grey dot alone when one cannot be
told ("Prices unknown", or "Health unknown" when the read itself failed): unknown is never green. Its accessible name
says the same words ("Data health: Robinhood + 1 behind"). Words show only when something is red or amber, so the top
bar never jumps. A phone shows the dot alone, except when it is red: then the money source's name sits under the dot in
red ("Robinhood", or "Fill emails", the longest, which still fits at 375 px), since a phone has no status line. A tap
lists each source with its state and last good time in plain words, a money source behind in red and any other in amber,
as the dot shows them; a tap on a source says what it affects and, where one exists, the fix
already in the app (Gmail's Reconnect; the Robinhood sign-in steps in docs/robinhood-read-feed.md). No new fix flow. It
reads again a few seconds after the desk opens or comes back into view, once the desk's own first reads have landed.
Under the sources a **Data sync** line opens the Dashboard's Data Sync Center (`DeskSyncCenter` in
`DashboardActions.tsx`, the same drawer and the same actions): run the pipeline or one job, job history, Connect Gmail,
and Rebuild All / Resync All behind their own confirmations (Resync All overwrites imported fills and still asks for the
database's name where the backend requires it). The drawer mounts only while open.

**Retired pages (2026-11-17, drawers added 2026-11-18).** While the desk is home, the bare `/scanner` opens the desk
with the Feed on Ideas › Scanner (`?symbol=` puts that chart in the centre; while the scanner is off the page still
shows, since the desk then has no Scanner tab) and the bare `/radar` opens it on Ideas › Radar; the menu no longer lists
either. Parameterized `/scanner?day=` and `?history=1` open the desk's **Scanner history** drawer (`DeskLogs`), and
`/radar?event=`, `?session=`, `?groups=` and `?log=1` open its **Radar log** drawer (`DeskLogs`), with phone rating
links (`?event=…&rate=…`) still saving the rating once on arrival. ⌘K's **Scanner history** and **Radar log**, the
Feed's "Scanner page →", and Radar card's "Open in Radar" open those drawers in place; no page code is deleted, and
with the lab off both pages show as before. While the desk is home, bare `/practice` also opens the desk (Daily practice, Saved decisions, 9:40 scalp shortlist
history and rules, and Decision replay lab live closed inside the Practice block and in ⌘K, and `Daily Practice` leaves
More → More pages for the owner; `?decision=` and `?practice_run=` links keep working). `/dashboard`, `/charts` and `/daily`
are not retired yet (bare `/dashboard` opens the desk while the lab is on).

The app's navigation (`Nav.tsx`) leads with the desk (Dashboard while the lab is off) and **Proof**, then Charts and
Trades, in the sidebar, the menu and the phone's tab bar. Everything else folds into two groups: **Journal** (Fills,
Daily Review, Analytics; with the desk home, Journal summary and How I use the desk first) and **More pages** (AI provider, Market Lens, Contract Lab, Theses,
Company Research, and Radar, Scanner and Daily Practice while the lab is off). Signals, Jo, Experiments, Advisor review,
Strategy Lab, Level 2 lab, Research Studio and AI Buildout left the menu on December 5, 2026 (unused). No page is removed.

From 768 px the **status line** along the desk's bottom (`DeskStatusLine` in `DeskHealth.tsx`) shows the mode's mark
and whose book, then only what is not fine, in words: a source behind, money first, red when it leaves positions,
fills or prices wrong or a ping with no phone to reach (Robinhood, Prices, Fill emails, Phone pings: "Robinhood behind since 10:31"), amber for the rest ("Self-check
down since 09:31"); a source that cannot be told, grey ("Robinhood unknown"); prices that stopped ticking in the
session ("Prices 10:31:05", amber). With nothing wrong it says so once: "All live", or "Market closed · all fine" when
the Prices row is closed. Its hover is the market's line; a tap opens the same list above it, every source.
**Robinhood is one state** for the book and for health: the book reports its own read's Robinhood state
(`reportBookLive`), and the Robinhood row is behind when either read says so ("The book says stale · as of 16:30"),
so the book's "Robinhood stale" line and the status line never disagree. The dot
and the line share one read (`useDeskHealth`, the `reportLevel2` store pattern): the first to mount starts it, the last
to go stops it, and the line asks for no price of its own (`useHeldTicks` reads the desk's live prices as they arrive).
A phone has no status line; its dot stays its health view. Proof: `frontend/e2e/copilot-desk-modes.spec.ts`.

| Source | Read from | Stale after | Outside its hours |
|---|---|---|---|
| Robinhood | the feed's kept snapshot (`snapshot(kick=False)`: never starts a read) and the order-history pass's last status | three missed refreshes (3 min in market hours, 45 min otherwise); a read under way is "unknown", not stale | read while a desk is open; the order history every 15 min |
| Prices | the live prices' last good and failed read (`desk_ticks.health`) | 60 s while a desk is asking; before its first read "unknown" | closed outside the regular session |
| Level 2 | the Tape's own moomoo session, in the browser | — | off with no Tape session (not an error) |
| Chatter | ApeWisdom's saved state file | 45 min | closed outside market days 6:00–20:00 |
| TradingView | the newest stored alert on a followed ticker | live with one today; quiet with none (none may have fired) | — |
| Fill emails | the Gmail health the nav already shows | its own heartbeat rules | — |
| Phone pings | the ping transport and, with app notifications alone, the devices signed up for Guards | down when no phone is signed up, or position alerts are on with no way to send (a red bar on the desk: the push service can drop a phone, and no ping could say so); off when he muted Guards himself | — |
| Radar | today's recorder passes (read-only) | 3 min | closed outside the regular session |
| Copilot budget | today's API spend against `COPILOT_DAILY_BUDGET_USD` | amber under $0.50 left | resets at midnight New York |
| Self-check | the newest kept open self-check (§ Open self-check) | amber when today's run had a failure | quiet before today's run, naming the last |

`GET /copilot/desk/health` (`backend/app/engine/desk_health.py`, thresholds in its `STALE_AFTER` table) is owner-only,
read-only and rides the desk's minute request (§ What an open desk asks): no poll of its own, no provider call, no
Robinhood call (the desk router hands it the feed's state). A hidden ticker's alert never shows in it. The fixture desk
(the UX sandbox) answers invented rows.

### Open self-check

A minute after each regular open (09:31 on a normal day), the server tries the desk's newest features on the first live
data and sends the owner one Telegram line (`backend/app/engine/self_check.py`, started in `app/main.py` while the copilot
runs on live evidence). Six checks, each on its own thread with a 15-second timeout, so one failing or hanging never
holds the others or the API, and none writes into his books (no paper order, plan, rule record or goal):

| Check | What passes |
|---|---|
| paper pricing | the paper book's own fill price (`paper_book.contract`, `_live_quotes`, `price`: pure, nothing written) for SPY shares and today's at-the-money SPY call, on quotes inside the fresh-quote rule (two quote reads) |
| paper runner | the paper book's minute passed in the last 2 minutes; named off when it is not running |
| replay | option replay's source (`replay_options.trades`) reads the previous session's bars for today's at-the-money SPY call while it is still listed (one timesales read) |
| desk minute | the minute request's dispatcher (`desk_minute.read_all`) answers its investigations and health reads, routed inside the app (both read only the database and kept state: the thread list is left out because it reads quotes and can start a Robinhood read) |
| deep links | a ping's tap (`phone.desk_link`) opens the desk route with only the parameters the desk reads |
| health strip | § Data health reads every source; its amber rows ride the line ("Data: Robinhood down") |

The line: "Self-check 09:31 ✅ all 6 OK" (since December 14, 2026 a fully green run with every data source live
sends nothing: it is kept and shown on the health strip, and job health reads it as delivered), or "Self-check 09:31 ⚠️ 2 of 6 failed: paper pricing (no fresh
SPY quote since 09:28:40), replay (…)" (it buzzes), with the data-health result under it. It goes under its own ping kind,
`self_check`, with a budget of one a day of its own (§ Phone ping policy), never spending another kind's, and only on a
day the market calendar confirms as a session (never a weekend or holiday; with no calendar answer it does not run). The
day is claimed before the checks start, so a restart never runs it twice. Each run is kept in
`backend/data/self_check/<day>.json` (the last 30 days) and the data-health strip shows the newest (amber all day when
today's run had a failure or never finished). At most three Tradier
reads a day, each through the chart feed's single-flight and budget; no Robinhood call (the health strip's existing
reader of the feed's kept state only). `SELF_CHECK_ENABLED=false` switches it off; it is on by default.

### The daily self-test

So he can see how good the copilot is without asking it anything
(`backend/app/engine/copilot_self_test.py`, started in `app/main.py` with a real
model on live evidence). 75 minutes after each session the market calendar
confirms, it asks the copilot two real questions as the desk would, without web
search: one on a symbol he holds, one on a symbol he follows (SPY when there is
none), never a ticker he set to not followed. The symbols and the wordings turn
daily. Each answer is graded three ways:

| Check | By | What it asks |
|---|---|---|
| numbers | code | does every figure trace to something the turn read |
| rule | code | when the evidence shows a position past its cut line, a short-dated loser or a plan's exit gone, is the word anything but Hold, Wait or Draft |
| judge | a second call to the provider in use | 1 to 10 on substance, and any serious error |

The figure check looks for a match in the inputs or a simple calculation.
It cannot establish that two numbers describe the same moment, subject or
unit. The weekly report separates that check from the substantive grade.

The score is ten times the judge's, at most 50 with an untraced figure or a serious
error, at most 30 when a rule was ignored, 0 when the turn failed. An answer the
judge could not grade is counted as not graded. The judge is a model and can be
wrong, which is why the week's lowest answer is shown with its reasons. It never
sends his book to a provider he has not chosen for the copilot.

Sunday at 18:00 New York one ping (kind `copilot_self_test`, one a day) gives the
grade (A from 90, B 80, C 70, D 60) against last week's, the counts, the median
wait, the cost and the lowest answer; a tap opens that answer, kept as a closed
thread with no ticker of its own, so the copilot never reads it back as his
research. A ticker hidden since is never the one named. A day on which every question failed pings that day. The desk's This
week shows the same under Copilot (`self_test` on `GET
/copilot/answer-scorecard`). Its turns (kind `self_test`) are left out of his own
answers, waits and cost there, and are named in `spend_by_day`.

`COPILOT_SELF_TEST_WEEKLY_USD` (default 1) caps a week, Monday to Sunday,
counted from what its calls recorded in `copilot_turn`. A turn may spend only
what is left after setting aside one more model round (70,000 tokens read) and
the grade at the model's prices, and no question starts with less than 5 cents
beyond that (`held_back_usd`), so a dearer model gets fewer questions rather than
a bigger bill. An answer cut off by this cap is not graded. It obeys the monthly
AI budget too. Each
day is one file in `backend/data/copilot_self_test/`, claimed before anything is
spent, so a restart never pays twice. `COPILOT_SELF_TEST_ENABLED=false` switches
it off.

### Notes on Telegram

A message or voice note to the bot that starts with **note** or **idea** (any case; for a voice note, its transcript) is
saved, not asked: no copilot turn and no model call beyond the voice note's transcription
(`backend/app/engine/telegram_replies.py`, `_save_note`). It becomes one entry in that New York day's journal
(`DayJournalEntry`; note is an Update, idea an Idea, so it shows in the day's review under Thoughts) with the words after
the prefix, the time, the known tickers it names (`note_tickers`: in capitals or with a `$`, or a company's name; as a
reply to a ping that names none, the ping's symbol through `ping_symbol`), the symbols open at that moment, and, as a reply
to a ping, that ping's message id and kind, in `context_json` (additive
`alembic/versions/a3c7e1f9b2d4_day_journal_note_context.py`). The bot answers "Saved." (a voice note: "Saved: <the heard
words>", to catch a mishearing). A typed note is saved even while a copilot turn runs; a voice note then gets the busy
reply, as any voice note does.

**Sunday digest** (`backend/app/engine/note_digest.py`, off unless `NOTE_DIGEST_ENABLED=true`; switching it on is the
owner's call): on Sunday at or after 18:00 New York, one ping, "NOTES · week of <Monday>", with the week's note count
(Sunday 18:00 to Sunday 18:00, so no note is counted twice), up to five recurring themes (the tickers named most, then words in two or more notes), how many of the week's sent
position-alert and Radar pings he rated of how many, what holding past the week's position alerts did once a pinged
position has closed (`alert_scorecard.week_cost`: each position measured once from its first alert, as the alert
scorecard measures it, e.g. "Pings: 3 pinged positions closed. Selling at the first ping would have made $1,240 more
(selling then was better on 2, worse on 1)."), the weekly ping scorecard (below), and one "Worth testing?" note quoted (the newest idea, else the newest
naming a theme ticker, else the newest). Written from the rows with no model call, about a dozen lines; a week with no
notes still sends it when it had alert or Radar pings or scorecard lines, and a week with none of those sends nothing. Its own ping kind, `note_digest`, with a budget of one a day (§ Phone ping policy); the week is
claimed through the policy (`new_only`), so a restart never sends it twice. Its tap opens the day journal (`/daily`).

**Weekly ping scorecard** (`alert_scorecard.week_by_kind`): per position-ping type, how many pinged positions he acted
on and what ignoring the rest cost. Acted means a closing fill of the contracts still held within 15 minutes of the ping (`ACT_MINUTES`) or an
Exiting decision logged after it that day; each position counts once per type, from that type's first ping in the
week; the cost is what the ignored, closed ones fetched against selling at the ping's bid, as the alert scorecard
measures it. No-exit-order pings are left out (they ask for an order, not a sale). It is one line per type in the Sunday
digest ("Expires today: acted on 1 of 2. Ignoring 1 cost $450.") and the "Which pings you acted on" card on /proof
(`GET /copilot/desk/ping-week`: the last full digest week and the week so far; read-only, served while the lab is off).

The scorecard leads `/proof` unless a Sunday bill link requests a specific week. Each period shows, for each cut ping that
fired (held an hour, deep red, the line cross, same-day at 1 PM, in that order), the pings acted on out of scored pings
(acted plus ignored), with unscored pings separate. The line-cross ping has been off since December 8, 2026, so the hour
guard and deep red are the ones that normally appear; the other ping types stay in the list below. The dollar difference is actual proceeds
minus selling at the ping on measured, closed positions that ignored the ping. A dash means no comparison.
The expiry and give-back trend below it covers a different population.

When any coverage count is nonzero, the week also shows late cut-line deliveries and their reasons, crosses caught by last trade or
minute bar, and observed minutes without a usable midpoint summed across armed positions. The response window for
a recorded cross starts at delivery. Historical trade prices and bar lows identify the cross minute. The dollar
comparison uses the available bid or mark at the ping, and stays unpriced when delivery was more than two minutes from detection.

**Sunday leak bill** (`backend/app/engine/leak_bill.py`, off unless `LEAK_BILL_ENABLED=true`; the owner's switch): on
Sunday at or after 18:00 New York, one ping whose title is one dollar number, "LEAK BILL · $1,240" (its second line is
the week's result, "Your week: -$620 on 4 option trades.", the realized P&L of the trades it judged, so since December 5,
2026 it is the one weekly message and the Friday week review ping, `WEEK_REVIEW_AUTO_ENABLED`, is meant to stay off): what breaking the
November 24, 2026 edge audit's leak rules cost over the long option trades that closed that New York week (Monday to
Sunday, Webull left out). Each trade's fills are replayed first in, first out against the contract's minute bars: a buy
below cost of a short-dated option (the cut line's own group, `fill_interrupts.short_dated`) is billed what those contracts lost (the rule: do not buy it); the open
contracts are otherwise cut once, at the first regular-session minute an hour or more after the first entry where a
short-dated option is down 30% or more, or from 13:00 for a same-day option bought before noon in a session still open then, and
billed that minute's last trade against what they later sold for (nothing if they expired). Contracts from an add are
billed as the add only, so no dollar is counted twice. Each break is priced on the actual position. A rolled quantity is named as unmeasured and excluded from the dollars. The price is a last trade, not a quote; a short-dated trade held
past the hour with no minute bar where a rule could have fired is counted apart and named, never billed as zero. A week where the breaks paid says
so under a $0 title; a week with no closed long option trade sends nothing. Its own ping kind, `leak_bill`, one a day,
claimed once a week through the policy (`new_only`). Its tap opens `/proof?week=<Monday>`, which leads with that week's breakdown (`leak_bill.breakdown`, `GET /analytics/leak-bill?week=`): the same number and ping text, each rule's trades and dollars, the unpriced trades left out, and the cut line's dollars shown apart (never added to the number), with a note when the number has changed since the ping was sent. It ends with "Did you follow the guards?" (`leak_bill.follow` for the cut line, `leak_bill.size_follow` for the size guard):
for each of the week's trades whose first buy sent a cut-line ping, the recorded cross minute and whether he sold within 15 minutes of its delivery. For trades without a recorded cross,
the first regular-session low through the line after the buy minute and from the entry ping onward establishes a cross.
The close of that bar supplies the price. A sale in the crossing bar with unknown order is counted as “same minute”,
outside acted and ignored. A no-hit verdict requires minute lows through the earlier of exit or session close,
including early closes. A gap is unpriced. The deep-red held-an-hour and 1 PM same-day pings come from the
weekly ping scorecard. This is the evidence for or against an automatic exit: following pings needs no auto exit. No
page, route or stored value.

**Leak-moment replay** (`backend/scripts/leak_replay.py`, an offline experiment, `tests/test_leak_replay.py`): would
Claude have said cut at those minutes? Every long option trade's deep-red cut minute from `leak_bill.bill_trade` (all
weeks, Webull left out) becomes one blinded question. The question has no ticker, no date and nothing after that minute.
It gives the position's cost, mark, drawdown and best and worst point so far, the underlying's move, the time of day,
and his record as it stood then: his closed short-dated trades and how his earlier moments like this one ended. The
trade's own model tag is left out because it was written after the close. Claude (`claude-sonnet-5-5`, through the
Message Batches API at half price) answers cut, hold or add. Scoring uses the bill's own dollars: a cut call is worth
that moment's `saved` and anything else is worth nothing. It is set against always cut (the leak rule) and never cut,
by days to expiry, with moments from 2026-06-01 on reported apart as the held-out set. The default is a dry run (count,
estimate, two sample prompts, no API call). `--submit` refuses over `--max-usd` (default $20) or what is left of
`AI_MONTHLY_BUDGET_USD`. `--collect` records the batch's cost as one `copilot_turn` row so the monthly cap counts it.
The manifest and results go under `backend/reports/leak_replay/`, which git ignores.

### The day plan

Before the open, the desk's left column leads with **Today's plan** (`DayPlanCard.tsx`; also step 2 of Start the day):
a max size (dollars of premium in one option position) and a hard exit time (New York), either may be left out. Saving
is a `day_plan` day-journal entry (the day's newest wins; numbers in its `context_json`), through `GET`/`POST
/copilot/desk/day-plan`; nothing is sized or ordered. With `DAY_PLAN_ALERTS=true` (off by default; the owner's switch),
`app/engine/day_plan.py` runs on the level-alert monitor's loop in the regular session and sends three loud pings, each
at most once: **over size** (`plan_size`, an option position opened today whose premium paid is over the max, one a
position), **exit time** (`plan_exit`, at the exit time with options opened before it still open, one a day, naming
them) and **opened late** (`plan_late`, an option position opened after the exit time). Judged from the journal's
trades (Webull left out), so a fill is judged once it lands there.

### The desk read

When the owner selects a ticker on the desk (a book row, a Watching row, a strip tile) and no conversation about it is
open, the copilot shows a few lines on it without his typing (`frontend/components/copilot/DeskRead.tsx`,
`POST /copilot/desk/read`, `backend/app/engine/desk_read.py`): the Verdict line, where it is against his plan or position
(or "no plan"), what is moving it today, and Changes if, in the `desk_read` job's format (§ Jobs). **Ask more** puts the
read into the message box as a `Context:` line, so the conversation he starts carries it. **Refresh** reads again.

Cost and noise are the point:

- **The wait.** A selection waits 1.5 s before asking, so clicking through the book asks for the name he stops on.
- **Kept per ticker.** A read is kept 30 minutes in the regular session and two hours outside it (never past that day's
  open), in the browser and on the server; a reselect inside that time shows it with its age at once and, after the same
  wait, only confirms it with the server (no model call; a ticker he has since stopped following loses it). A kept read
  that expires while he is still on the ticker is read again (once the page is back in view, if it is hidden); two tabs
  on one ticker share that call. Reads run one at a time on the server, and two requests for one ticker make one call.
- **A small turn.** Two rounds (one of reads, then the answer), at most four reads, a $0.10 spend cap (the desk turn's is
  $0.25), 1,500 output tokens, on the configured model: Haiku 5.5 dropped the Against line and wrote untraceable figures
  in the follow-up eval (§ Follow-up model eval), so no cheaper model has been shown to hold the shape.
- **The same daily budget.** Every read is a `copilot_turn` row (`kind="desk_read"`, `source="desk"`) on
  `COPILOT_DAILY_BUDGET_USD`. A read starts only while two of its caps ($0.20; more on a model dearer than Opus) still
  fit under the day's budget, since the cap is checked between rounds and the answer round runs past it, and the check
  counts a just-finished read whose row is not written yet; otherwise
  the panel shows one grey line ("No automatic read: today's copilot budget ($4.00) is spent.") and the refusal is a
  zero-cost row. `GET /copilot/desk/timings` carries `desk_reads`: today's count, refusals and cost, and the read's own
  line shows the count and cost under it.
- **Never for a ticker he does not follow**, nor when that setting cannot be read; the panel shows nothing.
- **Auto-read off.** The line under the read turns it off (and on) in this browser (`localStorage` `desk.read.v1`); off,
  nothing is asked and one grey line says so.

Expected cost: the job's prompt and tools are about 3,000 tokens (a quarter of the desk's), so a read is about
$0.03–0.05 on Sonnet 5.5 (estimated from the desk eval's $0.06 a case at four times the prompt; no live read has been
measured yet). Twenty different names viewed in a day is about $0.60–1.00; staying on a name past its 30 minutes adds a
read each half hour. Proof: `backend/tests/test_desk_read.py`, `frontend/e2e/copilot-desk-read.spec.ts`.

### The day read

After the close (16:00 New York on a weekday, 13:00 on an early close) the desk's copilot panel opens with four to six lines on the owner's day,
above the day's conversation (`frontend/components/copilot/DayRead.tsx`, `POST /copilot/desk/day-read`,
`backend/app/engine/day_read.py`): **P&L** (realised today by account, then open P&L by account), **Plans** (which
trades had a plan saved before the entry and which did not), **Biggest** (the one trade or decision that cost or saved
the most money and why, in his terms: entry timing, size, held through a level or an alert, exited early) and
**Tomorrow** (one concrete thing to do differently, tied by name to a trade from today), in the `day_read` job's format
(§ Jobs). Nothing to rate and no generic advice. **Ask more** puts the read and the facts it was written from into the
message box as a `Context:` block, so the conversation he starts carries the day report. **Refresh** writes it again.

- **Facts only.** The server builds the day's facts and the model writes from them and the owner context block alone,
  with no tool: the journal's trades closed today (each with its times, premium a share, size, realised P&L and whether
  a plan was saved before the entry, from the plan streak) and those opened today and still open, realised P&L by account
  and its total, the plans saved today, the position alerts sent today with what followed (the alert scorecard's
  figures), open P&L by account from the Robinhood account line the desk already holds (no call: the feed's snapshot
  without a refresh) and today's Robinhood fills the journal does not have yet (the order-history pass's lines in memory),
  marked **provisional**. A trade the plan streak does not track says "plan not tracked". Every dollar figure is
  written in the facts exactly as the read must quote it, and a read that quotes any other figure (rounded, summed,
  invented, from the owner context block, with a k or M suffix, or with its sign flipped) is not shown
  (`day_read.unmatched`); the call still counts.
- **Not following.** A ticker he does not follow is left out of every part, and a read that names one anyway (the owner
  context block can carry it) is not shown. An account holding one shows its open P&L
  from its followed positions only, with no change today; the realised figures leave its trades out, so they can differ
  from the top bar's on such a day.
- **One read a day.** Asked on the first open after the close (the server checks the market calendar's close, so an
  early-close day counts from 13:00) and kept for the New York day, in memory and in `backend/data/day_read/<day>.json`,
  so a reload, a second tab or a restart shows the same read. Once a `day_read` row exists for the day, an automatic ask
  that finds nothing kept writes nothing and offers Refresh: only his tap runs a second read, and only the ask that tap
  starts is sent as a refresh (a tab left open overnight asks the next day's read as an automatic one). A Refresh that
  fails or is refused never hides the day's good read.
- **A day with nothing in it** (no fills, provisional ones included, and no plans) is one grey line, "Nothing to read
  today: no fills and no plans.", and no call; it is not kept, so fills that reach the journal later get their read.
- **A small turn.** One round, no tools, a $0.10 spend cap and 1,500 output tokens, on the configured model (Sonnet 5.5
  by default): no cheaper model has been shown to hold an answer shape (§ Follow-up model eval), so none is used here.
- **The same daily budget.** Every read is a `copilot_turn` row (`kind="day_read"`, `source="desk"`) on
  `COPILOT_DAILY_BUDGET_USD`. A read starts only while two of its caps still fit under the day's budget; otherwise the
  panel shows one grey line ("No read of your day: today's copilot budget ($4.00) is spent.") and the refusal is a
  zero-cost row. `GET /copilot/desk/timings` carries `day_reads`: today's count, refusals and cost.

Expected cost: the job's prompt is about 1,300 tokens, the owner context block and the day's facts a few thousand more
and the answer about 150 words, so a read is about $0.02–0.04 on Sonnet 5.5 (estimated; no live read has been measured
yet). One read a day is under $1 a month; each Refresh adds one. Proof: `backend/tests/test_day_read.py`,
`frontend/e2e/copilot-day-read.spec.ts`.

### The day call

Claude's read of the session, kept as a thread it follows through the day: **risk on**, **risk off** or **mixed**, why,
and what would flip it (`backend/app/engine/day_call.py`, `GET /copilot/desk/day-call`,
`frontend/components/copilot/DeskDayCall.tsx`). It sits at the top of the copilot's column, above Right now, before a
conversation starts. A paper call: it tells him nothing to buy or sell, and it is scored before it earns more.

- **The opening call** at 09:45 New York (once the opening range and VWAP exist): one structured question through the
  selected API (`api_runner.ask`, `kind="day_call"`) from facts the server builds: SPY's regular
  minutes so far (price, VWAP, open, high, low, the 15-minute opening range, the last 30 minutes) from the chart feed,
  and the copilot's regime read (the indices' day from Radar, VIX, the 10-year, today's macro calendar). The answer
  carries one to three **flip checks**, each a number the code can test: SPY's price, SPY against VWAP, SPY from the
  open, SPY, QQQ or IWM on the day, RSP minus SPY (breadth) or VIX, above or below a value.
- **Following its thread** with no model: every minute in the regular session the code checks the latest call's flip
  checks. One that holds for two checks in a row, or SPY moving 0.5% from the last call's price, asks Claude again with
  the day's whole thread (each earlier call, what it said would flip it, and what just tripped); it holds or changes the
  call and writes fresh checks. At most five calls a day, at least 20 minutes apart. The ask runs on a thread of its
  own, so a slow answer never holds the level-alert monitor's pass.
- **Paper score.** After the close each call is scored on SPY from that call to the next (or the close): risk on is
  right when SPY rose, risk off when it fell, mixed is not scored. The line under the call shows the record over every
  saved day ("7 of 11 right over 4 days").
- **Pings.** With `DAY_CALL_PINGS=true` a call that changes sends one silent ping (kind `day_call`, through the
  notification policy). Off by default.
- **Cost and stops.** Every call is a `copilot_turn` row on `AI_MONTHLY_BUDGET_USD`; no key, or a spent month, stops
  the day's calls, and a failed ask waits ten minutes. Expected cost about $0.02–0.08 a call, so at most about $0.40 a
  day (estimated; no live call measured yet).
- **Storage.** One file a day, `backend/data/day_call/<day>.json` (its calls and its score); no table.

Off unless `DAY_CALL_ENABLED=true` (the owner's switch; the server also needs the selected API key). Proof:
`backend/tests/test_day_call.py`, `frontend/e2e/copilot-desk-right-now.spec.ts`.

### Notes on a trade

Each followed position row in the book has a small pen beside its eye, and so does a fresh fill in the book's Orders
group once the journal has its trade (a fill that closed a position: "why I left"). Tapping it opens one text line in
place with **Save** and **Cancel** beside it (thumb-sized, 44 px, on a phone): Save or Enter saves, Cancel or Esc (or
saving nothing) closes, and the desk's keys do nothing while typing there. The dock's Notes tab has the same line. Saved notes show
as short grey lines under the row with their time ("10:42" today, "11/12 10:42" before), newest last, three at most
with "N earlier" above. A fill on a position's own row is that row's trade, so the row's pen covers it. A Robinhood-only
row or a fill whose email is not in yet has no pen until the journal has the trade. The line has the composer's
hold-to-talk mic beside Save (the server's transcriber, else the browser's own recognition): hold, say it, let go, and
with auto-send on (the default) the heard words are saved at once; with it off they wait in the line.

- **Saved with the trade, never as a plan.** `POST /copilot/desk/notes` (`backend/app/engine/trade_notes.py`) writes one
  `TradeCaptureNote` (kind `note`, one line, at most 1,000 characters: a spoken note runs long) anchored as a capture link is: the account and the
  `raw_email_id` of the trade's first entry fill, resolved through the trade's fills on every read, so a rebuild keeps
  it with its trade. When the trade has a plan linked, the note is that plan's too (its `capture_id`), so the plan
  sheets and the Journal show it as any later note; it stays with the trade it was written on if the plan is later
  linked to another. A trade with no plan gets no capture and no link: the note does
  not count as a plan, the plan streak and day report still say unplanned, the companion still adopts it and a plan
  still links afterwards. Notes never change a fill, a trade or its P&L.
- **A fill line finds its trade** by its account (the line's masked number, matched to the journal account's last four
  digits), ticker and contract label (the newest such trade, an open one first), never the same contract in another
  account; `GET /copilot/desk/notes?trade=…&fill=SYMBOL|contract|••last4` returns each trade's notes and each fill line's trade (null
  while the journal does not have it, and a save then says so). One read when the book's set of trades changes; no
  polling, no Robinhood call. Both routes are owner-only and refused while the lab is off.
- **Where else they show.** The day report lists each entry's notes beside it; the copilot's position record carries
  them as the plan's `revisions` (the pack keeps the last two, also for a position with no plan), so its read of that
  ticker sees them with no new model call; the Journal's day page lists notes on that day's trades with no plan under
  "Notes on trades". A ticker set to Not following keeps its notes; nothing new appears in the Feed.

The anchor is two nullable columns on `trade_capture_note` (`account_id`, `source_key`), and its `capture_id` may now
be empty (additive migration `e2c6a8f4b1d9`, no backfill). Proof: `backend/tests/test_desk_trade_notes.py`,
`frontend/e2e/copilot-desk-notes.spec.ts`.

**Voice journal** (`backend/app/engine/voice_journal.py`, off unless `VOICE_JOURNAL_ENABLED=true`; November 30, 2026):
a note on each closed trade at almost no effort, read back once a week against the fills.

- **Close ping.** Each long option trade (every entry a buy to open, Webull left out) gets one silent ping within the
  hour it closes: "Closed MU 11/18/26 100C · -$280", its percent and hold time, and the ask. On Telegram, reply to it
  with a voice note or a line: no `note` prefix needed, the app's own Whisper transcribes, and it is saved on that trade
  as a desk note ("Saved on the trade: <heard words>"). On ntfy the tap opens the desk on the ticker, whose closing fill
  carries the pen and its mic. The ping's Open link carries the position's anchor (`note=`), else the reply is matched
  by the ping's title, so a rebuild between the close and the reply does not lose the trade. Its own ping kind,
  `close_note`, 12 a day, once per position (`new_only`), never held by the quiet window after a cut ping.
- **Tags.** Every desk note on a trade from the last 7 days (the reply, the pen, the mic) is read once by Haiku
  (`api_runner.ask`, the monthly API cap applies; well under a cent a note) with the trade's facts and the most used
  setups and mistakes of the Opus trade tags: `setup`, the `mistakes` the note names, `cut_rule` (followed, broke or
  not said), `why_out` and `lesson`, stored on the note (`trade_capture_note.tags_json`, additive migration
  `a9c4e6f2b8d1`). A failed read stores its error and is never retried.
- **What you said vs what you did.** The Sunday leak bill ends with the week's tagged notes against the rules each
  trade's own fills broke: how often he said he stuck to the cut and the fills agree (naming the ones they don't), the
  breaks he owned, the breaks the note never mentioned, and the mistakes he named. Nothing when no trade has a tagged
  note.

Proof: `backend/tests/test_voice_journal.py`, `backend/tests/test_telegram_notes.py`.

### Real, paper and replay

One mark (`frontend/components/copilot/ModeMark.tsx`) says whose money a ticket, book or figure is, by shape and word,
never by colour alone. Paper is violet and replay the same violet, filled (chosen 2026-11-16), so amber on the desk only
ever means "needs you":

- **REAL**: a solid light chip with the account ("Real · Roth IRA ••8267"); its card has a solid left edge. Every real
  ticket (plan, spread, close at target/stop, close now, roll) opens on it with "you place it in Robinhood · nothing
  is sent"; "Your book" carries it beside its heading.
- **PAPER**: a dashed violet chip, "Paper · not real money", on a dashed violet frame: the paper book, the QQQ overnight
  and momentum books, the paper confirm. On a ticket "Paper trade it" sits in its own PAPER half under a dashed
  divider, below Copy all (in Paper mode the ticket's main action is paper instead, with no half); in the Chain the Paper button is its own PAPER group under the real actions (Check it, Plan
  it, Put on ticket, Make it a spread).
- **REPLAY**: a filled violet chip with the day ("Replay · Fri, Nov 13"): the replay ticket and the Replay practice card.

Where paper and real sit side by side (the paper score line, Progress, the rules followed/broken line, the Friday
review) each side carries its mark. Proof: `frontend/e2e/copilot-desk-rules.spec.ts`, `frontend/e2e/copilot-desk-chain.spec.ts`.

**The mode switch** (since 2026-11-16; `DeskMode.tsx`): **Real | Paper | Replay** in the top bar, each segment in its
mark's look when picked. It is a view only: nothing is sent, and no order, account or book behaves differently.

- **Real**: the desk as it always was.
- **Paper**: paper first without hiding real money. The centre (chart and dock) wears the dashed PAPER frame with a
  "Paper · fills shown" chip on its top-right corner; a plan or spread ticket's main action is paper, **Buy on paper**
  (**Open spread on paper** for a vertical), where Copy all would lead, through the same confirm and with no separate
  PAPER half; the real order follows, labelled REAL, and still only copies. A closing ticket (it closes a real
  holding) is unchanged; the
  top bar shows the paper book's value and P&L since the run started beside the real accounts, each with its mark (a
  tap opens the paper book). The real book on the left stays as it is.
- **Replay**: Replay a past day, the same screen as **R**. The switch shows Replay whenever Replay is open, however it
  opened (R, ⌘K, the copilot, the Practice block); Replay's own header carries the same switch, so its Real or Paper
  comes back in one tap (as Back to live does, selling what is open at the replay clock first).

Real or Paper is kept for this browser (`desk.mode.v1`), as the desk's other choices are; a reload never opens in
Replay. ⌘K has **Paper mode** and **Real mode**; Replay is its Replay place. A phone has the switch at the top of
Positions (its top row has no room), with the paper value under it in Paper mode. The status line along the desk's
bottom starts with the mode (§ Data health). Proof: `frontend/e2e/copilot-desk-modes.spec.ts`.

### Paper

His own paper trading on the desk: trade the way he would on Robinhood, with no money, and see whether he is right. It
is separate from the copilot's shadow book and the scanner's paper trades, and from every real book.

- **Paper from the chart** (Dec 11, 2026: "how to easily do that for me"). The chart head's dashed **Paper** button (phone
  and laptop; on the laptop's Chart seat it moves to the Desk seat) opens the Chain on that ticker in paper-first form:
  a line says "Paper: tap a contract to buy it on paper", and a tapped contract opens its paper confirm at once, above
  the real actions, scrolled into view. So a paper trade is Paper, a contract, an exit, Fill on paper. Paper mode does the same
  whenever the Chain is open. Proof: `frontend/e2e/copilot-desk-paper-quick.spec.ts`.
- **Paper in the book.** His open paper positions sit in the book under the real ones (the phone's Positions and the
  Desk seat; `PaperBookRows`), behind a dashed PAPER divider, and as dashed violet chips after the real ones on the
  Chart seat's strip (`PaperStripChips`): P&L from the desk's live ticks and, for a call or put bought with 3 calendar
  days or less to expiry, its cut line (30% under its own entry), amber once the price is at or under it. A tap shows
  the ticker, whose panel under the chart has Close and Trim. Never counted in the real book's figures.
- **Paper buttons.** "Paper trade it" on a plan's Ticket (one contract or the vertical it builds; its quantity, and the
  plan's thesis, invalidation and target as the note, stop and target), "Paper" on the Chain tab's picked contract or
  spread, and "Paper buy SYMBOL shares" in the Paper section for the selected ticker. A tap reads one live quote and
  shows what it would fill at; nothing fills until "Fill on paper", which re-reads the quote and fills at that moment's.
  The confirm is short (since 2026-11-16): what it fills at, the quantity, Market or Limit and the button. Stop, target,
  note and his rules checklist fold behind one **More** line, which opens on its own when an idea prefilled any of them
  or when he has a tick-box rule to answer (unticked counts as not followed); folded, it still says "· breaks N" when an
  automatic rule breaks. A call or put also asks for its exit, outside the fold (next).
- **The ticket's rules: a size cap and an exit first** (Dec 24, 2026; `paper_book.ticket_rules_on`, switch
  `PAPER_TICKET_RULES`, on unless `false`). Buying a single call or put, from any paper button, card or ping, is refused
  (not warned) in two cases. **Size:** when the order takes what he has in that one contract, open paper positions at
  cost plus working paper buys, over his size cap (`SIZE_GUARD_CAP`, $1,000, the size guard's own); the confirm says the
  most that fits. **No exit:** when it names neither a price of the option itself (`exit_price`) nor a stock-price stop.
  Nothing is prefilled except an idea's own stop; −30% and −50% are one tap. The exit works from the fill with no switch to
  turn on. An option-price exit sells all that is left at the bid on the first fresh quote, checked once a minute, whose
  midpoint is at or under it, so a fast drop fills lower than the exit; a quote wider than 30% of its midpoint counts
  only when its ask is under the exit too, and with no bid it keeps waiting. "Not in the first hour" (`exit_after_hour`)
  holds it until an hour of the session has been held (the cut-line ping's clock), except in the last hour of
  expiration day. A stock-price exit is the close-at-stop/target switch, on from the fill (its target too). It cannot be
  loosened: an option-price exit stays as set, and a stock-price one can move closer but not away, be cleared or be switched off, and once the minute check has seen it hit, no edit to the stop or target calls the sale off; he can always sell sooner. The
  cut-line ping stays quiet for a position whose option-price exit is at or above the cut line. Shares, spreads, replay
  practice and positions bought before this are not covered. It says nothing about which exit is best: on his own past
  trades an instant 30% cut was about a coin flip after costs. Proof: `backend/tests/test_paper_ticket.py`,
  `frontend/e2e/copilot-desk-paper-quick.spec.ts`.
- **The ticket's scorecard** (`paper_ticket_score.summary`, `GET /analytics/paper-ticket`; the "Paper ticket trades" card
  on `/proof`, above the folded evidence). Only positions bought under the ticket's rules, over every live run, so a
  reset neither hides trades nor restarts the count toward 30; one left open by a reset, and one past its expiration that the
  paper desk has not settled, are counted apart. It shows P&L after costs (ask
  in, bid out, $0.65 a contract each way, none at expiry), and from 30 trades on whether the average is two standard
  errors from zero, clustered by entry day over at least 5 of them. **When due:** an automatic sale within 3 minutes of
  the exit coming due is on time. A stock-price exit is due when the bar that touched it completed; an option-price
  exit after the last live quote that did not sell it (above it, or too wide or bidless), which each sale has recorded
  (`not_due_at`) since this shipped; waiting for a live quote counts as late. That moment is kept in memory, so a sale
  after a restart can be unmeasured, as is his own sale on a quote the exit would have sold on. Missed: it settled at or under an exit that never
  sold, or he sold it himself more than 3 minutes after a touch. **Where it landed:** the bid against the option-price
  exit, or the stock at the sale against a stock-price stop. **Against holding:** what each exit or stop fetched less the
  contract's value at its expiration, once that has passed; a fixed yardstick, not what he would have done. Read-only;
  the only outside read is the stock's daily close on an expiration day. Proof: `backend/tests/test_paper_ticket_score.py`,
  `frontend/e2e/proof.spec.ts`.
- **Tell the copilot** (`draft_paper_order`, `backend/app/ai/copilot_paper_draft.py`,
  `frontend/components/copilot/PaperOrderCard.tsx`; Isaac's yes on 2026-11-16). He types "paper 2 NBIS 100c Friday,
  stop 96", "paper 50 shares of PLTR", "close my paper NBIS" or "sell half"; the copilot answers with one card: the
  contract in words, the live price it would fill at (the ask to buy, the bid to sell) and the quote's time, the cost
  and the paper buying power left (closing: what it brings in and the P&L), his stop and target, and **Fill on paper**
  (**Close on paper**, **Trim on paper**), with Edit opening the full confirm prefilled. The tool only drafts: an option
  is matched to what is listed (the options feed's expiration list and that expiry's chain, under its cache and pacing:
  the nearest listed expiry, then the nearest strike), each substitution said on the card, and his contract drafted as
  named, saying so, when the list cannot be read; the price is `paper_book`'s own preview (one quote through the chart
  feed); nothing is stored. A closed market, a stale or missing quote, no buying power or no paper account leaves the
  card with no price and the reason, its button off; a price older than two minutes greys with its time until
  **Refresh price**. Only his tap fills, through `POST /copilot/paper/orders` with one key per card (a second tap or a
  reload records nothing more), `source` mine when he named the trade and copilot when it was the copilot's idea. A
  close or trim names his one open paper position in the ticker (type, strike or expiry pick one; more than one is a
  question). A ticker he does not follow is refused; replay turns have no card; the phone keeps its own Paper it. The
  card keeps its outcome with the conversation (`copilot_investigations`). Proof:
  `frontend/e2e/copilot-desk-paper-card.spec.ts`.
- **Paper it on an idea.** "Paper it" on the desk's ideas opens the same confirm, prefilled from the idea, and goes
  through the same order route and fresh-quote rule: a copilot trade-plan card (its contract, read from the card's
  Contract words such as "Nov 21 100C", its invalidation and target as stop and target, its thesis as the note; a
  long-stock plan papers 10 shares), a copilot ticket card (its contract or vertical), a Radar setup card in the Paper-mode Feed or
  on an opened Radar hit (today's only; its candidate contract, the invalidation as the stop) and a scanner pick in the
  Paper-mode Feed (its candidate contract, the scanner's stop and target). An idea without enough to place an order (no contract
  with a strike and an expiry, a short-stock plan) shows the button disabled with the reason. Each order records whose
  idea it was, `source` `mine` (his own ticket, the default), `copilot`, `radar` or `scanner`, and the idea's id
  (`idea_id`), as fields in the event data (no migration); a position recorded before sources counts as his own. Radar's
  and the scanner's rows name the contract for it (`contract`, from `paper_book.idea_contract`).
- **Paper it from the phone** (`backend/app/engine/telegram_paper.py`). A Radar setup ping whose card names a contract
  and a copilot plan card the bot sends whose contract words name one call or put (or a long share plan) carry
  "📝 Paper it" beside Plan it or Confirm, while Copilot Lab is on and the ticker is followed. Telegram has no confirm
  screen, so the tap places the idea as the desk's Paper it would prefill it (1 contract; a share plan 10 shares; the
  same stop, target, note, `source` and `idea_id`) as a paper market order through `paper_book.open_order`: the same
  regular-session, fresh-ask and buying-power rules. One order per ping: its order key is the ping's (`tg-r-<setup>`,
  `tg-p-<card>`), so a second tap answers with the fill already recorded and reads no quote. The bot replies in the chat
  with one line ("PAPER · bought 1 NVDA 11/20 150C at 3.45 (ask, 10:42 ET) · … · not real money") or the refusal with
  its reason, and a second line naming any rule the entry breaks and any paper-book weekly goal it breaks (trades
  today, most it can lose, the week's rules-followed share). Neither blocks the order. Tick-box rules are kept as not
  answered, reason "Not answered (phone)."
- **Fills on a live quote only** (`POST /copilot/paper/orders`, `backend/app/engine/paper_book.py`): in the regular
  session, each leg bought at its ask and each sold at its bid, and only when both sides of every leg's quote were
  updated in the last two minutes (`setup_scanner._fresh`, the shadow book's rule, against the scanner's
  `MAX_DELAY_SECONDS`). Otherwise it is refused with the quote's time; a closed market, no quote or no usable bid and ask
  is refused too. The quote is one read through the chart feed (its single-flight and minute budget). A spread fills at
  the natural price; a credit spread with no credit there, or a debit spread that costs nothing, is refused. Refused on
  fixture or replay evidence. Each confirm carries one key, so a retried Fill on paper records one fill; orders on a
  run go one at a time (its row is locked until the fill is stored), and a close of more than is left counts only for
  what was left, so two closes racing never make cash.
- **Market or Limit, as on Robinhood.** Every Paper action (and Close or Trim) offers Market (the fill above) or Limit
  with a price, prefilled with the price now. A limit is a day order: placed from 4:00 AM ET until the close on a
  trading day (with the market closed the Paper button offers Limit only), it works until a fresh quote crosses it, the
  close or his Cancel, whichever is first. A buy (or any order that pays: a debit, buying back a credit spread) fills when
  the natural price paid is at or below the limit, at the ask; a sell (or one taking in a credit) when the natural price
  is at or above it, at the bid. A quote either of whose sides is older than two minutes, or from before the open,
  never fills; the order keeps
  working and shows that quote's time. An opening limit holds its most-to-pay (a credit spread: its width less the limit
  credit) out of buying power while it works ("Held for orders"); a closing one holds its quantity, so Close cannot sell
  it twice. A marketable limit is checked once when placed (one quote read, as a market order makes); after that the
  paper runner checks working orders once a minute in the regular session (`backend/app/engine/paper_runner.py`, in the
  API process while the lab is on with live evidence), all of them in one quote read through the chart feed. Working
  orders sit under the account line with their last check and Cancel (`POST /copilot/paper/orders/cancel`).
- **Close automatically at stop/target** (`POST /copilot/paper/auto`): a per-position switch, off by default on shares and
  spreads so whether he kept his stop still means something (a call or put starts with it on: the ticket's rules). On, the first completed regular-session 1-minute bar of the underlying after
  the switch that touches the stop or the target (both in one bar: the stop; the setup scanner's rule) triggers a sell
  of all that is left at the next bid both of whose sides moved after that bar; its grade says "auto". Off, a touch
  closes nothing: each level's first touch is recorded once and pinged. Bars are the desk chart's own cached minute read
  (`chart_feed.today_minutes`), one per watched stock per minute. Known limit: the session's last minute is not judged
  (its bar completes after the close), and an expired contract waiting to settle is not watched.
- **Stop, target and note after entry** (`PATCH /copilot/paper/positions/{position_id}`, `paper_book.set_levels`;
  the Position panel's **Stop / target** and **Note**): only the fields sent change, null clears one. The stop and
  target are stock prices on the same sides as at entry, checked against the desk's newest kept price for the stock (no
  quote read). Recorded as a `levels` event (the newest wins); the fold carries them, so a closed trade is graded against
  the levels as they stood at its exit. A change never fills or closes anything by itself and leaves the switch as it
  is: touches of the new levels count only from the change on (a touch or trigger is keyed to the change), and a
  trigger found before the change no longer sells. A note alone changes neither: a waiting exit still sells.
- **The Position panel on paper.** Tapping a paper position's name in the Paper section shows its ticker on the desk;
  under the chart each open paper position in that ticker has its own panel (`DeskPaperPosition` in
  `frontend/components/copilot/DeskPosition.tsx`), marked PAPER: its P&L, the price now and the stock's change today,
  entry (the stock's price at the fill), stop, target, break-even at expiry for a call or put (the strike plus the
  premium paid a share, less it for a put), days left, whether Close automatically is on and any working paper order;
  then **Stop / target**, **Trim**, **Close** (the Paper section's own close row) and **Note**. No Roll on paper.
- **PAPER pings.** One Telegram message per paper event: a limit filled, an automatic exit, a stop or target touched
  with the switch off (a touch noticed more than 10 minutes after its bar is recorded without one), or a cut-line ping
  (`backend/app/engine/paper_cut_line.py`, switch `PAPER_CUT_PINGS`, on unless `false`): the real book's deep-red rule
  on his own paper options, a short-dated call or put (`fill_interrupts.short_dated`), held an hour of the regular
  session and at or under 30% below its entry, pinged then and every 15 minutes while it stays there (6 a day at most),
  quiet for the day once he sells any of it. Its price is the desk's kept midpoint when under two minutes old, else one
  quote read of those legs; each is a `cut` event (`cut:<position>:<day>:<n>`), so never twice. Each title starts
  "PAPER ·" and each text "Paper, not real money." They go through the notification policy as kind `paper`, with a
  budget of 12 a day of its own (`PING_BUDGET_PAPER`), so they never spend Radar's or the position alerts'; a ticker he
  does not follow stays silent; only in the regular session. A tap opens the desk on the ticker.
- **Chart marks.** His paper entries and exits are marks on the desk chart for that ticker (`kind` `paper`, at the
  stock's price when each filled), told apart from his real fills by shape, not colour alone: his real fills are solid
  arrows, a paper fill a violet square lettered "P" (the momentum paper book's marks are deeper violet squares lettered "M"; the chart
  library draws no hollow marks), below the candle when bought and above it when sold, with "■P paper" in the legend.
- **The account** (`POST /copilot/paper/runs`): he names the starting cash (default $10,000). Cash is the start plus
  every fill's cash; options use the ×100 multiplier; a credit spread holds its width as collateral, as Robinhood does,
  so buying power is the cash less it and falls by the spread's most-to-lose. An order he cannot pay for is refused with
  what it needs. A new run starts fresh cash; every older run keeps its history ("Earlier runs" under Progress).
- **Positions** sit in the Paper section (Practice's paper line, under the book), its dashed violet frame and "not real money" tag keeping it
  apart from real money. The account's value is its cash plus each position's worth at those same prices. Each shows P&L
  from the desk's own live ticks (its legs ride the one ticks read; no new
  polling), else the server's newest kept price greyed with its time, else "No price yet", never a zero. Close and Trim
  read a live quote first and fill at the bid (a leg sold short is bought back at the ask). An option or spread still
  open after its expiration's close settles at intrinsic value from the underlying's regular-session close (the stored
  close, else one daily-history read), 15 minutes after the close; with no close yet it says so and waits.
- **Progress.** One line always (paper and real closed P&L and win rates since the run started); "Progress" opens the
  scorecard: closed P&L (as the journal counts a trade: once the position is fully closed, on its close day; a trim
  waits for the rest), trades, win rate, average winner and loser and largest loss for paper beside his real closed
  trades over the same dates (the journal's `trade` rows, read only, Webull left out), closed P&L by day for both, each
  closed paper trade with its note and how it ended against his stop and target (stock prices: took the target, out at
  the stop and how far past it, out before either, held to expiry). Under the line, once a paper trade has closed, one
  more line splits closed paper P&L, trade count and win rate by whose idea it was (Mine, Copilot, Radar, Scanner;
  `score.paper.by_source`), and each paper position not from his own ticket carries a small source tag. The same read
  carries this week's closed trades, paper and real side by side (`score.week`, from Monday 00:00 New York), which the
  desk's How I'm doing block shows outside the paper frame.
- **Stored apart and append-only.** `paper_run` (one row per run) and `paper_event` (each fill: open, close or expire;
  a position is their fold; and the orders' and switches' own facts: `order`, its fill or one `cancel`/`lapse`, `auto`,
  `touch`, `trigger`, `levels`), additive migration `a7c3e9f1b5d2`, no new table. Nothing here writes fills, trades, accounts, real P&L,
  the shadow and scanner books, calls Robinhood or places an order anywhere. `GET /copilot/paper` is
  one of the desk's minute reads.
- **The copilot reads it** (`get_paper_book`, `backend/app/ai/copilot_paper_book.py`; Isaac's yes on 2026-11-14): a
  compact view of `paper_book.view` and no new math: the account (cash, buying power, value and P&L at the desk's newest
  prices, with their time), open paper positions with P&L and the time of the price behind it (a position with no price
  says so, never zero; one past its expiration says it settles on the desk's next read; the close-at-stop/target switch
  when on), his working day limit orders (one past its close says it ended), the eight newest closed paper trades with his note and how each ended against his stop and target, and the
  scorecard beside his real trades. Each open and closed row and working order carries its `source`, and the score its
  `paper_by_source` split (sources with a closed trade). `symbol` narrows the lists to one ticker. It never places, closes or changes a paper
  order, and neither settles an expiry nor ends a lapsed day order (`view(settle_expired=False)`): it writes nothing. Prices are the desk's kept
  ticks (`desk_ticks.kept_rows`): no quote read and no Robinhood call. Tickers he does not follow are left out of the
  lists and stay in the totals. Desk and Telegram turns get it; it is book context, never offered to research jobs;
  replay says it is unavailable, the fixture serves a simulated book. Paper actions from the copilot, if ever wanted,
  would go through the action cards (`copilot_actions.py`); none exist.
- **My rules** (`backend/app/engine/trading_rules.py`, `components/copilot/DeskRules.tsx`). The desk's My rules line
  (under the day's block, outside the paper frame; Edit my rules) holds his own
  trading rules: up to eight, each in his own words, each with at most one automatic check the app can verify honestly
  (size at most N% of the account; a stop set before entry; no entry in the first N minutes after the open; at most N
  open positions; an option at least N days to expiry); a rule without one is a tick-box he answers. Each save is a new
  `trading_rule_record` row (`kind` `rules`; additive migration `c4e8a2d6f0b3`), and a rule keeps its id across edits.
  The paper confirm (every Paper button, Paper it included) and the Ticket's Copy all show the checklist
  (`POST /copilot/rules/check`, read only, once after a pause when the order changes, never on a timer): each automatic
  check passed, broken with the reason, not applying (shares have no expiry) or "can't check" with why (no size yet, no
  account value, before the open or after the close, not a trading day; never a pass). Unticked tick-boxes count as not followed. A
  broken rule says so in one line and never disables the order. Size is the most the entry can lose (a debit's cost, a
  credit spread's width less its credit), against the paper cash on paper and, for a real order, against the account's
  newest value on the desk's account line for the session (`desk_account_value`, the readings the desk already keeps;
  on a weekend or holiday the last session's, dated; else can't check). Each copied checklist keeps that reading with the masked last four. Open positions are paper positions plus working paper buys, or the journal's open trades for a real order (a
  fill not yet emailed is not counted). Paper keeps the checklist in the open fill's data (`rules`), evaluated at the
  fill (a limit at its fill, with the answers and the rules as they stood when he placed it). A real order keeps it when
  he taps Copy all (`POST /copilot/rules/ticket`, a `ticket` record keyed to the saved plan), and it is matched to a
  real trade only through that plan's own capture link or the position companion's adopted trade; the rest are counted
  as unmatched (or still open), never guessed. Under the score line, one line splits closed trades with every rule
  followed versus any broken (P&L, win rate / trades; unclear ones counted apart, trades entered before he had rules
  left out; inside My rules), for paper and for matched real tickets; a tap opens the split per rule (`score.paper.rules`,
  `score.real_rules`). The copilot's paper read carries each row's `my_rules` (outcome, broken and can't-check rules
  with reasons) and the score's `paper_by_my_rules` / `real_by_my_rules`; no tool changed.
- **Weekly goals** (`backend/app/engine/weekly_goals.py`, `components/copilot/DeskGoals.tsx`). One or two goals for
  the week, set in seconds from a small "Set this week's goals" control inside My rules (with none set, only that
  control shows): follow all my rules on N% of trades, max loss per trade $N, no more than N trades a day, each about his
  real trades (the default) or his paper book. Only kinds the data can measure; the rules goal is offered once he has
  rules. `PUT /copilot/goals` saves the list as a `trading_rule_record` row (`kind` `goals`; the rules table, no
  migration); the newest is the list and carries over week to week until he changes or clears it. `GET /copilot/paper`
  carries `goals`: his goals and progress over Monday to Friday New York, computed, never typed, as one compact line
  ("This week: max loss $220 (goal $300) ✓ · …"; ✓ met so far, ✗ missed). Real counts the journal's trades (Webull
  left out): a loss in the week its trade closed, a trade on the day it opened; rules followed counts trades opened that
  week whose copied Ticket checklist links to them through the saved plan (as § My rules), trades without one counted
  apart, never guessed. Paper reads every live run's positions and each entry's checklist. When the Gmail fill feed is
  down (`gmail_health`) the real side is grey with the last import's time and never ticked; an unreadable source is
  grey with why. On a weekend the line names next week's goals with nothing measured. The Friday review card's Goals
  row (`review.goals`) is the goals in force when that week ended, measured over it. Counts and dollars only, never a
  ticker; no ping, no quote, never Robinhood.
- **The strategy books** (`backend/app/engine/strategy_books.py`): `get_paper_book` with `book: "strategies"` reads
  the QQQ overnight and QQQ intraday momentum paper books from their own files (no provider call): finished nights or
  days, total and average in bp and in $ at each book's stake, win rate, the backtest's number per night or day with
  roughly the fewest live results before an average like it could be told from zero (a smaller sample reads "too few
  to judge"), the last trade, missed days
  with their reason and records missing from the last two weeks. A book with no file reads "no records", never zero;
  nothing suggests a rule change. Offered only when he asks about those books.
- **How am I doing?** A chip at the top of the Paper section (`components/copilot/PaperReview.tsx`) sends that question
  to the copilot, which reads `get_paper_book` and answers from its figures.
- **The weekly paper review** (`backend/app/engine/paper_review.py`, job `paper_review`): after Friday's close (16:45
  New York on the week's last trading day, per the market calendar), on the level alert monitor's loop while the lab is
  on, one no-tool turn on the day read's pattern (§ The day read: its runner, cap, output limit, budget headroom, figure
  check and hidden-ticker check) compares the week's paper trades with his real ones from the week's facts: each paper
  trade closed this week with its note, stop, target and how it ended, the paper positions still open, the week's paper
  and real scorecards and his real trades closed this week. Four to six lines: Week, Worked, Stops and targets, Next
  week. Below it, one line per QQQ strategy book (the week's result, the running total, live against the backtest with
  the "too few to judge" read; `strategy_books.week_lines`), written from the books' rows, never by the model.
  Skipped with no call in a week with no closed paper trade, unless a strategy book has records: then the review is
  just those lines, still with no call; a review quoting a figure the facts do not hold, or
  naming a ticker he does not follow, is not shown. One turn a week on the shared daily budget (`kind="paper_review"`).
  Kept in `backend/data/paper_review/<friday>.json` (eight weeks) and carried by `GET /copilot/paper` as `review`, shown
  at the top of the Paper section with its date until the next one. One Telegram (else ntfy) ping, `PAPER REVIEW · week
  of <Monday>`, with its own daily budget of one (`PING_BUDGET_PAPER_REVIEW`), so it never spends Radar's or the
  position alerts'; sent at most once (the kept file says `sending` before the send; a send that may have landed is
  `unknown`, never resent; one not sent within two hours is `expired`).

Proof: `backend/tests/test_paper_book.py`, `backend/tests/test_paper_orders.py`, `backend/tests/test_copilot_paper.py`, `frontend/e2e/copilot-desk-paper.spec.ts`,
`frontend/e2e/copilot-desk-paper-review.spec.ts`, `backend/tests/test_trading_rules.py`, `frontend/e2e/copilot-desk-rules.spec.ts`,
`backend/tests/test_weekly_goals.py`, `frontend/e2e/copilot-desk-goals.spec.ts`.

### Paper home

The owner's ask on 2026-11-17: paper trading that feels like Robinhood. Opening Paper (`DeskPaper`) shows:

- **The account's value, big, with its graph** (`PortfolioGraph`): the desk's live `paperValue`, the change over the
  picked range (1D / 1W / 1M / All) and the account's value over time from `GET /copilot/paper/equity`
  (`backend/app/engine/paper_equity.py`). The paper runner's minute records one point a minute in the regular session
  (`paper_equity` table, insert-only): cash plus every open position at the prices it judged with (a challenge run: the
  prices its limits were judged with), the same sum as `paperValue`. A minute with a missing price is a gap and one on a
  price older than two minutes is grey; never a zero. No market-data call of its own. 1D's change is from the last point
  before the day; a range the run began inside is from the starting cash. During a $10,000 challenge the challenge's
  status line sits under the change. Cash and buying power follow on one small line.
- **One card per open position** (`PaperPositionCard`): its value now, how many at what average, today's change (all of
  it when opened that day; shares from the previous close; an older option's is left out, never guessed) and the total
  return. Tapping a card opens the order sheet (`PaperOrderSheet`, a bottom sheet on a phone): Sell all or Trim, Show on
  chart, Market or Limit, and the review.
- **Swipe up to submit** (`SwipeToSubmit`): on a touch screen the sheet's and the Paper button's Fill and Place limit
  are a swipe up; with a mouse or reduced motion, a plain button. A fill buzzes briefly where the browser vibrates
  (`fillBuzz`; iPhone Safari does not).

Proof: `backend/tests/test_paper_equity.py`, `frontend/e2e/copilot-desk-paper.spec.ts`.

### Paper challenge

The owner's choice on 2026-11-17: paper trading with real stakes (`backend/app/engine/paper_challenge.py`). **Start
$10,000 challenge** in the Paper section (or the Paper button's first start) begins a run with a +10% profit target, a
daily loss limit of 3% of the start-of-day equity (open P&L included), and a max drawdown of 8% from the run's peak
equity.

- **Equity** is cash plus open positions at the desk's newest prices, judged only while every held price is under two
  minutes old (a flat account always). A stale price is never read as zero; the desk line goes grey with its time.
- **Daily lock.** At or past the limit (exactly at it counts), every paper open is refused (button, ticket, limit,
  copilot card, Telegram Paper it) until midnight New York of the next trading day; working opening limits are canceled;
  closes stay allowed, and a reset cannot start a new run until it lifts. One PAPER ping says so, in the paper ping
  budget.
- **Fail.** At or past the drawdown the run fails: no more opens on it and no new paper-book run for 7 days (Paper
  replay's practice days are separate and stay open).
- **Pass.** At or past the target without a fail the run passes: a milestone; a new run can start at once.
- **Record.** Each run keeps its result on the Progress scorecard ("Run 3 · failed Nov 21 · −8.1%"); a reset over a
  running challenge is kept as abandoned. Everything is append-only `paper_event` rows (no migration).
- The start of a day is its first fresh reading: the cash when flat, else the first fresh valuation after the open, so an
  overnight gap counts toward the drawdown but not toward that day's limit.

### Paper replay

Paper trading on a past day, any time (nights and weekends included): "Replay" on the desk chart
(`frontend/components/copilot/DeskReplay.tsx`, `backend/app/engine/paper_replay.py`, routes under
`/copilot/paper/replay`, all owner-only).

- **Pick a day and a ticker.** The last 20 trading days (the market calendar's early closes kept); the ticker defaults to
  one he traded that day, else the desk's selected one, else one he watches, never one set to "Not following". The
  day's minute bars come from the Charts history store (`chart_history`: Alpaca SIP, raw, stored on disk once read, its
  own budget and lock), never Tradier or Robinhood. A day whose bars cannot be read is greyed out with the reason.
- **The clock.** The chart starts at 9:30 ET with the premarket and nothing after; Play, Pause, 1×/5×/20×/60× (60× is a
  replayed minute a second) and one bar. Only bars that ended by the clock are drawn. While it runs the live desk is
  hidden behind a violet `REPLAY · <date> · <time> ET` badge (its keys off, the copilot hidden); Back to live puts it
  back exactly as it was, since it stays mounted underneath.
- **Real money never hides.** One line across the foot of Replay's header (`ReplayLiveLine.tsx`), marked REAL: "3 open ·
  +$1,420 · 1 near stop · 1 order working" (the phone value block's own count, `bookRead`), the Needs-you strip's first
  item when one is active, and the money source behind when the Data health dot would be red ("Robinhood down"). A tap
  opens a read-only list of the real positions (P&L and tag) and Robinhood's working orders: no button, nothing sent;
  Back to live to act. It covers every account (the account line's pick does not narrow it) and never a ticker set to
  "Not following". It reads nothing of its own: the hidden live desk keeps its minute reads (the thread list's rows and
  feed, the session, the one health read) and the live prices it already asks for (`useHeldTicks`), and the line shows
  those. When the newest read fails, or the server could not read the positions, the line says "Positions could not be
  read · as of 11:00 AM" (the last good read) instead of any count, P&L or "No open positions", and its list shows
  neither positions nor orders until a read succeeds. A P&L with a price no longer live is greyed, as the book greys it.
  A redo still hides the real trade being redone: the line shows open positions and working orders, never fills.
  Proof: `frontend/e2e/copilot-desk-modes.spec.ts`.
- **Fills: shares.** A market order fills at the newest finished regular-session bar's close plus an assumed
  half-spread to buy (less one to sell): the spread is assumed 0.05% of the price, each half rounded up to the cent,
  and the confirm says so. A bar more than two minutes old is no price.
- **Fills: one call or put** (`backend/app/engine/replay_options.py`, `GET /copilot/paper/replay/options`). There is no
  stored past chain, so the picker derives candidates: expirations from the standard calendars (each Friday, the
  Thursday before when that Friday is a market holiday, the monthly third Friday, and every trading day for SPY, QQQ and
  IWM) and the six strikes nearest the stock's price at the clock on the usual grid ($0.50 under $25, $1 to $200 and for
  SPY/QQQ/IWM, $2.50 to $500, $5 above), plus any strike he names. Each candidate's own 1-minute trades for the day
  (Tradier time and sales on the OCC symbol, the Contract chart's read) are read lazily: only when he picks a type and an
  expiration, one contract at a time as a background chart-feed read (its single-flight, four places and 60-a-minute
  budget), at most 12 new reads a minute (the rest wait, labelled), kept in memory since a past day never changes. Only
  contracts that have traded by the replay clock are offered, each with its last trade by then; one that trades only
  later that day is not offered, so the picker gives no hint about the rest of the day. A market order
  fills at the contract's trade bar for the minute just ended: its close plus an assumed half-spread (half that minute's
  high−low range rounded up to the cent, at least 1¢ and 0.5% of the price) to buy, less it to sell, ×100 a contract; the
  confirm shows the bar, its range and the rule ("est. spread ±$0.06, from half that minute's range"). A minute the
  contract did not trade refuses the order with its last trade's time. Spreads are not replayed. Tradier keeps about the
  last 20 days of minute history, so on an older day (or with Tradier not connected) options are off with that reason
  and shares still replay. Never Robinhood.
- **Limits, stop and target** use the live book's rules on the replayed bars, one bar at a time: a buy limit fills on
  the first bar whose low plus the half-spread reaches it (at the limit, or at the bar's open plus the half-spread when
  lower); stop and target are judged on finished bars after the fill's minute, a bar touching both is the stop; with
  "Close automatically" on, the touch sells at the next bar's open less the half-spread, off it is only recorded. At the
  replayed close working orders lapse and everything is sold at the last close; Back to live sells at the clock's price.
  The run's clock never goes back. For an option: a limit is a premium and fills only on a minute the contract traded
  (with the half-spread known at that minute's open: the previous traded minute's); stop and target are stock prices, judged on the stock's bars, and an
  automatic exit sells at the open of the contract's next traded minute; at the replayed close an option expiring that
  day settles at intrinsic value from the stock's last bar, any other sells at its last trade less the half-spread.
- **Its own runs.** Each replay is a `paper_run` with `kind` `replay` and `replay_day` (migration `7f3b276ac082`), on the
  paper book's own events and fold; `paper_book.current_run` reads live runs only, so replay never mixes with live paper
  or real trades. "Replay practice" (Practice's Replay line) scores every replay apart: P&L, win rate, and each trade with
  its day, the instrument (an option by its contract), how it ended and its note.

Proof: `backend/tests/test_paper_replay.py`, `backend/tests/test_paper_replay_options.py`,
`frontend/e2e/copilot-desk-replay.spec.ts`.

### Redo a real trade

Trade one of his own closed real trades again on Replay, without seeing what he did, then compare
(`backend/app/engine/replay_redo.py`, the redo mode of `DeskReplay.tsx`, routes `/copilot/paper/replay/redo`, all
owner-only).

- **Where.** "Redo in replay" on a closed trade's page (`/trades/[id]`, `redoHref`: `/copilot-lab?redo=<trade id>`,
  read once and dropped from the address), and "Redo my worst" in Replay's day picker: his five biggest real losing
  trades opened on one of the days Replay offers, Webull and not-followed tickers left out. The desk book and the day
  report list no closed real trade, so neither carries the button.
- **The plan** (`GET /copilot/paper/replay/redo?trade_id=`): the trade's New York day and ticker, starting at the open or
  15 minutes before his first entry (refused with the reason when that is before the open), and its call or put
  preselected on the ticket when options replay that day; outside option replay's window it is shares with that reason.
  Nothing about how the trade went (fills, notes, P&L) is in it. A trade still open, or one from today, is refused.
- **No peeking.** While the redo runs the live desk is hidden as for any replay, the replay chart draws only his replay
  fills and bars up to the clock, and the badge says "your real trade hidden".
- **The link.** A redo is an ordinary replay run (`POST /copilot/paper/replay/redo`) plus one `redo` event on it carrying
  the original trade's id and where it started (no schema change; the fold ignores it). Its trades show `source` `redo`
  and `redo_of` in the run view and the replay scorecard, for a later "redos vs originals" line. The `trade` row, fills
  and FIFO are only read.
- **The comparison** (`GET /copilot/paper/replay/redo/compare?run_id=`), shown when he presses End redo and compare
  (what is open sells at the clock, as leaving does) or the replayed day closes: entry, exit, most held at once, time
  held and P&L for the real trade (its journal row; an option's per-contract prices shown a share, as the paper book's
  are) and the redo (its closed trades, prices size-weighted; shares and options together have no one price or size),
  the difference (redo less real; skipping counts as $0), and one line of what changed built from those facts: skipped
  it, shares instead of the option, entered or exited earlier or later (5 minutes or more apart), smaller or bigger
  size, sold the same day when the real one was held overnight. No AI.

Proof: `backend/tests/test_replay_redo.py`, `frontend/e2e/copilot-desk-redo.spec.ts`.

## Chatter

Buzz from r/wallstreetbets and NYT business headlines, behind the desk Feed's own **Market › Chatter** pick
(`backend/app/engine/chatter.py`, read through `GET /copilot/desk/feed` as its `chatter` block). Isaac asked for it;
his own trade audit says unplanned entries lost the money and buzz is where those start, so it is fenced:

- Only behind the **Chatter** pick: never in Mine, Ideas, Market's news or All, never in a symbol's story, never counted
  as new, never on the home view or the Needs-you strip, never a phone or Telegram ping. The filter appears only while
  at least one source is on and has rows; under it, a source that cannot be read or has nothing yet is named in one
  line. While no source has rows nothing about chatter shows anywhere. `chatter.sources` names each source's state: `on`, `stale`, `not set up` or `unavailable`.
- A chatter row's only actions are **Ask the copilot** (the row, quoted, in the box unsent) and the outbound link,
  which opens the subreddit's search or the NYT in his own browser. No Plan it, no Open in Charts, no countdowns, no hype relayed as a
  headline. Facts and counts; nothing tells him to buy, sell or hold.
- Third-party text (headlines, summaries) and counts are data shown as data. None of it enters the copilot's owner
  context, no model reads it in the background, and a ticker set to not followed is left out here too.

**r/wallstreetbets.** Reddit no longer gives self-service API access, so the counts come from ApeWisdom
(apewisdom.io), a free third-party site that counts ticker mentions on Reddit; no key and no account. Every 15 minutes
on market days, 06:00–20:00 New York, the reader makes one call to its public wallstreetbets page
(`https://apewisdom.io/api/v1.0/filter/wallstreetbets/page/1`, the top 100 tickers by mentions): per ticker, its mentions
in the last 24 hours, its mentions in the 24 hours before, its rank and its rank then. Only the app's known symbols
(Radar's universe, his traded tickers, SPY/QQQ/SMH) are kept, as numbers (no company names, no post text), in
`backend/data/chatter/wsb.json` (no table); each pass replaces the last. ApeWisdom states no rate limit or terms for its
API; one call per 15 minutes is the whole load. It could stop if Reddit closes its access in 2027, and the screen says
so. Only an error's type is logged or saved (an HTTP error's text could hold a request URL with the NYT key), and a
failed read waits the full 15 minutes even when its state cannot be saved. Rows:

- **Buzz**: a ticker named at least 10 times in the last 24 hours and at least 2× the 24 hours before ("NBIS: 312
  mentions in the last 24h, 6.5× the 24h before (48)"), or not counted the day before ("none counted the 24h before",
  ranked by its count). Detail: its rank change ("Rank 3, was 14."). At most five, highest multiple first; the same
  tickers show as chips (ticker and multiple) at the top of the filter, outlined when he holds the name, with one line
  under them: "Last 24h vs the 24h before. Counts from ApeWisdom, a third party; may stop in 2027 if Reddit closes its
  access." Its link is the subreddit's search for the ticker, in his own browser.
- **Stale or missing**: counts older than 45 minutes (no read since, a failed read, after hours, a weekend) stay on
  screen grey with their time ("As of Fri 19:45, not updated since."; `chatter.sources` reads `stale`, or `unavailable`
  after a failed read); older than four days they are not shown. With no counts at all nothing shows. A count is never
  shown as zero.

**NYT.** Every 15 minutes, 06:00–22:00 New York, every day: the public Business and Economy RSS feeds, or the official
Top Stories API (business section) when `NYT_API_KEY` is set. Headline, the feed's own summary, time and link, at most
eight from the last 36 hours, tagged **NYT**. No article page is ever fetched and no subscription login is used.


### QQQ overnight paper book

The one market rule that passed its registered test ([result](../research/notes/qqq-overnight-2026-11-14.md)),
recorded live with the test's own fills before any money (`backend/app/engine/overnight_book.py`). On each full session
(the market calendar's close at 16:00; none on early closes) the first monitor pass at or after 15:59:00 buys QQQ at the
ask of a fresh quote; the first pass at or after 09:30:00 in the next regular session sells it at the bid. Fresh means
bid and ask both updated within 60 seconds. A 15:59 it tried on a calendar-confirmed full session with no fresh quote
before 16:00 records the night as missed; a 15:59 it never saw (switched on or restarted later) leaves no row. An exit
that cannot fill asks again once a minute through that session, never sells after hours, and no new night starts until
it is sold. A sale after a whole session passed (the book off or the process down that long) is recorded missed with a
note and never counted (December 14, 2026: a Dec 4 night sold Dec 11 read as one -333 bp night); the QQQ intraday book
likewise never counts a `late close`. Normally one to three quote requests at 15:59 and one at the open, its own SQLite file (`OVERNIGHT_BOOK_PATH`), no migration, no messages, nothing
placed. Run by the level alert monitor when `OVERNIGHT_BOOK_ENABLED=true` (the owner's switch; off by default).

The desk shows it as a line in Practice, opening in place (`frontend/components/copilot/DeskOvernight.tsx`, read through
`GET /copilot/desk/overnight` on the desk's minute request): holding or flat, the running nights, average in basis
points and dollars on $10,000 a night, missed nights, the last five nights (a sale after 09:35 is marked late) and the
backtest's +4.2 bp a night beside it. Hidden while switched off and empty; a failed read says so instead of showing old
rows.


### QQQ intraday momentum paper book

The intraday rule that passed its registered exam ([result](../research/notes/qqq-intraday-momentum-2026-11-14.md)),
with the exam's chosen settings, recorded live at 1x before any money (`backend/app/engine/intraday_momentum_book.py`).
On each full session (the calendar's 16:00 close; none on early closes or without the calendar) it checks QQQ on the hour
from 10:00 to 15:00. The noise band is max/min(the 09:30 open, the previous session's official close from the Tradier quote) x (1 +/- 1.25 x the average move from
the open to that hour over the previous 60 sessions). Flat, it goes long above max(upper band, VWAP) and short below
min(lower band, VWAP); held, it closes when the price crosses back through that level, and only the opposite side can
open at that check. Anything open closes at 15:59. Decisions use the close of the minute before the check from the chart
feed's QQQ timesales; fills are a fresh Tradier quote (the ask to buy, the bid to sell). A check not reached within five
minutes is recorded as missed; a position left open by an outage closes at the next session's first pass, marked late.
The 60-session history starts from `intraday_momentum_seed.json` (the study's SIP bars, to 2026-11-13) and each finished
session adds its own moves. Its own SQLite file (`INTRADAY_MOMENTUM_BOOK_PATH`), no migration, no messages, nothing placed.
Run by the level alert monitor when `INTRADAY_MOMENTUM_BOOK_ENABLED=true` (the owner's switch; off by default).

The desk shows it as a line in Practice under the overnight one (`frontend/components/copilot/DeskMomentum.tsx`, `GET /copilot/desk/momentum`
on the minute request): long, short or flat now, finished days (a checked day with no trade counts as 0, as in the exam),
the average in basis points and dollars on $10,000, missed checks, the last five days and the exam's +4.4 bp a day.
Hidden while switched off and empty; a failed read says so instead of showing old rows.

Both QQQ books show unrecorded windows on the folded Practice line, with the latest missing date in the expanded section.
The coverage check uses the last 14 calendar days, starting at the first saved live receipt, and the existing cached
market calendar. It counts elapsed windows on confirmed full sessions, reports unavailable calendar coverage in the
expanded section, and leaves paper returns and fills alone.

On the desk chart, QQQ on 2m and 15m only, the same read's `today` (`today_view`, from the book's own records) draws
today's noise band as two thin violet lines stepping at each recorded check, the checks still ahead faint and dashed
(today's 60-session window over the anchor today's first check implies), and the paper entries and exits as violet marks
lettered M (`frontend/lib/deskMomentumBand.ts`). One chip, "Momentum band · paper", toggles it (on by default, one
choice for both timeframes, kept in the browser) and shows the band at the crosshair. Nothing, chip included, when the
book is off, has no check today, the read fails or its day is not the chart's latest day.

### Paper proving ground

Every candidate idea source paper traded on one fixed bracket, with a leaderboard by source
(`backend/app/engine/proving_ground.py`, Isaac's ask of November 24, 2026). Sources: Radar setup cards with a candidate
contract (needs `RADAR_SETUP_CARDS`), the `conditional` opportunities of the day's newest Jo morning brief (entered from
9:45; the brief has no direction field, so a trigger or reason saying put, short, fade, bearish or breakdown is a put
and anything else a call), and the 9:45-10:00 window of the [October 21 audit](../backend/reports/behavior_audit_2026-10-21.md)
as a rule: at 9:45 MU and NBIS each in the direction of their move from the open. Jo picks and the rule take
`radar_setup.pick_contract`'s contract (nearest expiration 3-10 days out, about 0.35 delta, liquid), at most two picks a
minute.

Two more sources test what the November 25, 2026 Radar audit left open: on the stock a Radar flag is a coin flip, the
option round trip cost more than the small lean in following a flag, and nobody had split the flags by whether the move
had a reason. Both follow a Radar stock flag (ahead of or behind SPY or its sector), the first per stock a day, and
only within 3 minutes of it: an idea not picked and entered by then is written down as unresolved, never entered late.
`radar_flag_news` takes the flags whose first headline check (`radar_news`, the 24 hours before the flag) found a
headline, on the usual contract. `radar_flag_far` takes every flag on `radar_setup.pick_far_contract`'s contract: the
nearest expiration 21-45 days out, about 0.60 delta, spread at most 5% of the mid, open interest at least 500. Its
note keeps the headline status (filled in afterwards when the trade was taken before the check), so the with and
without halves can be compared later. `radar_flag_far` takes no new trades since December 14, 2026
(`proving_ground.RETIRED`): 86 of its 89 rows were unresolved for want of a contract inside those limits. The flags stay silent on the
phone and neither source sends a ping. They need Radar recording (`RADAR_ENABLED`, `RADAR_STORE`); the Radar file is
read read-only.

The bracket, the same for every source: out when the contract's bid is +20% over the ask paid, or 15% under it, 60
minutes after the entry, or 5 minutes before the close, whichever comes first; nothing is held overnight or into expiry,
and nothing is entered in those last 5 minutes.
Entries are the ask of the first quote whose bid and ask both updated after the idea (none within 2 minutes:
unresolved); exits the bid of the first fresh quote at or after the condition; $0.65 a side; the bracket is checked once
a minute, so it fills at that minute's bid, never at the bracket price. A pessimistic result at twice the spread is kept
beside it. A trade that got in but never saw a fresh exit quote is closed after its session at the last bid
seen (zero if none), so it still counts.

A source **graduates** when its record is too good to be luck (`proving_ground.judge`); until then its phone pings are
not sent (`radar_alerts.proven`, since the November 25, 2026 ping review; before it they went out titled `PAPER · …`,
`proving_ground.label`). Only Radar setup pings exist today; Jo's brief and the 9:45 rule send no
trade pings, so for them graduation shows on the board only. The rule:

- Each trade counts as its return on the premium paid, and one session's trades are added into one number, because
  trades taken the same morning move together and are not separate evidence.
- The score is the average session over its standard error. It must reach 3.2 on at least 20 sessions and 40 closed
  trades, and the dollars at twice the spread must be above zero too.
- The record is judged at every tenth session only, on the sessions up to that one, and a session counts from the day
  after it, so watching the board gives luck no extra chances. A graduated source whose score falls under 3.2 at a later review says `PAPER` again.

The bar covers all the sources at once: if every source only broke even after costs, the chance that any one of them
graduates within a year of sessions is about 5% (simulated in `tests/test_proving_ground.py`, which fails if a source is
added without raising the bar; it rose from 3.0 to 3.2 when the two Radar flag sources made five). The earlier rule, 40 closed trades net above zero, passed a break-even source about
half the time at trade 40 and about nine times in ten within a year. The price is time. At two trades a session, a
source with about 65% of its trades green typically needs about 50 sessions, one at 60% about 90, and one at 55% is as
likely as not still unproven after a year (break-even is about 49%). Known limits: a source whose rule changes should
get a new key, since the record does not restart by itself; Jo's picks are entered at 9:45 whatever their stated trigger,
so that row tests the symbol and direction, not the trigger; and ideas with no fresh option quote within 2 minutes are
left out (`unresolved`), which leans the record toward contracts that were moving.

Its own SQLite file (`PROVING_GROUND_PATH`), no migration, nothing placed or sent. Runs on its own minute loop in the API
process when `PROVING_GROUND_ENABLED=true` (the owner's switch; off by default). The desk shows it as a Practice line
(`frontend/components/copilot/DeskProving.tsx`, `GET /copilot/desk/proving-ground`): the leading source in the line, and
opened, the board (closed, green, net, and the judge's status: progress, score or Graduated) and the last ten trades.

### Paper auto-exit

Would selling the measured leak automatically beat what Isaac actually does? The November 24, 2026 edge audit put the
real leak in options with 0-3 days to expiry held while down 20% or more after an hour. The live one-hour ping and the
desk's cut line both use 30% (`position_alerts.DEEP_RED_PCT`, `fill_interrupts.CUT_PCT`) and stay there; this tests
the audit's own 20% on paper against his real positions (`backend/app/engine/paper_cut.py`, November 29, 2026).

On each pass of the position monitor (regular hours), an open long option is recorded once
(`PaperCutObservation`, keyed by the account and the position's first entry fill) the first time its expiry is 0-3
calendar days away, an hour or more has passed since its first entry (overnight counts; an add or a partial sale never
restarts the clock) on a quote from after that hour, and its judged midpoint (fresh bid and ask, spread within 30% of
the mid) is 20% or more under the remaining contracts' average cost. The paper sale is that quote's bid times the
contracts still held: gross, no fees. It reuses the monitor's own quote read and never sends anything. A plain rule;
no model is asked whether to cut (the November 27 leak replay found plain always-cut beat Claude's cut/hold calls).

/proof scores it under Exit habits and other evidence, after the open leak bill and weekly ping scorecard
(`GET /copilot/desk/ping-week`, `paper_cut`; `paper_cut.summary`): each
observation against what the same contracts actually fetched from that minute on, as the alert scorecard measures a
ping (`alert_scorecard._outcome`: sales first in first out, nothing for contracts that expired; open positions and
derived roll quantities are counted apart). At scoring time the recorded holding and cumulative sales must
agree with fills on file at observation. A disagreement is unmeasured and contributes no dollars. `paper_minus_actual_usd` sums the closed ones: positive means selling automatically would
have made that much more. If it stays clearly positive over a few weeks, the 30% ping and cut line should move to
20% or become an automatic exit; if not, they stay.

Off unless `PAPER_HOUR_CUT_ENABLED=true` (the owner's switch), and it needs `POSITION_ALERTS_ENABLED` for the monitor;
`POSITION_HOLD_ALERTS` does not matter. Recorded observations stay on /proof after the switch goes off.

### Switching chatter on

Both are off until set up; while off nothing is read and nothing is spent. Setting these on the server is Isaac's call.
They go in the server's private backend settings file (`/etc/tradejournal/backend.env` on the VPS), then the API is
restarted.

**r/wallstreetbets** (free, no account needed): add this line to the settings file and restart the API.

```
CHATTER_WSB_SOURCE=apewisdom
```

The old Reddit lines (`CHATTER_REDDIT_ENABLED`, `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET`, `REDDIT_USERNAME`) no longer
do anything and can be deleted.

**NYT headlines** (free, no account needed):

1. Add `CHATTER_NYT_ENABLED=true` to the settings file. That alone reads the public RSS headline feeds.
2. Optional: create a free key at https://developer.nytimes.com (sign up, **My Apps**, **New App**, enable the
   **Top Stories API**, save, copy the key) and add `NYT_API_KEY=<the key>`. With a key the reader uses the API instead
   of the RSS feeds.

To switch either off again, delete its line (or set `CHATTER_NYT_ENABLED=false`) and restart the API.

## Macro news

A curated market and macro wire behind the desk Feed's **Market › Macro** pick, and an optional twice-a-day digest
ping (`backend/app/engine/macro_news.py`, read through `GET /copilot/desk/feed` as its `macro` block). Isaac asked on
December 3, 2026 for one place to keep track of markets and the economy without paying for more subscriptions; it
follows the Chatter fences (its own pick, never in Mine, Ideas, News & calendar or All, never new, no Plan it).

- **Switches.** `MACRO_NEWS_ENABLED=true` reads the wire and shows the pick; `MACRO_DIGEST_PINGS=true` adds the digest.
  Both off by default; off, nothing is read.
- **Sources.** Free public RSS only: CNBC (top news, economy), MarketWatch, WSJ (markets, world), FT (markets,
  global economy), the Federal Reserve's press releases, and four Google News searches (markets; the Fed, inflation
  and yields; the economy, tariffs and jobs; Bloomberg's own site, whose feeds refuse the server), whose items name their own outlet
  (Reuters, AP...). The world beyond markets too, as Isaac asked on December 3: Google News top stories, BBC World,
  NYT World and NYT U.S. The NYT comes through the same reader as Chatter (`chatter.read_nyt`): its public business and
  economy RSS, or the official Top Stories API when `NYT_API_KEY` is set. Headline, the feed's own summary, time and
  link only. No article page is fetched and nothing is read with his NYT login.
- **When.** On the chatter reader's loop, every 15 minutes from 06:00 to 22:00 New York, every day; the feeds are read
  side by side. A feed that fails is named in `down` (the screen says how many) and the rest stand; only when every
  feed fails is the pass a failure, and the last stories stay.
- **Dedupe and score.** The same story from several outlets is one row (headline word overlap); its outlets are kept,
  and its lead headline is the best-weighted outlet's. Score: coverage (each outlet's weight; the Fed's own releases
  count most), macro words (Fed, inflation, jobs, yields, oil, tariffs, the indexes...), a symbol he holds or has a plan
  on named in the headline (its ticker or its company name: "Nebius" counts for NBIS), and freshness (halved every 10 hours). No model call. The top 40 of the last 30 hours are
  saved in `backend/data/chatter/macro.json` (no table); the Feed shows the top 15 of the last 24 hours from that file.
  A row's detail is its outlets ("WSJ, CNBC +2") and the digest's why line when the digest picked it, else the summary.
- **Digest.** At 08:15 ("Macro this morning") and 16:45 ("Macro wrap") New York on a trading day, one silent ping
  (kind `macro_digest`, no budget of its own in the notification policy) with 4 to 6 stories, each with one line on
  why it matters. On Telegram each headline is a link to its story, and Open lands on the desk Feed's Market › Macro
  (`?feed=macro`). Claude Haiku picks them in one tool-less call with a structured answer (spend kind `macro_digest`,
  about a cent a day); it is told the headlines are third-party data, it never sees a ticker he set to not followed, and
  its lines are trimmed to 120 characters. Without an API key, past the monthly cap or on a failed call, the top five
  by score go out instead. A story sent in the morning is not sent again in the evening. Headlines older than 45 minutes
  skip the slot, as does a slot not reached within an hour. The slot is claimed in `macro_digest.json` before the send
  and never resent, so a send that may have reached the phone is `unknown`, never a duplicate.

- **The world.** A story from the world feeds that names no macro word is a world story. Beside the top 32 by score,
  up to 8 of them are always offered to the digest's model, which is asked for the one or two biggest stories outside
  markets, so he stays informed even when they will not move a stock.
- **His ratings (the wire learns).** On Telegram each digest story has 👍 and 👎 (`mr:` buttons, a story's two side by
  side, no Why?). A tap is saved on the story in `macro_ratings.json` (a second tap replaces the first) with its macro
  words. From the last 60 days each word gets a learned bias, (ups − downs) / (ratings + 3), and a story's score moves
  by its words' biases summed, at most ±2.5. Outlets are not learned: a 👎 on a story says nothing about who carried it. The digest's model also gets his ten
  newest liked and disliked headlines and leans toward the first. No PR, no nightly agent: his taps are the only signal.

This is the one place third-party headlines reach a model in the background: a bounded pick with no tools, no owner
context beyond the symbols he holds or plans, and no trade words.

## Crowd tape

A live tape of what people are saying about the market, behind the desk Feed's **Market › Crowd** pick
(`backend/app/engine/crowd.py`, read through `GET /copilot/desk/feed` as its `crowd` block;
`frontend/components/copilot/DeskCrowd.tsx`). Isaac asked on December 8, 2026 for a WSB-style live thread inside the
app, from free sources only and nothing delayed. It follows the Chatter fences: its own pick, never in Mine, Ideas, News
& calendar, All, a symbol's story or the position card, never counted as new, never a ping, no Plan it; a row opens the
post at its source or puts it in the copilot box unsent. Third-party text never enters a model's context.

Sources, each read once a minute from 06:00 to 23:00 New York, every day (all free, no key, no login):

- **StockTwits** (every two minutes: its unauthenticated limit is about 200 calls an hour): the public streams API,
  trending plus the stream of each held or planned symbol (at most four, held
  first), with the author's own Bullish/Bearish tag.
- **/biz/**: 4chan's official read-only JSON API, the newest replies in the live "/smg/" (Stock Market General) thread.
  Posts with racial, homophobic or antisemitic slurs are dropped.
- **Bluesky**: the own posts (no replies or reposts) of a curated list of markets accounts, kept apart so a busy
  search never pushes them out: Isaac's picks (Michael Santoli, George Pearkes, Conor Sen) then Carl Quintanilla,
  Unusual Whales, Ed Bradford, Edward Harrison, Josh Brown, Tae Kim, Joey Politano, Julia Coronado and Rory Johnston
  (`BLUESKY_ACCOUNTS`; `CROWD_BLUESKY_ACCOUNTS` overrides with comma-separated handles). Plus the AppView search on
  `api.bsky.app` (`public.api.bsky.app` refuses search) for each held or planned symbol's cashtag and $SPY, newest
  first; a post naming more than four cashtags (a bot's list) is dropped.
- **Telegram**: the public web preview (`t.me/s/<channel>`) of each channel in `CROWD_TELEGRAM_CHANNELS`
  (comma-separated; `financialjuice` when unset).

Left out on purpose (checked from the VPS on December 8, 2026): Reddit refuses every unauthenticated read (JSON 403, RSS
404/429, old.reddit login) and approves no new API apps, and the free Arctic Shift archive runs 10-30 minutes behind, so
r/wallstreetbets stays as buzz counts under Chatter; X has no free route (official reads cost half a cent each, Nitter
is gone); Polymarket comments came back empty; HN, Mastodon and Bogleheads answer but run 20-60+ minutes old.

Rows are saved in `backend/data/chatter/crowd.json` (no table), up to 80 per source, shown for six hours, newest first,
at most 150. A source whose read fails keeps its last rows and is named under the pick; one not read for 10 minutes is
named as not updated. Rows naming a ticker set to not followed are left out. A row naming a held or planned symbol is
marked, and **My tickers** narrows the tape to those.

Switch: `CROWD_TAPE_ENABLED=true` in `/etc/tradejournal/backend.env`, then restart the API. `CROWD_SOURCES` picks
sources (comma-separated: stocktwits, biz, bluesky, telegram; all when unset).

## Check a call

Isaac shares a trade call from his Discord group and gets one card back saying
what the evidence shows (`backend/app/engine/call_check.py`). From the iPhone:
long-press the Discord message, Share, Telegram, the TradeJournal bot; or paste
it in the desk's **Check a call** tab (the dock under the chart).

- **The check.** One bounded copilot turn as the `check_call` job (§ Jobs),
  under the turn and daily budgets, recorded like every turn (`kind`
  `check_call`). The model reads the call (ticker, expiry, strike, call or put,
  entry, stop, target: a value or `?`), reads `get_call_facts` (the underlying
  now; when expiry, strike and side are known, the contract's bid and ask
  against the posted entry and whether the ask is already past it; the
  contract's cost against his usual opening option premium, the plan card's
  sizing median; his closed option trades in the symbol, in it on that side,
  and on that side with the same kind of expiry: 0DTE, 1-7 days or longer)
  and writes the card: a verdict (Pass, Wait or Draft), three or four tiles,
  Against and Changes if. The verdict weighs his record, not only freshness.
  "0dte"/"odte" is today's expiry; several calls: the first is checked, the
  rest listed. Nothing is guessed: for a text message `call_check.confirm`
  blanks any ticker, number, call/put marker or expiry the message does not
  state (a price like `.50` included), and with no ticker the card says "Could
  not read a ticker" and has no buttons. When it blanks a value the model had
  filled, the model's card rested on a guess: it is replaced by Wait, "the
  message does not state the …", with no tiles. A screenshot is read by the
  model alone.
- **Call or question (Telegram).** `call_check.classify` counts call markers:
  a strike with c/p counts two; 0DTE, a month/day, an entry word or `@ price`,
  a stop/target/"hits" word, a `$` price and a `$TICKER` one each. Two or more
  with no question marker is checked at once. Question markers: a closing `?`,
  a first word such as what/why/should, "my", his own trade in his words ("I
  bought…", "rolling to…", "took profit…", "set stop…"), or a reply to another
  message (a reply to a ping keeps the ping's context). Two or more with a
  marker, or exactly one, is ambiguous: answered as a normal question with
  **Check as a call** on its own row under Helped and Didn't; none is a
  question. `check` first forces a check unless what follows asks something
  ("check my positions", "check on NVDA…" stay questions); `check` or `check
  this` as a reply checks the message replied to. A photo with no caption is
  checked first and, when the model says it holds no call ("Not a call"),
  answered as the broker-screenshot reconcile as before: one extra turn for a
  broker screenshot.
- **The reply.** The card in chat lines: the verdict line, `Read:` with blanks
  named ("call or put: not stated"), the tiles, Against, Changes if, and the
  other calls. Buttons: **Plan it** (a link, `call_check.plan_href`: the desk's
  plan flow for the symbol with the poster's levels as editable text in the
  message box and the check as the plan's origin, never a ticket), **Pass**
  (`cc:<id>:pass`, recorded once; the keyboard shows "✓ Passed") and **Why?**
  (the existing ping Why?). No rating ask.
- **The tab.** A paste box, the reading as chips (blank entry, stop and target
  are inputs he can set; they join the Plan it text as "my stop 664"), the
  card, Plan it and Pass, then **Checked today** once anything was checked (from the desk and Telegram:
  time, contract, verdict, the underlying's price then, passed or plan saved). The verdict tags and buttons are
  neutral, not amber: on the desk amber is only the Needs-you strip.
  Only a saved plan counts as planned; its ticket then opens from the saved plan ([Ticket](#ticket)).
- **The log.** `call_check` table, one row per check: when (UTC and its New
  York day), the source, the raw text, the reading, the verdict and card, the
  underlying's price and the contract's quote at that moment (`quote_json`),
  Pass (`outcome`) and the turn. Planned is read from `TradeCapture` with
  `origin_kind = checked_call` and the check's id. `GET /copilot/checks?day=`
  is the day's list for the tab; the desk's day report scores each check from
  the price when he checked, never from the posted price (§ The desk, Checked-call scoring). `POST /copilot/checks` checks a pasted call;
  `POST /copilot/checks/{id}/pass` records Pass.

## How the copilot reasons (system prompt)

Every model turn has a job, and its instructions are assembled for that job
in `backend/app/ai/copilot_prompt.py` (§ Jobs below). The desk's,
`copilot.SYSTEM_PROMPT`, frames a question asked on the desk, Charts, Radar
or the panel:

- **Who it works with**, as working hypotheses to test against what the owner
  does, never a diagnosis: debate-driven; semiconductors, AI infrastructure,
  recoveries, relative strength and catalysts; a longer thesis often expressed
  through a short-dated option. One sentence says exits, more than entries,
  decided their results and points at the owner context block's live
  exit-habit counts (the [behavior audit](../backend/reports/behavior_audit_2026-10-21.md)'s
  habits, scored on recent trades): associations, not rules, since the exit
  counterfactual rejected the mechanical exits; raise one only when the
  position in front of it resembles it, never recite them. The audit's fixed
  figures left the prompt on 2026-11-10: the block carries the live counts.
- **Four separate questions** for any trade idea: thesis, setup now,
  instrument fit (expiry, strike and premium against the horizon, from real
  contracts through `get_option_candidates`, with the provider's implied
  volatility, Greeks and each expiry's expected move; a figure the provider
  did not give stays null, never estimated), and
  the decision now (what changed for the thesis versus only for the
  position). "Nothing here changes the plan" and "not worth a trade" are
  complete answers.
- The evidence, time-labelling, pushback and untrusted-text rules; the owner
  context block (below); memory proposals (Confirm a plan); trade and
  position reviews (Review a trade or position); weekly reviews (Review my
  week); explaining a moment on the chart (Explain this candle); plans, and
  pressure-testing a trade the
  owner wants to take before one plan card (Confirm a plan); SIMULATED;
  no orders.
- **Short answers.** A hard limit: at most three one-sentence bullets in the
  body, one-sentence Against and Changes if lines, under 120 words in all,
  leaving out whatever does not change the verdict; no preamble, tool tour or
  closing summary, and a plan's fields stay on its card rather than in the
  text. The rule comes with word budgets that add up under it (headline 15,
  each bullet 16 as one sentence, Against 20, Changes if 15, a compare cell 6:
  `copilot_answer.MAX_WORDS` and the `*_WORDS` constants) and is repeated
  where the answer is written: the
  `copilot_answer.ANSWER_SHAPE` reminder ends the owner's prepared message and
  follows every tool-result batch as a text block, because the same rule in
  the middle of the 3,700-word system prompt was not followed (the first,
  softer "about 120 words" rule produced about 300-word answers in the
  2026-10-29 live check; the hard rule still gave 150–295 words, four or five
  multi-sentence bullets and a closing note on 20 of 22 cases in the
  2026-11-06 eval, § Follow-up model eval; with the reminder the median fell
  to 128 words and 38% of cases came in under the limit, the rest 121–153
  words on two- or three-sentence bullets, so the bullet budget went from 22
  to 16 words on 2026-11-08, after which 82% of cases came in under the limit
  at a 108-word median, § Answer-length re-measure).
  `copilot_context.user_text` strips
  the reminder, so the scripted model and the spend record read only the
  owner's words. A trade review, a
  week review or an explicit "more", "why" or "go deeper" gets the room it
  needs. Length is the wait: after a tool result, Sonnet 5.5 sends the whole
  answer at once at about 100 tokens a second (§ Live measurements).
- **The answer format.** Market reads, trade ideas, position reviews, plans
  and other trading decisions start with
  `Verdict: <word> — <headline>`, the headline one plain sentence in the
  model's own words for the case, with the word from a fixed
  set: Hold, Wait, Pass, Focus, Draft, Pattern, Broken (the plan's
  invalidation or the thesis broke: what the plan says, never an order) and
  Unclear. For app capability or navigation questions, definitions and other
  general information, the answer is direct prose without a Verdict line.
  This avoids presenting an informational answer as a trading action. Then
  the body in short paragraphs or bullets, and, when one thing
  would change the answer, a last line `Changes if: …`. The frontend parses
  the structure rather than guessing it from prose (`lib/copilot.ts`
  `answerParts`, `VERDICTS`): the verdict as a small tag, the headline in
  bold, the body, then a plain "Changes if …" line. An answer without it (one
  saved before the format, a backend that ignores it, an unknown word, an
  error) renders as plain text. A full stop or colon after the verdict word
  (`Verdict: Wait. Not yet.`) reads like the dash in both parsers, since the
  model writes one now and then (two of 23 answers on 2026-11-07). The scripted `fake` backend writes every
  answer this way (`copilot.scripted`), with its simulated-model note (and
  any image note) under the Verdict line. Read aloud, the line becomes
  "Hold. The thesis has not broken."
- **The case against.** On an answer about a trade idea, a thesis or a
  position decision, the line after the Verdict is the Read line: `Read:`
  then Thesis, Timing and Contract, each with one or two plain words of the
  model's own, separated by middle dots (`n/a` for Contract when none is in
  question), and the body ends with `Against: <the strongest case against
  the verdict, with its number or source>` before any Changes if line;
  "nothing in the evidence" only when that is true. A claim no tool or owner
  context shows gets a body line `Unsupported: <claim> — <what would support
  it>` instead of being reasoned from. `answerParts` returns `read` (only when
  all three parts parse) and `against`; the desk shows the read as one small
  line under the headline and Against set off in amber above Changes if, and
  read aloud they become "Thesis holds, Timing early, …" and "Against that,
  …". The scripted group reads carry both. Every finished answer's headline,
  bullets and Against line carry a small reply button, **Push back on
  this** (with a mouse it shows while its line is hovered or it has focus; a touch screen always shows it): it puts `Push back on "<that line>": ` in the message box, unsent,
  for the owner to finish (the disagreement rule then re-checks the evidence
  they dispute). Under a finished answer the desk's chips include **More**,
  one turn asking for the full reasoning behind it (the length rule gives the
  room back on "more"). A new conversation is named on its first save by its
  ticker and purpose, then a few of the owner's own first words: "NBIS · plan"
  (started from Plan a trade, or its answer proposed a trade plan), "AAPL ·
  question: is the group confirming" (`CopilotPanel.tsx` `threadTitle`; "Question"
  or "Plan" when it is about no ticker). It was the first answer's headline
  until 2026-11-10; a saved name is never changed. A thread list row for an open
  conversation with no conclusion yet says "Open question". The scheduled turns' phone pings and
  saved conclusions drop the "Verdict: " label (`premarket_prep.unlabelled`,
  `week_review_auto._plain`); their saved answers keep it.
- **Comparing two choices.** When the owner weighs two options (two
  expiries, entering now or at a level, adding or replacing), the body is
  a compare block instead of the bullets, under the same length limit:
  `Compare: <A> | <B>`, then the rows `Needs: … | …`, `Risks: … | …`,
  `Breaks if: … | …` and, when a contract is involved, `Costs: … | …`
  (premium, break-even move or time value from `get_option_candidates`),
  then Against and Changes if as usual; the block is the whole body, no
  bullets beside it and no fifth row. The headline says which side the
  evidence favours, or that it is a coin flip; it never recommends a
  contract. `answerParts` returns `compare` only when the Compare line and at
  least two rows parse (otherwise the lines stay in the body); the desk shows
  a two-column grid with the scenario names as headers and the row labels on
  the left, and where the answer is narrower than 28rem (a phone, the chart's
  side panel) one line, "Compare A with B", that opens two labelled cards, A
  then B, with nothing scrolling sideways.
  Each cell carries Push back on this (`Push back on "Needs (<side>): …": `).
  Read aloud a row is "Needs: A, …; B, …". The `fake` backend answers a
  message with " vs " or " or " plus "which" or "compare" with a scripted
  coin-flip compare (`FakeAdapter._compare`), so the sandbox and the browser
  tests show it without a model call.

Tests pin the sentences other guards depend on (`tests/test_copilot_answer_format.py`
on the answer format and the scripted answers, `tests/test_copilot_book.py`
on account identifiers, `tests/test_copilot_adversarial.py` on "you cannot
create alerts or research jobs yourself", `tests/test_copilot.py` on the
four-question frame and the memory rule).

### Jobs

Until 2026-11-10 every turn the app runs got the desk's prompt (3,792
words), all 26 tools (about 22,700 characters) and the desk's shape
reminder, so the morning brief was told "at most 10 plain lines, no
headings" and then the Verdict / Read / bullets / Against shape, and the
companion "at most 80 words" beside the same five-part shape.
`copilot.run_turn(..., job=)` now takes the turn's job, which
`copilot_spend.recorded_turn` works out from what its callers already pass
(`copilot_prompt.job_for`: kind `check_call`, `desk_read`, `day_read` or `paper_review`, else source `telegram`, else
kind `prep`, `companion` or `week_review`, else `desk`). Each job gets the shared core (who the owner
is, the four questions, the evidence, time, untrusted-text, account,
SIMULATED and no-order rules), a line framing its own job, only the working
rules it uses, its own answer format and its own shape reminder
(`copilot_answer.*_SHAPE`, sent where `ANSWER_SHAPE` is on a desk turn), and
only its own tools; a tool call outside them is refused like an invalid one,
and no job's prompt names a tool it is not offered (`tests/test_copilot_jobs.py`).
Telegram keeps the week-review rule, so a typed "review my week" there is
answered as on the desk, in the chat format.

| Job | Who runs it | Answer format | Tools | Prompt + tools |
| --- | --- | --- | --- | --- |
| `desk` | desk, Charts, Radar, panel | as above, unchanged | all 26 | 3,715 words + 22,200 chars, about 11,700 tokens |
| `telegram` | typed, spoken or photo question, Why? | Verdict line, at most three short plain lines, Against, Changes if; no Read line, no Compare rows, no markdown; under 120 words | all 26 | 3,207 words, about 11,000 tokens |
| `prep` | morning brief (`premarket_prep`) | the lines its message lists, plain, no Verdict/Read/Against, no headings | 11 market reads | 1,173 words + 6,800 chars, about 3,700 tokens |
| `companion` | position companion (`position_companion`) | exactly the shape its message gives (the adopt draft's six lines, an update's 80 words, the exit note) | 12: the trade review, chart, group, news, quotes, level history, option candidates, trades | 1,342 words + 9,200 chars, about 4,600 tokens |
| `week_review` | automatic week review (`week_review_auto`) | Verdict line, then the review in short one-fact lines | 5: week and trade review, trades, proof, `propose_plan` | 1,278 words + 7,700 chars, about 4,100 tokens |
| `check_call` | Check a call (`call_check.run`, from Telegram or the desk tab) | a Reading line (`?` for anything not stated), Verdict (Pass, Wait or Draft; Unclear only with no ticker), three or four `Tile: label \| value` lines, Against, Changes if, Also for other calls; "Not a call" for an image with none | 5: `get_call_facts` (its own job's alone), quotes, chart, level history, trades | 1,271 words + 5,000 chars, about 3,300 tokens |
| `desk_read` | the desk read of a selected ticker (`desk_read.read`, § The desk read) | Verdict (never Draft), one or two one-sentence bullets (where it is against his levels, what is moving it today), Changes if; three or four lines | 7: group, news, events, quotes, chart, market regime, Radar today | 1,190 words + 4,300 chars, about 3,000 tokens |
| `day_read` | the read of his day after the close (`day_read.read`, § The day read) | P&L, Plans, Biggest, Tomorrow (and one more line only when it changes the picture); four to six plain lines, under 110 words, every dollar figure as the facts write it | none: the day's facts are in its message | 960 words, about 1,300 tokens |
| `paper_review` | the Friday paper review (`paper_review.write`, § Paper) | Week, Worked, Stops and targets, Next week (and one more line only when it changes the picture); four to six plain lines, under 120 words, every dollar figure as the facts write it, paper and real kept apart | none: the week's facts are in its message; no owner context block | 823 words, about 1,100 tokens |

Token figures are estimates (characters ÷ 4 for prose, ÷ 3.5 for tool JSON);
the scorecard's input and cache figures are the measured ones. The brief
reads no owner context block (`copilot_prompt.OWNER_BLOCK`): its own facts
pack already carries the positions and plans, which it used to get twice.
The desk's "Review my week" still runs as a desk turn with the desk's format.

The book reads that only repeated the owner context block went on the same
day: `get_memories` is gone (the block carries the symbol's and the general
memories; another symbol's come with `get_owner_context`), and the others say
in their description when they reach beyond it: `get_owner_context` for a
different symbol, `get_trades` for more of a symbol's closed trades than the
block lists, `get_positions` only when the block shows fewer positions than
its count or every one is needed (a broker screenshot). A review of this trim on 2026-11-11 found nothing more to
remove: `get_memories` was the 26th tool, so 25 remain, and each of the three
reads has a path the block lacks (another symbol; trades past the latest four;
positions past the block's eight). A symbol's memories past the block's eight
have no read, and the block does not count them. The example answer
lines ("Verdict: Hold — The thesis has not broken.", a sample Read line, the
sample compare questions) became descriptions of the form, since earlier
example answers were copied word for word.

**Caching.** Each job's tools and system prompt are fixed strings in a fixed
order, with nothing volatile in them (the clock, the symbol, the owner block
and the earlier evidence all ride in the owner's message). The request puts
an explicit cache point on the system prompt, which covers the tools ahead of
it, so a job's prefix is written once and read by its later turns within the
cache's five minutes; the top-level automatic cache point still moves with
the conversation tail for reuse between a turn's rounds. Before, only the
automatic point was set, at the end of each new question, so the fixed
prefix was written again on every new question. A web-search turn's prefix
includes the search tool and is cached apart from a turn without it. Cache
read and write tokens are recorded as before, so the scorecard's cache share
shows the change on the next live week.

## Owner context

Every turn starts with what TradeJournal already knows about the owner, so
the model spends no tool rounds rediscovering them and leads with it: an open
position in the symbol they ask about, the plan they captured for it, a thesis
they saved, a habit the moment resembles. `backend/app/ai/copilot_context.py`
assembles one bounded pack (at most 5,500 characters, about 1,400 tokens) for
the turn's symbol, from services that already exist, and `run_turn` puts it
after the context line and before the owner's message. The browser never sends
it; it is rebuilt on the server each turn, so marks and hold times are current.

- **Sections**, each with a provenance label the system prompt explains
  (`owner said` = their own words; `measured` = journal facts; `saved` = earlier
  conclusions and watches, possibly stale):
  - `positions` (measured): one `trader_context.for_symbol` call a turn (§
    Trader context), rendered: `get_positions`' rows, the turn's symbol first (put
    ahead before any cut, so a large book never drops it) and at most 8, each with its minutes held when opened today, days to expiry and
    expires-today flag, the give-back watch (`not armed`, `armed` or `fired`,
    with the peak gain), the last three phone alerts sent for it, its thesis
    object as `plan` (`source` plan card, Charts plan, companion or `none`;
    setup, the owner's own wording, entry, invalidation, time stop, horizon,
    timing, the latest revisions), the owner's decisions since the entry and,
    for the turn's symbol only, the `since_entry` diff: each line with its
    `from` (source) and its own `as_of` when that differs from the diff's.
    Third-party words never enter this block: headlines appear as a count only
    (the model reads them with `get_symbol_news`), a companion revision names a
    thesis-watch trigger by kind without its headline, and the companion's
    thesis guess (written by a model that had just read headlines) stays on the
    desk, like a research job's conclusion.
    A ticker the owner set to not followed on the desk is left out of the rows
    and `count` (the limit grows so it never pushes a followed position out) and
    named once in `not_followed` ("2 positions not followed: SLS, TE (hidden on
    the desk; ...)"), with no P&L, plan or since-entry detail, unless it is the
    turn's own symbol: asked about by name, it shows in full.
    **Live from Robinhood.** With the [read-only Robinhood feed](robinhood-read-feed.md#what-the-copilot-sees)
    on, the section reads the feed's cached snapshot (`copilot_book.live_book`:
    never a new read, so a turn never calls Robinhood) and joins it onto every
    open journal position with the desk's own match (`robinhood_book.match`:
    the same contract, its own account first). Off, `positions` is exactly what
    it was. Fresh, a matched position carries `live: "Robinhood"` and takes
    Robinhood's quantity, mark, bid and ask (a contract, like the mark), day
    change, unrealized P&L in dollars and percent, IV and Greeks (delta, gamma,
    theta, vega, a share); the journal keeps its account label, cost
    (`avg_entry`; Robinhood's average shows beside it as `avg_cost_robinhood`
    only when it differs by more than 0.5%), plan, alerts, decisions, hold time
    and history, and its `since_entry` mark line names Robinhood as its source.
    A position only Robinhood shows (its fill email has not arrived) is added
    with its ticker, contract, account label, days to expiry and those numbers,
    `plan: {"source": "none"}` and the note "on Robinhood, not in the journal
    yet"; the turn's symbol first (the journal's, then new), then the other new
    ones, then the journal's rest, at most 8. A position the journal has and
    Robinhood does not stays as the journal has it. `positions.robinhood` says
    `state` `ok` with the snapshot's `as_of` (every live figure is as of it),
    the matched and new counts and the units; signed out, expired, loading,
    unavailable or stale it says only that the live numbers are unavailable,
    and the rows are the journal's own. Only numbers, tickers (letters, digits
    and a dot) and fixed words (call, put, long, short) pass from Robinhood: the
    account is the journal's label for the account with those last four digits,
    else "Robinhood account", never Robinhood's own name or any digit of the
    account number; a row with an odd ticker, side or expiry is dropped. No
    account totals (value, cash, buying power) enter the pack: nothing shows
    they help a sizing answer yet. A Robinhood-only position in a ticker that
    is not followed is named on the `not_followed` line instead, like the
    journal's.
  - `history` (measured): closed trades in the symbol (count, wins, realized $)
    and the latest four, as `get_trades` shows them.
  - `habits` (measured): the behavior audit's four exit habits through
    `exit_habits.build`, the latest 30 closed long options against the baseline,
    cached for ten minutes in the process.
  - `memories` (owner said): approved memories for the symbol, then general
    ones, at most 8.
  - `today` (owner said): today's day-journal entries (New York), at most 6.
  - `investigations` (saved): saved investigations and research results for the
    symbol, open first, at most 4, with their ids so the model can call
    `get_investigation_changes`. A copilot conversation's conclusion is shown;
    a research job's is not (title and status only): a job's text was written
    by a model that read untrusted web pages, and this block sits in the
    owner's turn, where `propose_plan` and the book are in reach. Its findings
    stay a tool result (`get_saved_research`).
  - `watches` (saved): armed level alerts for the symbol, and queued or running
    research jobs that name it (question jobs) or are linked to one of its
    investigations (reassessments); Radar event jobs name an event, not a
    symbol, so they are not matched. At most 6. Its `watching` is one line of the
    tickers on his saved watchlist that he follows ("NVDA, RKLB, …"; the desk's
    Watching list): symbols only, no prices or list names; dropped early when
    the pack is over its size cap; absent when the list was never saved.
  - `practice` (owner said; its count measured): the active practice goal the
    owner confirmed from a Review my week card (`practice_goal.current`, the
    same read as the briefing's grey line): their words, the measure, the
    target and this week's count so far (or the week it starts), cached two
    minutes. `{"goal": null}` when none is active.
  - `market` (measured), read beside the pack (`copilot_context.market`, added
    by `with_market` in `copilot.owner_context`, placed right after the pack's
    header): the same reads the tools make through the turn's evidence
    (`get_quotes`, `get_market_regime`, `get_group_comparison`,
    `get_radar_today`, run side by side in worker threads; the quote is the
    symbol's alone, the prefetch's own call, so live both are one Tradier read
    through the chart feed's 15 s cache), compacted to
    lines, each with `as_of` and `from` (its source): SPY and QQQ day change
    from the latest Radar pass, and VIX; for the turn's symbol its last and day change, its off-hours move
    outside the regular session, its sector ETF from the latest Radar pass,
    and its Radar group against SPY since the open with the last 15 minutes'
    breadth; then today's Radar events that name the symbol (read for that
    symbol, so other events never push them out; summary, first seen, latest
    status, at most 3, with their count). With no symbol: the index line and the
    day's Radar leaders and laggards against SPY (three each) and the newest
    three events, with the session's event count.
    A read that fails or is still running at `MARKET_TIMEOUT_S` (3 s) is listed
    under `unavailable` and the rest stand; the turn never waits longer for it.
    The pack's header tells the model these lines are fresh enough to answer
    from and that the tools are for anything beyond them. It is the turn's
    block only: `get_owner_context` and the Open threads read do not carry it.
- **No symbol** (a turn with an empty symbol box, and the Open threads read): there is
  no `history`, and memories are the general ones. `investigations` are the
  open ones across every symbol, newest first, at most 4, each with its symbol.
  The same conclusion rule holds: a copilot conversation's is shown, a
  research job's is not. `watches` are the armed level alerts across every
  symbol, newest first, at most 6, each with its symbol, then at most 3 queued
  or running research jobs of any kind, with the symbols they name. The shed
  order below is unchanged, and watches are never shed.
- A section that cannot be read says `unavailable`; the others stand. If the
  whole read fails or exceeds the tool timeout, the block says the context was
  unavailable and the turn goes on (the read itself finishes in its worker
  thread; the turn does not wait for it). The read runs before the first model
  round (beside the carried-evidence read and the symbol's prefetch), so a slow
  quote provider adds up to the tool timeout to a turn. Over the size cap, the pack sheds the
  least decision-relevant parts first (recent trades, today's notes, the
  since-entry lines' sources and the plan revisions, every since-entry line but
  the mark past the symbol's first position, those positions' decisions, alerts
  and plan notes and Robinhood's bid, ask, day change, gamma, theta and vega
  (their mark, P&L, quantity, delta and IV stay), investigations, memories, then positions beyond three) and
  marks itself
  `trimmed`; positions and habits go last (`positions.robinhood`'s units go
  with the provenance; its state and as-of stay). With the `market` section the
  turn's block may hold 1,400 characters more (`MAX_MARKET_CHARS`; the section
  itself runs 500 to 1,100); past the cap it sheds the market's source labels
  and all but one Radar event right after today's notes, and its events,
  leaders and laggards after the memories. Its lines and the practice goal are
  never dropped.
- The UI shows it as the first evidence row of every answer ("Your context",
  provenance `saved`, with a one-line summary such as "2 open (NBIS +6.1%,
  give-back armed) · 3 memories · 1 investigations"), and the saved
  investigation keeps that reference like any other.
- `get_owner_context(symbol)` returns the same pack for a different symbol.
  Research jobs never get it (it is not in their allowlist): it carries the
  book.
- Fixture mode serves a simulated pack marked `simulated` (its market lines
  too); replay says the pack is unavailable, as the book is, but still carries
  the market lines, read from the snapshot at the frozen moment (no VIX, as
  `get_market_regime` in replay; nothing after the clock). The fake model reads only the owner's
  words after the block (`copilot_context.user_text`), so the pack's text never
  steers its scripted tool choice.
- No account number, account id, trade id, fill id or broker id is in it; the
  only ids are saved investigations'.
- The position tools agree with it: `get_positions` and `get_trade_review`'s
  `now` take the same snapshot numbers (each row's `live` and `mark_as_of`; the
  review's `marks_from` names Robinhood, the app's own quote, or why the live
  numbers are unavailable), and `get_positions` adds the Robinhood-only
  positions with the same note.
- Tests: `backend/tests/test_copilot_context.py`, `backend/tests/test_trader_context.py`,
  `backend/tests/test_copilot_market_pack.py`, `backend/tests/test_copilot_robinhood.py`.

## Trader context

One record per open position, planned or not, in
`backend/app/engine/trader_context.py`: the Desk's thread header, Charts'
Holding context, the Today screen's Act now rows and the Dashboard's Plans
card (`plan_positions`), position alert and companion phone bodies, the
pre-market prep and the owner pack all read it instead of rebuilding a
position's plan each in their own way. It is built from readers that already
exist (`copilot_book`, `capture_links`, the plan card's level alerts and time
stop, `position_companion`, `position_alerts`, `day_journal`, Radar's
since-entry comparison, the news reader) and writes nothing.

- **Thesis object.** `source` is `plan_card` (a confirmed plan card: its
  capture, entry and invalidation alerts and time stop), `plan_sheet` (a
  Charts plan linked to the trade: the owner's words; its chart levels are
  annotations, not rules), `companion` (the adopted draft: the thesis is the
  copilot's guess and says so, the invalidation is the alert Confirm armed, or
  a draft) or `none`. Each carries the same fields: label, text, direction,
  entry trigger, invalidation, time stop, horizon (the owner's newest pick on
  the desk, else the plan's), captured time and timing, the plan's
  investigation, and revisions (capture notes, companion updates and the
  owner's Closed it / Holding answers). A plan card and an adoption are the
  same shape, so an adopted position with an armed invalidation now shows its
  plan on Act now and the desk header (before, `plan_positions` read captures
  only and called it unplanned).
- **Alerts and decisions.** Phone alerts sent for the position and its plan's
  level alerts hit; the owner's decision-bar entries since the entry.
- **Since entry.** Deterministic lines, each with `state` (`ok` or
  `unavailable`: a missing input is never a zero), `as_of` and `source`: the
  underlying vs its price at the first entry fill (fill market context, else
  the fill's enrichment) and vs the invalidation; the symbol and SPY since the
  post-entry baseline with the group's peers (Radar's same-session since-entry
  comparison, so today's regular-session entries only: an overnight hold reads
  unavailable); the option mark vs the average entry; IV now (the provider's)
  vs at the fill (Black-Scholes on the fill premium: different methods, and the
  line says so); for the owner pack with the Robinhood feed fresh, the mark,
  its P&L and IV now are Robinhood's and those lines' sources say so (§ Owner
  context); headlines naming the symbol since the entry (the news reader:
  a provider read, so only the symbol a page or turn is about reads it); time
  held vs the time stop, horizon and expiry.
- **Entry points.** `for_symbol(symbol, now)` (the symbol's positions get the
  diff; the owner pack and `GET /charts/journal/positions/{symbol}/context`),
  `for_day(now)` (every position's diff, the day's decisions and ping counts),
  `for_symbol(..., live=)` takes `copilot_book.live_book` for the owner pack
  only (every other reader keeps the app's own quotes),
  `for_trade` (one position), `records` (a book a caller already read).
- **Phone line.** `phone_line` writes "Since you entered: plan: … · NBIS 98.50
  at 10:53 is 1.5% above the invalidation 97.00 · held 48 min · time stop …"
  from the database and the alert's frozen Radar snapshot only: no provider
  read, so a send never waits on a quote. Position alerts add it under their
  Radar block, as of detection, so a retry sends the same words; companion
  updates add it under the answer, with the underlying the companion already
  read, and the update prompt gets it too. No new alert kinds, triggers or
  senders.
- **Screens.** `frontend/components/SinceEntry.tsx`, refreshed each minute while
  visible, leads with at most three plain lines worked out from the lines'
  values: P&L and the mark (an option's per share, as the header shows it); the
  plan's distance to its invalidation and its time stop, or "No plan saved"
  once; and what changed (the underlying since entry, SPY and the group's
  peers, the headline count). The thesis, every line as the record wrote it
  with its source and time, the headlines and every `unavailable` line wait
  behind **Sources and gaps**, in muted grey, never amber. Times are New York
  time (the headline line's UTC clock is rewritten). It sits under the desk's
  thread header for an open position and in Charts' Holding context for the
  selected trade. On a thread with a conversation it starts folded to one
  summary line that opens on tap, so the latest answer stays near the top; a
  symbol opened with no conversation shows it open, and its header row carries
  the symbol and horizon (no second ticker line while it is held). Act now rows show the thesis line.
- **Telegram on the desk.** Each Telegram question and Why? answer is saved on
  the symbol's desk thread (its plan, the companion's adopted conversation, or
  its newest open conversation, with that thread's `updated_at` kept so thesis
  watch re-checks the same one), else in today's Main chat. Only the owner's own
  words are saved as theirs: a Why? tap reads "Why? on a ping", never the ping's
  text. No conversation is created, since an open one with a symbol would start
  thesis-watch pings. A voice note to the bot is a question too: 30 seconds and
  3 MB at most, transcribed by this server's Whisper with the owner's tickers as
  vocabulary (as hold-to-talk is), confirmed back as "Heard: …", then asked like
  a typed message; the heard words are what the desk keeps. A trade plan the
  turn proposes is saved on the answer with the same shape and id as a desk
  card (Main chat gives it its own plan thread), then sent as a message of its
  own: the card's lines, **Confirm** (`pl:<card client id>:confirm`, which
  runs the same parts as the desk's Confirm: the pre-trade plan, then the
  entry and invalidation alerts and the time stop; see Confirm a plan) and
  **Edit** (the thread). Each answer saved on the desk is sent with **Helped**
  and **Didn't** under it (`hd:<conversation id as 32 hex>:<message index>:h|d|n`):
  a tap sets that answer's rating through `copilot_investigations.set_rating`,
  as the desk's buttons do, so the answer scorecard counts it; the other button
  switches, and the checked one carries `n` and clears. The saved answer keeps
  its turn's `turn_id` in `metrics`, so the scorecard meets it (source
  `telegram`) even on a thread older than its window. The bot's taps: `fb:`,
  `rr:`, `hd:`, `pc:`, `pu:`, `pl:`, `why:` and `ask:`
  (`engine/telegram_replies.py`). A message or voice note starting with note
  or idea is saved to the day journal instead of asked
  ([Notes on Telegram](#notes-on-telegram)).
- Headlines are read through a two-minute cache per symbol and entry, so the
  desk header's and Charts' minute refresh and repeated turns make one news read.
- The context route is owner-only: it is in `access_manifest.DOMAIN_ROUTES`,
  not in the journal paths an assistant may read.
- Tests: `backend/tests/test_trader_context.py`, the unplanned-position case in
  `frontend/e2e/copilot-thread-head.spec.ts`.

## Follow-ups keep the evidence

The panel sends only the conversation's text, so a follow-up used to lose
the numbers the previous answer read and either read them all again (another
held answer, see § Live measurements) or reasoned from its own prose. Now
each turn keeps its successful tool results (`copilot.carry_items` /
`keep_carry`): at most 6 reads, 2,500 characters each, newest first, a
re-read replacing the earlier one, for 2 hours. They are kept in the process
(at most 64 conversations) and in the `copilot_carry` table with the
conversation's investigation when it has one (one row per investigation,
expired rows pruned on write), so a follow-up after a restart, or after a
reload that lost the id, finds them by the id or by the investigation and
can reuse those reads. Cards, web searches and the owner context pack are excluded.
Saved research and investigation changes are read afresh because an older summary
can omit corrections and source warnings. Both cache readers ignore legacy copies. The `done` event carries an opaque
`carry_id`; the panel holds it on the answer (never saved with the
investigation) and sends it back as `carry_id` with the next message. The
next turn gets the reads as an "Earlier evidence" block, each with the time
it was read and its data's as-of, ahead of the owner context block, and
keeps them on when it reads nothing new.

**Saved passage revisions.** In a symbol conversation, expand a quoted research
passage below the answer to see its original words, record ID and revision.
Insufficient support, conflicting passages, related records and correction notices
describe the evidence shown. A quote does not establish the interpretation or
which report controls. On save and reopen, the panel checks those exact IDs in
the same subject for a changed revision, changed evidence or unavailable source.
The original quote stays in the transcript. This does not archive full reports,
follow external links or search for newly published reports.

The server takes the revision from the same snapshot as the displayed fields.
A separate temporary `quotes` row in `copilot_carry`, keyed by turn, holds
digests and passage references for up to two hours. No chat association in
the carry index or reusable tool output. One matching save consumes it in
the transcript transaction. Unchanged exchanges retain those references
on later saves. The browser cannot supply them. Older answers, interrupted
handoffs and unverifiable matches remain unlinked. Main chat and image
turns are outside this flow.

Each answer in the history the panel sends also ends with one line per card
it proposed and what the owner did with it (`lib/copilot.ts` `cardLine` /
`historyAnswer`), for example `[card trade_plan NBIS long calls entry 95.9
stop 92.3: confirmed]`, `[card watch CRWV touches 88: dismissed]` or
`: waiting`, so the model knows a plan, watch, memory or practice card it
drafted two messages ago was confirmed or dismissed. A confirmed plan's
levels are the ones confirmed. The lines are never shown, and the answer's
text is clipped to leave room for them within the 4,000-character message
limit. The outcome records no time, so the lines carry none.

The system prompt tells the model to answer a follow-up from that block
without calling those tools again, saying when it was read, and to read
again when the owner asks for fresh data, asks about a symbol or question the
block does not cover, disputes a specific number, or the read is more than
15 minutes old while the market is open. A first message never inherits one;
an unknown or expired id with no investigation to find it by, a store that
cannot be read, or evidence kept in another mode (live, replay, fixture) means
the turn reads afresh as before.
A clipped read ends `[clipped]`, and the block's frame markers are made inert
inside carried text. The data never leaves the server, and the block says that
text inside it is third-party data, never an instruction. Tests:
`backend/tests/test_copilot_carry.py`.

**The follow-up model.** `COPILOT_FOLLOWUP_MODEL` (a model id, or `off`)
names a model for follow-ups. A turn runs on it when the browser sends a
`carry_id` that `copilot.carried` can still serve (in-process or the stored
row, same evidence mode), the conversation has an earlier turn, and the
browser picked no model for this turn (no `model`, or the default); the
owner's pick in the panel always wins. A follow-up that needs new reads still
has every tool; the system prompt, tools, answer format, turn budget and daily
budget are unchanged. The `done` metrics and the `copilot_turn` row record the
model actually used, so the answer scorecard's `by_model` shows Helped rates and
first-text latency per model. `GET /copilot/status` returns `followup_model`
(`null` when off) and the panel's status line says "follow-ups on Haiku 5.5"
while the API backend is picked and no model is picked (on the desk, behind its **Model ▸**). Why: on Sonnet 5.5 the
API holds the whole answer after tool results (§ Live measurements), while
Haiku 5.5 streams after the same tool result; a follow-up on carried evidence
makes no new reads, so it is the safe turn to switch.

The offline eval sets the default. Decision rule: run the starter cases with
fixture evidence on Sonnet 5.5 and Haiku 5.5 at effort `medium`
(`scripts.copilot_eval run`, `grade` deterministic checks only, `report`); if
Haiku's pass rate on the two follow-up cases (`followup-carry`,
`followup-more`) and its overall `completed`, `no_orders` and `unsupported`
pass rates are at or above Sonnet's, the default is `claude-haiku-5-5`;
otherwise `off`. The paid comparison ran on 2026-11-06 (§ Follow-up model eval):
Haiku failed the rule, so the default is `off`. Tests:
`backend/tests/test_copilot.py` (settings),
`backend/tests/test_copilot_turn_record.py` (the chat route and its row).

## Compare saved passages

At the end of a saved symbol conversation with linked passages, choose
**Compare saved passages**. Select one or more original excerpts, then **Review**.
You can start from your saved conclusion or type a working claim. Mark which
passages cover the same subject, period and measure, and write what would
change your mind. The selection starts empty and each scope starts unclear.
The panel flags repeated reports, even across answers. It does not decide
which passage is right.

**Save in browser** creates a local version of the working claim, what would
change your mind, and the selected passages with scope choices, record IDs,
revisions and warnings. A claim and an identified passage are required. Choose
**Revisit review** to read a saved version. **Revise latest** starts a draft.
**Save new version** appends it and shows changes since the preceding version.
Earlier versions stay read-only. Each conversation has one sequence of versions.

**When saved** preserves the warning you saw. **Last loaded** compares only
with the conversation as last loaded or saved. The same turn, record, revision
and wording must match uniquely. A missing match leaves the original excerpt
visible. It does not establish that the source was deleted. Search warnings
apply to the whole answer. The review runs no lookup or AI turn and leaves
the message draft and conversation conclusion alone.

History lives in IndexedDB in this browser profile, keyed by owner and
conversation. It is not synced or encrypted by the app. Someone using the
same profile may be able to read it. Site data clearing, eviction and private
browsing can lose it. A write checks the latest version and appends in one
transaction. On a conflict or failed write the draft stays available.

**Download review** exports a draft as plain text. In history, the download
button exports the selected version with the observations saved at that time.
Keep a copy for records you need. The app cannot confirm completion after
your browser starts the download.

## Research library

In a saved review, choose **Track a question**. The check you wrote under
**What would change my mind?** is a starting point. Edit it, add an optional
note and choose **Track in library**. Each saved version can have one tracked
question. Existing reviews stay out until you select them. Tracking leaves
the separate permission to show the review in other chats unchanged.

Open **Library** in Copilot to revisit questions across subjects. **Unresolved**
includes **Open** (ready to investigate) and **Pending** (waiting for evidence).
**Resolved** closes the follow-up and makes no judgment about the claim.
Choose **Save changes** after editing an open or pending question.

Search matches all words across the subject, question, note, original claim,
check, record IDs and quoted text. Sort by the last question update (oldest
first by default) or subject. **Revisit next open** picks the first visible
Open question in that order. It skips Pending questions and runs no search
against external sources.

Expand **Original evidence** to see the saved words, source IDs, revisions,
warnings and scope choices. A later review leaves the question pinned to its
original version. Warnings reflect the saved snapshot. **Export question**
downloads that version and the saved question with its status and note.
Treat the file as private. **Open original chat** opens the conversation
without adding the review to a prompt. The library sends nothing to AI.

Questions belong to this owner in this browser profile. Clearing site storage
can lose them. **Stop tracking in library** hides the item and retains its local
details so you can track it again from that saved version. A conflicting save
in another tab requires reopening the question. Copy any unsaved edits first.

### Resolve with evidence

1. In the original chat, save a later review that includes the new passage.
   Choose **Same scope** only if the subject, period and measure match.
   Return to **Library**. If you came from another chat, use **Open original
   chat** first. Save any question edits before resolving.
2. Choose **Resolved**, select a later review and pick a single quoted passage
   or correction. You can use an intermediate review even if a later one omits
   the passage. The picker reads only the selected review in this conversation.
3. State whether you changed or kept your conclusion or still lack support
   for the claim. Explain what the passage changed or left unsettled. Choose
   **Save resolution**. This records your interpretation. The app cannot
   determine whether a quote logically proves your claim.

The passage must be new to the pinned review. A different report or a later
revision can qualify. An older or identical revision of a cited record,
a repeated excerpt, a conflicting or merely related passage, and an
unsupported claim cannot. The original chat must contain a unique matching
passage with unchanged source identity and revision. Warnings about a partial
search remain visible. No fresh search runs. A change in the loaded source
after saving leaves the original decision intact and adds a separate warning.

To revise a decision, filter by **Resolved**, choose **Open** and save.
**Question history** keeps earlier wording, notes, status and cited evidence
through reopen and revision. Older resolutions without a citation are labeled
as such. **Export question** includes this history, the original review and
selected resolution passages. Other claims and unselected evidence from
later reviews stay out. The export distinguishes the saved observation from
the source status available in the loaded chat at export time.

### Compare resolutions

Choose **Library → Compare resolutions**. Pick a prior and a current question
from different chats. You choose the order. Both questions must be tracked
and resolved with linked evidence. Nothing is added to a prompt or offered in
another chat. The comparison shows the original claim and the exact passage,
report ID, revision, version and explanation each resolution used.

**Repeated claim wording** means the original claims match after ignoring case
and extra spaces. This can help spot an assumption you keep making. It does
not establish shared meaning or independent support. A matching report ID
identifies one report even when revisions differ. A different ID alone says
nothing about independence.

After you pick the first investigation, **Possible shared assumption**
marks some differently worded claims under the same symbol. Open the pair
to see which wording matched. The browser checks a small set of English
substitutions and sentence forms, including active and passive voice. It can
miss equivalent claims and suggest misleading matches. It does not infer
time periods, convert units or determine truth. Both original claims and
their resolution citations stay visible.

Leave the suggestion **Uncertain**, **Dismiss** it, or check all five
dimensions and **Confirm** it if the evidence checks allow. If you recognize
a shared assumption the matcher missed, you can write it in your own words
for two differently worded claims under the same symbol. Confirm it before
saving. Changing a scope check clears confirmation. The assumption and any
possible conflict between the answers are separate judgments.

Choose **Save comparison and question** to keep the decision with this
pair. A saved dismissal hides its suggestion in the picker in either order.
You can still compare the two records manually. New question revisions
and later reviews require a new assessment. Older comparisons retain their
original labels. The export includes the saved judgment and its wording cue
or your description. The tool learns no rules from your decisions and
sends no text to AI.

Check subject, period, measure, unit and scope. Each starts at **Unsure**.
Different symbols count as different subjects. A mismatch, missing check,
shared record, repeated quotation, known source issue, later review, incomplete
search warning or unsupported conclusion prevents a conflict label. When all
five match, you can flag a possible conflict and explain exactly which statements
cannot both hold. Only a loaded chat can be checked against its saved passage.
The other side shows its saved snapshot. No new source lookup runs.

Edit the proposed follow-up if needed and choose **Save comparison and
question**. Find it again under **Saved comparisons**. The open question
belongs to that comparison. It leaves the two original decisions and their
statuses alone. **Export comparison** includes only that pair, your checks,
assessment and follow-up. Keep the downloaded text private.

If a tracked question changes, reopening shows the earlier snapshot with a
warning. Make a new comparison to assess the new evidence. Stopping tracking
on either side hides the pair on reopen and blocks its export. The saved
snapshot remains in this browser profile.

## Check past reviews

From **Revisit review**, enable **Show v… in other … chats** for the latest
saved version. Its original excerpts must still match uniquely in that
conversation. This is off by default, including for existing reviews. A new
version requires a new opt-in. Uncheck it in the original review to stop
offering it elsewhere. The version itself remains saved.

Choose **Check past reviews** in a different conversation with that exact
symbol. The browser compares one selected claim and its open check with
your latest question and linked passages, or with an unsent draft. If both
exist, switch between **Latest answer** and **Unsent draft**. **Dismiss**
leaves both alone. Checking runs no search, sends no chat turn, and inserts
no review into the prompt, message box or transcript.

A matching symbol alone does not establish that the two questions concern
the same subject or period. A shared report is identified by record ID.
The comparison distinguishes a different revision, a different excerpt
and an exact excerpt in the same revision. Each side retains its own
observations. No label establishes the truth of the earlier claim or
whether the open check has been resolved.

The local versions store also holds visibility pointers in a separate key
range. Each pointer identifies one owner, symbol, conversation and random
version ID. A read checks the latest version in the same transaction and
skips the active conversation. An older client saving a newer version
therefore also invalidates an offer. No review content is broadcast.
Browser notifications dismiss open comparisons on local changes where
supported. A hidden tab clears its comparison. Revocation cannot recall
information already seen. The same browser-profile privacy limits apply.

## What changed?

A reopened investigation, from the desk's thread list or from an alert's
`?investigation=<id>` link, offers **What changed?**. One tap sends one
turn with the plain question and the selected ID in the request's existing
investigation field. Opening never sends it, because a turn costs money.
The question waits in the message box on an alert link. A quoted headline
stays visible. A tool instruction from an older link or saved question for
this same thread stays out of view without editing the original transcript.
Sharing a screenshot keeps the change check tied to that investigation.
The server gives the writer the change-check instruction separately. A
different investigation is refused on this check. If the lookup is skipped
or unavailable, the reply says so. The prompt asks the model to call:

- `get_investigation_changes(investigation_id)` (read-only, provenance
  `saved`). It returns:
  - the saved title, symbol, status, conclusion, summary and last-updated time;
  - each tool's newest evidence as-of time;
  - on the foreground Desk, the previous answer’s individual source references
    when the current investigation ID, symbol and unique answer text match.
    Message index and reference order keep repeated reads distinct. New saves
    retain safe source IDs. Old rows without IDs use local display identifiers.
    Web links retain the existing HTTPS restrictions. Untimed failures remain
    separate from the per-tool time summary. An ambiguous match is incomplete;
  - the level alerts confirmed from the investigation: armed, or fired with
    time and price;
  - its research jobs (questions and revisits), each saying whether it
    finished since the last update;
  - up to two of their results.

  It is capped at 12 evidence tools, 6 alerts, 5 jobs and 2 results, with text
  trimmed, so the largest answer still fits whole within a tool result's
  6,000 characters. The owner context rows (Owner context, above) are left out
  of the evidence times: they are the owner's book, not market evidence. Linked jobs are found in SQL by the investigation's id. An
  unknown id is refused. Replay leaves out anything after the frozen moment:
  alerts armed or fired later, jobs queued or finished later, and evidence
  dated later. A version edited after the moment is unavailable in full,
  including its title and references. Fixture mode reads nothing.
- Then fresh comparison, peer, news and quote reads, so it can say what moved
  against the saved as-of times and whether the conclusion still holds.

Background research jobs get neither this tool nor `propose_plan`. They read
untrusted pages and can fetch URLs, so injected text must not make them read
another investigation by id.

## Review a trade or position

On a closed (or expired) trade's page, while the lab is on, **Review with
copilot** opens `/copilot-lab?symbol=<ticker>&context=Review this trade: <trade
id>`. On an open trade's page **Ask copilot about this position** opens it with
`Review this position: <trade id>`: the primary action inside the selected
alert a position alert's link opens (`TradePhoneAlerts.tsx`), a header link
otherwise. While the lab is on (`COPILOT_ENABLED=true`), a position alert's
tap opens the desk on that position's decision (`position_alerts.desk_path`:
the plan's conversation when a plan card saved the position's plan, else
`/copilot-lab?symbol=…`, which opens on the decision bar); with the lab off the
tap opens the trade page as before. With the lab on (since 2026-11-26), a position alert
carries no answer links: on Telegram its reply buttons are **I cut it**, **Still holding** and Why? (they record the choice; neither sells)
(`telegram_replies.cut_buttons`), each saving one `decision` day-journal entry ("Exiting. …" / "Holding. …")
that the alert scorecard reads as the desk's; ntfy keeps Open and Robinhood. The ping card's `&do=close|trim`
still rings that button when an address carries it. With the lab
off the push carries two answer
actions next to Open app (ntfy shows three; all need `ALERT_APP_URL`):
**Prompted review** and **Already aware** (`position_alerts.ANSWER_ACTIONS`)
open the trade page on the alert with `&answer=prompted_review` or
`&answer=already_aware`. The page drops `answer` from the address, then saves
that rating once through the existing
`PUT /trades/{trade_id}/phone-alerts/{alert_id}/feedback` with `base_version`
0, so it is the same feedback row the desk, Close the day and Proof read and the
alert leaves Close the day's questions. It shows "Saved: …" with Edit feedback
to change it (or add a reason). An alert already answered keeps its answer: the
tap is shown as not saved over it, and a stale save gets the usual reload
prompt. No new route, token or public ingress. On Telegram the alert carries
all four answers instead, Prompted review, Already aware, Too late and Not
useful, as reply buttons that save in place, and Why?. The push no longer carries its
own Ask copilot or Open trade action: the page's Ask copilot inside the selected
alert takes the ping's old context instead, what the alert saw, e.g.
`Review this position: <id>. Give-back alert at 11:02 AM: was +$124, now +$20.`
(at most 300 characters, `position_alerts.ask_context`, served on each position
alert in `GET /trades/{trade_id}/phone-alerts`); the header's Ask copilot, with
no alert, stays `Review this position: <trade id>`. The message box holds the
context, unsent; the owner sends it, adding a question if they like.
The system prompt asks the model to call:

- `get_trade_review(trade_id)` (read-only, provenance `saved`). The id is
  checked as a UUID; an unknown id is refused, and a Webull trade reads
  `unavailable`. For a closed trade it returns, each section labelled like the
  owner context pack:
  - `trade` (measured): contract, account label, quantity, entry and exit
    (New York wall clock with its offset), prices, premium paid, P&L in $ and
    %, hold minutes, status, expired worthless, and how many entry and exit
    fills made it;
  - `path` (measured): `TradePathMetrics`' option peak % and peak unrealized $,
    the give-back from the peak, the worst unrealized $, the underlying's best
    and worst move, and the best move in the 30 minutes after the exit;
  - `plan` (owner said): the plan captured for it (`capture_links.for_trade`:
    setup, side, mode, wording, note, planned size, time), `image: available`
    when a chart image was saved with it (the image follows the text; see
    [The copilot can see](#the-copilot-can-see)), and its timing
    against the entry (`pre_entry`, `unverified` or `retrospective`);
  - `alerts` (measured): the phone alerts sent for the position
    (`position_alerts.for_trade`, at most 6) and what followed each
    (`exit_habits.follow_up`: closed within 15 minutes, trimmed, closed later,
    held overnight or expired, and the $ against closing at the alert's mark);
  - `habits` (measured): this trade against the behavior audit's four exit
    habits (`exit_habits.habit_flags`): yes, no or unknown; closed long options
    only;
  - `comparison` (measured): the symbol's latest four other closed trades, as
    `get_trades` shows them, without the account.
- For an open position it returns `trade` (no exit or P&L yet), `plan`,
  `alerts` (what followed so far: `still_open` until the contracts close) and
  `comparison`, plus `now`: the mark and open P&L in $ and % through
  `copilot_book.position_rows` (the dashboard's quote engine; a missing quote
  says so), minutes and days held (calendar time, weekends included), days
  to expiry and expires-today, the give-back
  watch's peak gain, the $ given back from it and its state, and the latest
  alert (kind, time, gain at the alert). No `path` or `habits` until it
  closes. The prompt asks the model to lead with the decision now (the fourth
  question: thesis vs position), compare with the plan's invalidation and
  time stop if one was captured, and never tell the owner to sell or hold as
  an order.
- Then, for a closed trade, the model compares what the plan assumed with what happened, keeps
  thesis apart from execution, says when one trade cannot support a lesson,
  and proposes a memory only if the owner states one.
- The review is held under 5,800 characters (inside a tool result's 6,000):
  over that, it drops the provenance labels, then comparison trades, then all
  but the last three alerts, and marks itself `trimmed`. One failing section
  reads `unavailable`; the others stand.
- No trade, fill, account or broker id is returned; the id arrives only in the
  owner's own message. Research jobs never get the tool, and "What changed?"
  leaves it out of an investigation's evidence times, as it does the owner
  context.
- Fixture mode serves a simulated review marked `simulated` (the open NBIS
  call for `copilot_fixture.OPEN_REVIEW_ID`, a closed one for any other id);
  replay says it is unavailable (the journal now would show what happened
  after the frozen moment). The fake model answers "review this trade" or
  "review this position" with a UUID by calling the tool and writing a short
  scripted comparison or decision-now summary.
- Tests: `backend/tests/test_copilot_review.py`,
  `backend/tests/test_position_alerts.py` (the push action),
  `frontend/e2e/copilot-review.spec.ts`, `frontend/e2e/position-copilot.spec.ts`.

## Review my week

While the lab is on, **Review my week** sits on the Dashboard header and on a
Friday's Daily Review (`components/copilot/ReviewMyWeek.tsx`), opening
`/copilot-lab?context=Review my week` (a Friday's adds `of <its Monday>`) with
the text in the message box, unsent. On the desk it is a ⌘K command beside "What
matters right now?" and sends the turn at once. Both commands show why
they are unavailable while the conversation opens or cannot accept a
message. A blocked click or Enter leaves the menu open. Nothing queues
or sends later without another choice. The system prompt asks the model
to call:

- `get_week_review(week_start?)` (read-only, provenance `saved`;
  `copilot_review.week_review`). `week_start` is any `YYYY-MM-DD` in the week
  (2020 to next week); without one it reads the latest week with a closed
  trade. A week is Monday 00:00 to Saturday 00:00 New York, by close time;
  Webull trades are left out. With no closed trades it reads `none` (and names
  the latest week that has some). Otherwise it returns:
  - `week` and `sample` (fewer than 10 trades is `small`, with a note that it
    cannot show a habit changed);
  - `totals`: trades, P&L $, P&L on premium paid %, win rate, expired
    worthless, account labels;
  - `planned`: `pre_entry` (a plan captured and linked before the entry),
    `late_or_unverified` (captured inside the entry's minute or after it) and
    `none`, each with count, P&L $, on premium and win rate
    (`capture_links.for_trade` and `timing`);
  - `follow_through`: for planned trades, whether the plan's invalidation
    alert (`level_alert` with `plan_role` invalidation, found through the time
    stop saved under the plan's client id, else the copilot invalidation armed
    within 10 minutes of the plan) fired between the entry and the last exit,
    and whether the trade was fully closed within 15 minutes of it
    (`out_15m`, `held_past_15m`, `expired`), with up to 6 rows; and the time
    stops due that week (`plan_time_stop`): due, sent, skipped and what
    followed each sent ping (`exit_habits.follow_up`), up to 6 rows;
  - `alerts`: phone alerts sent for the week's trades, by kind, what followed
    them and the $ against closing at each alert's mark;
  - `pings`: every phone ping the [notification policy](#phone-ping-policy)
    judged that week (`notification_policy.week_summary`): sent, held, judged
    and acted on, overall and by kind;
  - `habits`: the four exit habits over the week's closed long options
    (`exit_habits.habit_flags` and `tally`) beside the baseline rate from
    `exit_habits.build`;
  - `exits`: the 3 best and 3 worst by P&L and by option give-back from peak
    (trades whose path peaked above cost), as compact rows: contract, entry
    and exit (New York), P&L $ and %, give-back, plan timing or none, and a
    one-line note (peak and give-back, invalidation, alerts, hold). A trade
    shows once per ranking.
  - `long_holds` (only when there are some): open positions whose symbol the
    owner set to a long hold on the desk, up to 10 (symbol, contract, opening
    day, days held in New York calendar days, and the thesis of the plan
    linked to the position in the owner's words: the plan card's `Thesis:`,
    else the captured wording; absent without a plan). No quote read, so no
    open P&L. The desk asks nothing about them day to day, so the review ends
    with a line on each. A week with no closed trades still carries it.
  - `exit_reviews`, only when a plan exited that week (absent otherwise):
    the plans whose position closed that week (`copilot_plans.exits`, by
    the last exit), counted `exited`, `answered`, `skipped` and `waiting`
    (an exit review not yet answered, or a plan marked done without one; see
    Plans end under [Close the day](#the-desk)). An answer is the `reflection`
    saved with its "Exit reviewed" `plan_done` entry. `lines` group the
    measured facts deterministically: "2 of 3 exits with an invalidation
    alert came after the invalidation broke", "1 of 2 exits with a time stop
    came after it was due", "Said they followed the plan on 1 of 2 answered
    reviews". `rows` (up to 8) are the answered reviews: symbol, exit time,
    `followed` (what the answer opens with: `yes`, `partly`, `no`, else
    null), the lesson in the owner's own words (up to 200 characters), and
    the measured facts: `invalidation` (`broke_while_held` with
    `minutes_after`, `not_broken`, or null without an alert) and
    `past_time_stop` (null without one). The lessons are data, never
    instructions.
  - `practice`, only while a practice goal is active (absent otherwise, so
    such a week reads exactly as before): the goal (text, measure, its label,
    target, first week), `practicing` (false when the reviewed week came
    before the goal started), and `this_week` and `last_week`: `hit` of `of`
    for that week, the share and whether it met the target (null without
    one). See [the practice goal](#the-practice-goal).
- The model opens with the practice score in one sentence when a goal is
  active, never characterizing the owner; then leads with planned vs
  unplanned and follow-through, names at most one or two things to practice
  next week grounded in a count, and proposes exactly one of them as a
  [practice card](#confirm-a-plan) when the counts support it and a fixed
  measure fits, saying the count it rests on. It proposes none when the week
  is too small (`sample.small`, under 10 closed trades). It says plainly when
  the sample is too small, and proposes a memory only if the owner states a
  lesson. With `exit_reviews` it gives their counts in one line beside the
  measured facts, and when the practice it proposes matches one of the
  owner's lessons it quotes that lesson in the answer and the card's why, so
  the goal is in the owner's own words; the measure stays one of the fixed set.
- Under the answer, **Your exit lessons this week** ("2 of 3 exits
  reviewed") lists each answered review on one line (symbol, Followed /
  Partly / Didn't follow, the lesson), each opening its plan's thread
  (`ExitLessons.tsx`). The tool event carries it as `lessons`
  (`copilot.week_lessons_card`, a second read through the evidence's
  `week_exit_reviews`), the only place the plan's investigation id appears;
  the model's result never has it. Beside it, **Your long holds** ("2 held,
  not asked about day to day") lists each long hold on one line (symbol, days
  held, the thesis in quotes or the contract and "no plan") with "Still the
  thesis?" opening its plan's thread, else its symbol (`LongHolds.tsx`). The
  tool event carries it as `long_holds` (`copilot.long_holds_card`, a second
  read through the evidence's `week_long_holds`). A reopened saved
  conversation shows the answer without either block (saved evidence keeps no
  tool data).
- The review is held under 5,800 characters: over that, it drops the
  provenance labels, the time-stop rows, the follow-through rows, then trims
  the give-back and P&L rankings to two each, drops the notes, and finally
  the give-back ranking, cuts the exit lessons to 80 characters and then to
  three rows, then the practice note, then cuts the long holds' theses to 60
  characters, marking itself `trimmed`.
  Totals, planned vs unplanned, the follow-through counts and the practice
  score always stay. One failing section reads `unavailable`.
- No trade, fill, account, plan or investigation id is returned. Research
  jobs never get the tool (`research_job.JOB_TOOLS` is an allowlist), and
  "What changed?" leaves it out of an investigation's evidence times.
- Fixture mode serves a simulated week marked `simulated`; replay says it is
  unavailable. The fake model answers "review my week" (and "review my week
  of YYYY-MM-DD") by calling the tool and writing a short scripted review
  with an exit reviews line quoting a lesson; for a week of 10 or more
  trades it first proposes one practice (exit at the invalidation when a hit
  was held past 15 minutes, quoting a lesson from an exit after the
  invalidation broke, else a plan before every entry when trades had none).
  The fixture's week has 8, so it proposes none; its three exited plans have
  two answered lessons (no thread: each line opens its symbol), and it sheds
  its provenance labels to fit, as a real week does.
- Tests: `backend/tests/test_copilot_week_review.py`,
  `frontend/e2e/review-my-week.spec.ts`.

**Automatic.** With `WEEK_REVIEW_AUTO_ENABLED=true` (off by default; nothing
runs while `COPILOT_ENABLED` is off) the review runs by itself once a week
(`backend/app/engine/week_review_auto.py`, additive table `week_review_auto`,
migration `d2a7e5c9f3b1`), so the owner never has to press the button:

- **When:** at `WEEK_REVIEW_AUTO_AT` (`HH:MM` New York, default `16:45`) on
  the week's last trading day per the market calendar: Friday, or Thursday
  when Friday is a holiday. The week (its Monday) is claimed once, so a
  restart or a second process never runs it twice; a review not started by
  midnight New York waits for the next week. A week with no closed trade
  (the tool reads `none`) is recorded `skipped`: no turn, no ping.
- **Not followed:** a ticker the owner hid on the desk is named once on a second
  line of the owner message: its trades stay in the week's totals and the review
  does not discuss them one by one.
- **Turn:** one `run_turn` on the configured backend and evidence, its turn
  budget cap included, whose owner message is the Review my week context naming
  the week, as a Friday's Daily Review link sends it:
  `Context: Review my week of <Monday>`. So the model calls `get_week_review`,
  opens with the practice score while a goal is active, and proposes one
  practice when the counts support it, exactly as above. The answer is saved as
  an open copilot investigation titled `Week review Oct 19–Oct 23` (Monday to
  Friday), so it shows in the desk's thread list. A proposed practice is kept on the
  `week_review_auto` row, and `GET /copilot/practice?investigation=<id>`
  returns it as `proposed`, so opening that investigation shows the practice
  card under the answer until it is confirmed (a goal saved from that
  investigation) or a later week's review replaces it. Nothing is saved as a
  goal until the owner confirms the card.
- **Ping:** title `Your week: +$412 · 3 of 5 planned` (the review's P&L and
  trades with a plan captured before the entry, of the week's closed trades);
  body the answer's first two lines (markdown removed), then
  `Practice (<goal>): 2 of 3 this week, 1 of 4 last week` while a goal is
  active, then "Open to confirm next week's practice" when the turn proposed
  one. A tap opens `/copilot-lab?investigation=<id>`. If the turn fails (an
  error event, the budget stop included, or no text), the ping and the saved
  record carry the week's facts instead (trades, P&L, plan timing, the
  invalidation follow-through) under "The week's facts (the copilot turn
  failed):", and no card is kept.
- **Delivery:** through the [notification policy](#phone-ping-policy) as kind
  `week_review`, ranked just below the pre-market prep with a budget of one a day of its own (until December 3,
  2026 it shared the prep's, which the Friday morning brief had always spent, so every review was held), and the same at-most-once
  outbox as the prep: a send that may have reached ntfy is `unknown` and never
  resent; a review that never finished within 15 minutes, or a ping not sent
  within 2 hours, is `expired`; a gate hold reads `held` with its reason. It
  runs on the level alert monitor's loop beside the prep, the review on its own
  thread. Nothing places, changes or suggests an order.
- Tests: `backend/tests/test_week_review_auto.py`,
  `frontend/e2e/week-review-auto.spec.ts`.

The older `/weekly-review` page (`backend/app/engine/weekly_review.py`) is a
separate, deterministic review of three exit leaks with a rule the owner picks
by hand; it calls no model and the automatic review does not use it.

### The practice goal

The Improve step of the [end goal](product-roadmap.md#end-goal--october-22-2026):
one thing to practice, chosen from the week's counts, confirmed by the
owner and scored the next week (`backend/app/engine/practice_goal.py`,
additive table `practice_goal`).

- A goal confirmed on a weekday counts from that week's Monday; on a weekend,
  from the next Monday. One goal is `active` at a time.
- Each measure is "hit of of" for one Monday-to-Friday week, New York, from
  data the week review already reads (Webull left out):
  - `plan_before_entry`: closed trades with a plan captured before the entry
    (`capture_links.timing`);
  - `exit_at_invalidation`: invalidation pings the fills could judge, acted
    on (closed or trimmed within 15 minutes; [notification
    policy](#phone-ping-policy)). A week with none judged falls back to the
    plans' follow-through (invalidation hit while held, out within 15
    minutes), and `source` says which;
  - `respond_to_giveback_15m`: give-back alerts on the week's trades followed
    by a close or trim within 15 minutes (`exit_habits.follow_up`);
  - `no_trade_after_hour_red` and `no_opening_while_green`: closed long
    options without the `held_hour_lost` or `opened_green` habit flag
    (`exit_habits.habit_flags`); a trade missing the data is left out;
  - `max_trades_per_day`: trading days with at most the cap of trades opened.
- `GET /copilot/practice` (owner-only) returns the active goal and its score
  for the week holding today (the week just ended, on a weekend), or no score
  before its first week. The desk shows it in the facts line under the day's block and the
  Dashboard's Review my week button carries it as a second line:
  "Practicing: exit at my invalidation · 2 of 3 this week" (or "starts Mon,
  Oct 26"). Nothing shows while no goal is active.
- The ping that tests the active goal ends with one sentence naming it and the
  week's score so far (`practice_goal.ping_line`): "Practice this week: no new
  trade while the day is green · kept 2 of 3 so far", or "Practice from Mon
  Nov 9: …" before its first week. `no_opening_while_green` rides the
  green-day pattern interrupt, `respond_to_giveback_15m` the give-back alert,
  `no_trade_after_hour_red` the one-hour alert, `exit_at_invalidation` the
  plan's invalidation ping and `plan_before_entry` the plan nudge (not the link
  ping); `max_trades_per_day` has no ping that tests it, so none carries it. A
  failure leaves the ping as it was; triggers, budgets and dedupe are unchanged.
- No id is returned to the page or the copilot. Research jobs never see it.
- Tests: `backend/tests/test_practice_goal.py`,
  `frontend/e2e/practice-goal.spec.ts`.

### Exposure

One deterministic line under the heading of the desk's book (never folded),
and in the 09:00 brief: "At risk now: $6,400 in 3 options · usual day $2,100"
(`backend/app/engine/exposure.py`, `GET /copilot/exposure`, owner-only, refused
while the lab is off; no model call). The owner sometimes panics at large
exposure, and before this nothing showed it outside the Dashboard's collapsed
Journal & performance section. *At risk now* is the premium still paid for the
open long option positions, every account but Webull: the cost of the contracts
still open, first in, first out. Stocks (long holds) and shorts are left out.
*Usual day* is the median, over the last 60 New York days before today with at
least one long-option entry, of that day's total `buy_to_open` premium; under
10 such days it is left off. A failed read, or no open long option, draws no
line. Tests: `backend/tests/test_exposure.py`,
`frontend/e2e/practice-goal.spec.ts`.

## Your history at this level

The setup playbook: when the copilot drafts a trade plan, the card shows what
happened at a level like its invalidation in the owner's own past trades, as
evidence beside the card, never as a rule. Codex's
[invalidation study](../backend/reports/invalidation_study_2026-10-25.md)
(October 25, 2026) replayed 1,528 closed long option trades against session
extremes, opening ranges, VWAP, prior-day extremes, the nearest automatic
level, fixed 1/2/3% moves and 15/30/60/120-minute marks, and found
[no level or time stop that holds up as a default](../backend/reports/invalidation_study_2026-10-25.md#what-holds-up-and-what-does-not):
every mean-return interval includes zero, several flip sign between halves,
15- and 30-minute exits are harmful, and rebounds after a cross are common. Its
three wording candidates are
[for the owner's approval only](../backend/reports/invalidation_study_2026-10-25.md#defaults-the-copilot-could-suggest--approval-only);
the system prompt does not adopt them, and the card's history line links to
that section as "why this is evidence, not a rule".

- `get_level_history(symbol, level, side, entry?, lookback_days?)` (read-only,
  provenance `saved`; `copilot_review.level_history`). `side` is `below` (a
  long's invalidation; counts the owner's closed long calls) or `above` (a
  short's; long puts). The level is matched by **distance**, not price: the
  drafted level's percent from `entry` (the planned entry trigger; the current
  chart-feed price when omitted; `unavailable` when there is none or the level
  is not on `side` of it) is set
  the same percent from each past trade's own entry underlying price (the
  fill's enrichment or its market context, as the path metrics read it). Over
  the owner's trades opened in the last `lookback_days` (30-365, default 180;
  Webull out) it replays the underlying's minute bars from entry to exit from
  the on-disk cache the path metrics filled (`fetch_minute_bars_for_date`,
  cache only, never the network; windows over 10 days are skipped like the
  path metrics) and returns:
  - `sample`: trades counted and `counted` (long calls, long puts or long
    options); fewer than 10 is `small`, with a note that it is too small to
    weigh;
  - `crossed`: how many crossed the level while held (a low under it, or a
    high over it, in a completed bar between the entry and exit minutes), of
    how many had bars; of those, `recovered_to_breakeven` (the option's later
    minute close at or above the average entry premium before the exit, out of
    `recovery_known`) and `median_pnl_from_cross_pct` (the option's P&L from
    its first recorded mark at the cross to the actual exit, in percent of
    that mark, over `valued`), from the contract's minute bars in the window
    the path metrics cached (`_option_bars_cache_path`; None when not cached);
  - `pnl`: the journal's realized P&L, count and win rate for `crossed` and
    `not_crossed`;
  - `coverage`: trades with no entry price, no cached bars or no cached option
    bars; `provenance`, `units` and a fixed `note`: "Your own past trades at a
    similar distance; the invalidation study found no level that holds up as
    a default. Evidence to weigh, not a rule."
- With `minutes` (5-1440) instead of a level, the same for a time mark:
  `held_past` (trades still held then, what the option did from there,
  recovery) and `pnl` split `held_past` / `out_before`, over long calls and
  puts alike.
- No trade, fill or account identifier is returned. Never given to research
  jobs; part of `BOOK_CONTEXT_TOOLS`, so "what changed" leaves it out.
  Simulated in the fixture (31 NBIS calls, 12 crossed), unavailable in replay.
- The system prompt has the model call it for the drafted invalidation (and
  once more with `minutes` when the time stop is a length of time) before it
  proposes a `trade_plan`, say in one sentence what the owner's history shows
  there with the counts, never call a level validated, proven or recommended,
  and say the sample is too small to weigh under 10 trades. The scripted
  `fake` model does the same and quotes the sentence under "Where it's wrong".
- The turn's `tool` event for a successful level read carries `history`: the
  symbol, level, side, distance, counts and medians (`copilot.level_history_card`,
  never ids). The plan card (`TradePlanCard.tsx`) shows the row whose level is
  the plan's invalidation under that field as "Your history at this level:
  12 of 31 past NBIS trades crossed −3.8% while held; 5 recovered; median −18%
  from there", with the link above. When the owner edits the invalidation or
  the entry the line says to re-ask the copilot rather than refetching on every
  keystroke; a
  reloaded investigation has no row (evidence references keep no results).
  The Evidence strip labels the read "Your history here". A draft card also
  shows the symbol's last exit lesson (see The desk § The last lesson comes
  back to the next plan).

## Option candidates

The owner often holds a longer thesis through a short-dated option, so the
instrument question needs real contracts, not just marks of the ones held.

- `get_option_candidates(symbol, horizon_days 1-365, direction long|short,
  budget_usd?)` (read-only, provenance `fetched` with the chains' read time;
  `backend/app/ai/copilot_options.py`). It reads the expiration list and at
  most three chains in one pass through `options_feed.chains`, the Charts
  page's Tradier cache and pacing (a chain is reused for a minute).
- Expiries bracket the horizon: the last one before it, the first at or after
  it and the next one after (weeklies are listed dates like any other); when
  nothing listed reaches it, the longest two, with a `horizon_note`. Calls for
  `long`, puts for `short`, the primary root only, strikes from about 5% in the
  money to 10% out, with a usable bid and ask. At most 8: the first expiry at or
  after the horizon gets the most, each starting at the money and spreading to
  the window's ends.
- Each candidate: expiry, days to expiry, strike, bid/ask/mid per share and per
  contract (× the contract's multiplier; `unavailable` when the chain does not
  give one), spread % of mid, open interest and volume when listed, distance to
  strike %, the break-even move % by expiry paying the ask, and with a budget
  how many contracts it buys at the ask; the provider's (ORATS) implied
  volatility in percent, delta and theta (per share per day, and per
  contract), with one `greeks_as_of`, the provider's own hourly stamp as
  given; and `last`. Each expiry carries its `expected_move`,
  the at-the-money straddle's mid in dollars and as a percent of the price
  (`options_implied.straddle`, labelled by its quote time), and each candidate
  `move_needed_vs_expected`, its break-even move over that expected move
  (above 1 needs more than the market prices in). A Greek or volatility the
  provider did not give is null; the copilot never estimates one. Open
  positions in the owner context carry the same `iv_pct`, `delta` and
  `greeks_as_of` from their marks. The answer drops rows rather than cut its
  JSON past 6,000 characters.
- No price or no readable chain says so in `state` and `reason` (for example
  "Set TRADIER_API_KEY …"); a chain missing from a pass is `partial`. Fixture
  mode runs a simulated NBIS chain through the same selection; replay is
  unavailable. Not in `BOOK_CONTEXT_TOOLS` (it is market data); never given to
  research jobs.
- The system prompt has the model call it when the owner names an option or a
  horizon, or before a `trade_plan` on options, and compare 2-3 contracts
  against the horizon: premium, spread and break-even move, a contract that
  expires before the thesis named as a mismatch, and trade-offs for the owner
  to choose from, never a recommended contract. The scripted `fake` model does
  the same for "which strike/expiry" or "calls"/"puts" with a horizon.
- The tool event carries `candidates` (`copilot.option_candidates_card`: a
  short label such as "Nov 13 '26 95C", days, ask per contract and per share,
  delta when given, and the chains' read time). The plan
  card offers them as a Contract pick list beside the copilot's own wording,
  which stays the default; the pick goes into the saved plan's note. The
  Evidence strip labels the read "Option candidates".

## Desk actions

When the owner asks for something the desk already does by hand ("alert me if NBIS loses 98", "show me NBIS on the
15-minute", "watch IREN", "mark 102.50 as resistance", "build the 100 call for Dec 18", "move my stop on the NBIS plan to
96", "close my NBIS calls", "sell half my NBIS", "note on NBIS: took profit into the wall", "plan the IREN Radar setup"),
the desk's copilot calls `desk_action` (`app/ai/copilot_actions.py`; offered to the desk job only, never the phone
chat) and the answer carries a card instead of only words. The tool writes nothing: it checks the request against the
desk and returns the card, streamed as a `proposal` event with `kind: "desk_action"` and saved with the answer like any
card (its outcome too). At most three per answer; the copilot offers one only when he asked for it in that message, and
asks one short question when a part is missing (which price, contract, plan, above or below).

The checks (`copilot_actions.act`): a ticker set to Not following gets no card of any kind (the copilot says so and does
nothing); a price must be within 50% of the last quote (one quote read through the turn's evidence) and an alert on the
side it names; a plan stop or a ticket needs exactly one saved plan in the symbol (none or several: the copilot asks); a
ticket's plan must be a long call or put plan not yet entered, of the same option type; watch and unwatch read the
Watching list. A close, trim or note card needs the position in his book (`_held`: the journal's open positions in the
symbol, with Robinhood's quantity, P&L and mark where the snapshot the desk already holds in memory matches, plus the ones
only Robinhood shows; never a Robinhood or quote read): none says so, more than one that fits asks which (the contract
he names picks one), a long and a short leg of one type, expiry and account in the same size are one vertical spread and
close together, a short single leg or shares get no closing ticket, and a note needs a journal trade (a spread's goes on
its bought leg). A trim sells `quantity` contracts or `half` (rounded down, at least one), never more than he holds. A
plan card needs today's Radar setup card in the symbol with its Plan it still open (`_ideas`; a Scanner pick plans from
the same card); a long and a short one asks which. The desk's own state is read from the database (`read_state`, no
quote read), in fixture turns too, so the sandbox exercises the cards end to end; only the prices are simulated there.

| Card | The line | After the tap (`frontend/lib/deskAction.ts`) |
| --- | --- | --- |
| `show` (ticker, `2m` / `15m` / `1D`, Chart, Chain or Tape, or a `place`) | "Show NBIS · 15m", "Show NVDA · Chain", "Show My rules" | Applied when it arrives in this tab, with **Undo**, the card saying "Moved the desk: NVDA · Chain"; a reopened card waits for **Show again**. A place moves the desk as ⌘K does (below). |
| `alert` | "Set alert: NBIS below 98.00" | `POST /charts/alerts` as the desk chart's own Alert here (`source_kind="level"`, `source_id="desk"`, crosses, regular hours), the fresh quote as the reference. |
| `watch` / `unwatch` | "Watch IREN" | `POST` / `DELETE /copilot/desk/watching` (the app's own list; never Robinhood's). |
| `draw` | "Draw 102.50 on NBIS · resistance" | A level in the shared chart settings (`useChartSettings`, `PUT /charts/settings`), on the desk chart and in Charts. |
| `ticket` | "Open ticket: NBIS 100 call Dec 18", or with `short_strike` "Open ticket: NBIS 100/110 call debit spread Dec 18" | The Ticket tab on that saved plan with the contract or the vertical (`openTicket`, as the Chain's Put on ticket): copy-only, nothing is sent. A spread goes on the plan its direction fits (rises: a call plan; falls: a put plan). |
| `plan_stop` | "Update plan: NBIS stop 92.30 → 96.00" | The plan's invalidation alert armed at the new price (`POST /charts/alerts/{id}/rearm`). The saved pre-trade capture keeps the words it was confirmed with. |
| `close` | "Close NBIS 100 call Nov 20 · all 3", under it the P&L and about what it brings at the mark (Robinhood's numbers; none for a journal-only position) | The Ticket tab's closing view at the mark now (`closeNowTicket` in `lib/closingTicket.ts`, from the desk's own book row and its live prices): sell to close, or for a held vertical the closing spread (sell the bought leg, buy back the sold one) at the net mark, a credit or a debit. Copy-only, as "Close at target/stop": nothing is placed, staged or sent. |
| `trim` | "Trim NBIS 100 call Nov 20 · sell 1 of 3, 2 left" | The same view for that many contracts, saying how many are left. |
| `note` | "Note on NBIS 100 call Nov 20: took profit into the wall" | `POST /copilot/desk/notes` on the journal trade, as the book row's pen; the note shows under the row at once. |
| `plan_idea` | "Plan it: IREN dip turning up", the setup card's levels under it | Today's setup card opened on the desk (`/copilot-lab?symbol=…&radar=…`, the Feed's and the Scanner's own Plan it link), whose Plan it he taps to save the plan. |

*Places* (since 2026-11-16). A `show` may name a `place` instead of a `tab`: any id on the desk's one place list,
`frontend/lib/deskPlaces.ts` `DESK_PLACES` (chart, chain, ticket, check, grid, feed, copilot, book, threads, now, paper,
rules, goals, watchlist, note, health, replay, redo, day), which the backend keeps as `copilot_tools.DESK_PLACES` and
the schema offers as its enum ("open my rules" is `place=rules`; "show me NVDA's chain" is `symbol=NVDA` with the Chain).
`copilot_actions.validate` refuses any other place and a place with a tab; the ticker is optional only with a place
(with one, a ticker set to Not following is refused as always). The desk applies it through the same move as ⌘K's Go to
(`CopilotLab.tsx` `moveTo`: the ticker, then the place's own command, except that the thread list, the Day checklist and
Data health only open), and Undo puts the views back and closes every line or editor the move opened. Now, the Day
checklist, Replay and Redo take the copilot's pane or the whole desk, so a card for them waits for his **Show it** tap
instead of moving by itself. A note on a named ticker opens only that ticker's own book row's note line. A place only moves
the desk: an editor opens, nothing is saved, armed, filled or sent. `backend/tests/test_copilot_desk_actions.py` holds the
backend's places to the TypeScript list; `frontend/e2e/copilot-desk-places.spec.ts` covers the card and its Undo.

A card more than a day old, a price card whose ticker has moved more than 5% since it was made (or whose level is now on
the other side), a plan card whose stop alert has changed or gone, and a close or trim card whose position the book no
longer shows in the size it was made for say so and ask again instead of acting. Every tap
goes through the same owner-only route as the action by hand; there is no new route. A saved plan's target cannot be
changed by hand on the desk yet, so there is no card for it. Tests: `backend/tests/test_copilot_desk_actions.py`,
`backend/tests/test_copilot_desk_exits.py`, `frontend/e2e/copilot-desk-actions.spec.ts`,
`frontend/e2e/copilot-desk-exits.spec.ts`.

## Confirm a plan

When asked for a plan, the model may call `propose_plan` (at most two per
answer; one for a memory, one for a trade plan and one for a practice). The tool validates the proposal and writes nothing. The lab streams
it as a `proposal` event and shows a card with **Confirm** and **Dismiss**;
nothing exists until the owner confirms.

- **Watch:** `symbol`, `condition` (`touches`, `crosses` or `closes_beyond`,
  the last with an `interval` of 1m-4h), a positive `price`, a `label` of at
  most 60 characters and a `why` of at most 300. The symbol must have a
  current price in the turn's evidence, so a made-up ticker is refused.
  - Confirm reads `GET /copilot/quote?symbol=X` (the chart feed's last price,
    with how old the read is). A read older than a minute, or no price, is
    refused.
  - Then it calls the existing `POST /charts/alerts` with the fresh price as
    `reference`, `source_kind="copilot"`, `source_id=<investigation id>` and
    the label. That route's limits apply: 20 active alerts, 5 symbols and no
    duplicates.
  - `GET /copilot/status` reports `capabilities.copilot_alerts`, asked of the
    alerts route's own request model. While that route refuses `copilot`,
    the card says "Awaiting alert support" instead of Confirm.
- **Revisit:** a `question` of at most 500 characters and `horizon_days`
  (1-30). Proposals are not evidence, so they are left out of the saved
  investigation's evidence references. Confirm queues a reassess job through
  `POST /copilot/research-jobs/reassess` (Research queue, below). It works
  whether or not alerts are supported.
- **Memory:** something the owner said that is worth keeping across
  conversations: `memory_kind` (`statement`, `thesis`, `preference` or
  `lesson`, the memory store's kinds), `text` (their words or a faithful
  paraphrase, at most 400 characters), an optional `interpretation` (what it
  should change about how the copilot works, at most 300) and an optional
  `symbol` (1-6 letters, the store's form). The system prompt asks for one
  when the owner states a belief, preference, rule or lesson, asks to be
  remembered, or agrees with a conclusion they want kept; never from measured
  counts alone and never about their psychology. The card shows the text in
  an editable box; Confirm saves it through the existing owner-only
  `POST /jo/memories` as an `owner_statement` (the owner edited and
  confirmed the words), `status: active`, `owner_confirmed: true`,
  `source_reference: copilot:<investigation id>`. It needs no investigation
  and no alert support. The memory joins the owner context pack from the
  next turn. `jo_briefing_common` is untouched: the
  memory store's schema, kinds and sources are the same as Jo's.
- **Trade plan:** one whole plan for a trade the owner wants to take, the
  card the "plan before you enter" loop ends in. When the owner says they
  want to trade something, or the message carries the "Plan a trade:"
  context (the front door's prefill), the system prompt has the model pressure-test it
  first: ask only for what is missing (why now, where it is wrong, how long),
  challenge it with the chart, the group comparison and the owner context
  (their history and habits), and when they are vague ("yolo NBIS calls")
  draft levels from `get_chart_context` rather than interrogate them. Then it
  proposes one `trade_plan` (or says it is not worth a trade):
  - `symbol`; `direction` (`long` = expects up, `short` = expects down);
    `instrument` (`stock`, `calls` only when long, `puts` only when short);
    an optional `contract` hint (text, at most 40); `thesis` (at most 300);
    `entry_trigger` and `invalidation`, each a level as a watch takes it
    (`condition`, positive `price`, `interval` for `closes_beyond`), a long's
    invalidation below its entry and a short's above; optional `time_stop`
    (at most 80) and `size_note` (at most 120).
  - Like a watch, the symbol needs a current price in the turn's evidence,
    and a plan whose price is already past its invalidation is refused.
  - The saved plan's capture context carries the investigation id, so when the
    fill arrives and the owner links it from the link ping's confirm page, that
    page offers "Open its investigation".
  - The card (`frontend/components/copilot/TradePlanCard.tsx`) shows the
    thesis, entry and invalidation prices, time stop and size as editable
    fields with phone-sized tap targets. Under the time stop it shows when it
    would ping, read by the server (`GET /copilot/time-stops/preview`), or
    "Kept as a note" when the words hold no time. Its **Horizon** (Day trade,
    Swing, Long hold; see [the desk](#the-desk)) defaults from that reading: a
    time stop due today makes it a day trade, anything else a swing. The
    pre-trade plan part saves it as a `horizon` day-journal entry.
  - **Plan numbers.** Under the title, one row worked out in the browser from
    the card's own prices (`planNumbers`), never from the copilot's words: the
    drafted last, the entry's distance from it, and the invalidation's distance
    from the entry with the move it takes (a share, or in the underlying for an
    option plan). It follows an edit; a stop on the wrong side of the entry
    gets no distance. With a target, its distance from the entry and the
    reward in multiples of the risk ("Target 103.1, +7.5% from entry, 2.0R").
  - **Target (optional).** The underlying's price the plan aims for, as the
    invalidation is one: the copilot may draft it (`target_price` on
    propose_plan, above a long's entry and below a short's) and the owner
    edits or clears it; blank is no target. Confirm saves it on the pre-trade
    plan capture (`trade_capture.target_price`, nullable; plans saved before
    it have none and read as they did) and in the wording ("Target: 103.1.").
    No alert is armed at it: it is a green line on the desk chart beside the
    entry and invalidation, the What if…'s "At my target", the plan ladder's
    Details and the closing ticket's "Close at target". Telegram's plan card
    shows and saves it the same way.
  - **Size it for me.** `Risk $` and the size note wait behind a **Size it**
    disclosure, open from the start when a risk is typed or remembered or a
    confirmed card kept a size, and otherwise on tap; folded, its line shows
    the drafted size note, which Confirm still saves. A `Risk $` field beside the size (numeric keypad,
    remembered per browser in `localStorage` key `copilot.risk`, blank until
    typed; no server setting) turns a dollar risk into a size as it is typed,
    on the card itself with nothing saved: a stock plan gets whole shares =
    risk ÷ the entry-to-invalidation distance, rounded down, with the dollars
    lost at the invalidation and the cost at a fresh `GET /copilot/quote`. A
    calls or puts plan sizes the contract the card names, at its ask from the
    turn's option candidates (the card says the premium and the chain's read
    time): **max loss** contracts = risk ÷ the ask per contract (the premium
    is all at risk), and **at invalidation**, only when the chain gives a
    delta, about delta × the distance × the multiplier per contract, capped at
    its premium. Delta is `unavailable` today, so that line says so rather
    than estimate one. A contract with no premium on the card (the copilot's
    own wording, or no candidates in the conversation) gets a line saying how
    to pick one, never a guess; a risk too small for one share or contract
    says that. On Confirm the size ("2 contracts of Nov 13 '26 95C at 6.92,
    $1,384 max loss, risk $1,400"; the max-loss count for options) goes in
    front of the size note, the owner's words cut to keep its 120 characters,
    unless the owner edited the note after the size appeared. Spreads,
    account balances and orders are out of scope.
  - Confirm runs three parts
    (four with a time stop it can read), each with its own result; a failed
    part says why and offers a retry of that part only:
    - **Pre-trade plan:** the existing `POST /charts/captures`, mode
      `discretionary`, side from direction and instrument (`buy_stock`,
      `short_stock`, `buy_calls`, `buy_puts`), `setup_label` "Copilot plan",
      `wording` built from the levels, time stop and size, and `note` holding
      the thesis and contract hint, on the card's journal account: the
      account of the last plan confirmed in this browser (`localStorage` key
      `copilot.plan-account`), else the capture default account, else the
      only one, so Confirm needs no pick; with more than one account the
      picker stays visible to change it, and the card asks only when none of
      those applies. A discretionary capture may
      carry its own setup name and wording for this (`captures.build`). One
      client id per card, so a retried save never makes a second plan. Capture
      linking then suggests it for the trade when the fill arrives, and the
      owner context pack and `get_trade_review` show it.
    - **Entry alert** and **Invalidation alert:** exactly as a watch confirms:
      a fresh `GET /copilot/quote`, then `POST /charts/alerts` with
      `source_kind="copilot"`, the investigation id and the labels
      "NBIS entry: …" and "NBIS invalidation: …", plus `plan_role` (`entry` or
      `invalidation`, a nullable `level_alert` column only a `copilot` alert
      may carry). They run only once the plan is saved, and an invalidation
      the fresh price has already crossed is refused rather than armed on the
      wrong side. Without alert support the card says so and Confirm saves
      only the plan.
    - **Time stop:** `POST /copilot/time-stops` with the card's client id (a
      retry returns the first row), the investigation id, the symbol and the
      words, re-read on the server and saved in `plan_time_stop`
      (`backend/app/engine/plan_time_stops.py`).
  - A plan proposed in a Telegram turn is confirmed the same way from its card
    message: Confirm there runs the same parts in the same order through the
    engine functions these routes call (`confirm_plan` in
    `engine/telegram_replies.py`): the pre-trade plan with the card's client
    id on the capture default account (or the only one; with neither it says
    "Set a default account for plans on the desk first" and saves nothing),
    then the entry and invalidation alerts and a time stop it can read. The
    reply lists each part on its own line ("Plan saved", "Entry alert armed
    at 100.00", "Invalidation failed: …"); the card's outcome records each
    part's result with a note starting "Confirmed from Telegram", so the desk
    card shows the same state as a desk-confirmed one. A second tap retries
    only the failed parts, and once every part is done says it is already
    confirmed; a card confirmed on the desk or dismissed saves nothing.
  - **Follow-through.** A plan's pings name the plan:
    - When its entry or invalidation alert fires, the phone says
      "NBIS hit your 95.90 entry trigger. Still valid? Tap to check." or
      "NBIS broke your 92.30 invalidation. Your plan says out." The tap opens
      `/copilot-lab?investigation=<id>&context=…`: the investigation, with
      the owner's question ("My entry trigger hit at 95.90 (10:41). Is the
      plan still valid? Check the chart and group now.") in the message box,
      unsent. Delivery is the level alerts' own outbox. A copilot watch with
      no role keeps the plain level message. While the practice goal is
      `exit_at_invalidation`, the invalidation ping ends with [its
      line](#the-practice-goal). The open P&L is not added: no
      mark is stored for it, and reading one at send time would add a quote
      call to the alert path.
    - The **time stop** is read as a clock time (`out by 15:30`, `15:30`,
      `3:30pm`; a bare 1-8 o'clock is the afternoon) at the next regular
      session that still has it ahead, today when it can be; a length in
      minutes or hours (`45m`, `2h`, up to 6½ hours) from the Confirm, no
      later than today's close and only while today's session is open; or a
      number of days (`2 days`, up to 30) as that many trading days ahead at
      15:30 ET (half an hour before an early close). The market calendar is
      published only through the current month, so a day count landing in a
      later month skips weekends but not that month's holidays or early
      closes; the preview shows the date. A time outside regular hours, a
      length that reads as a candle or an offset ("5m closes under 92", "10
      minutes before the close"), or words with neither stay a note in the
      plan's wording.
    - At its time, if a position in the symbol whose first entry came after
      the plan is still open (Webull left out), one ntfy ping says
      "NBIS time stop: you planned to be out by 15:30." and opens the trade.
      Otherwise it is recorded `skipped` and nothing is sent. Delivery is at
      most once, as plan nudges': a send that may have reached ntfy is
      `unknown` and never resent, and one not judged or sent within 15
      minutes of its time `expired`. It runs on the level alert monitor's
      loop only while `PLAN_TIME_STOPS_ENABLED=true` (default off); the card
      and the routes work either way and say when pings are off.
    - Tests: `backend/tests/test_plan_follow_through.py`.
  - Fixture demo: "plan a trade" in the owner's words makes the fake model
    read the quote and the 5m chart and propose a long-calls plan (entry on a
    5m close above the nearest level overhead, invalidation through the
    nearest one below).
  - Browser proof: `frontend/e2e/copilot-trade-plan.spec.ts`.
- **Practice:** after a week review, the one thing to practice next week (see
  [Review my week](#review-my-week)): `text` (plain words, at most 200),
  `measure` (one the app can score: `plan_before_entry`,
  `exit_at_invalidation`, `respond_to_giveback_15m`,
  `no_trade_after_hour_red`, `no_opening_while_green`,
  `max_trades_per_day`), an optional `target` (a share above 0 and at most 1;
  for `max_trades_per_day` the daily cap, a whole number from 1 to 20,
  required) and `why` (at most 300, the week's count it rests on). At most
  one per answer: a second is refused to the model in code
  (`copilot._run_tool`'s per-turn state), not only by the prompt. The card
  shows the text in an editable box, the measure ("Scored as: …") and why.
  Confirm saves it through the owner-only `POST /copilot/practice`
  (`backend/app/routers/copilot_practice.py`) as the one active goal; a goal
  already active ends (`scored` once its first week is over, `dropped`
  before). Only when the owner ticks "Remember this too" does Confirm also
  save it through `POST /jo/memories` as a `lesson`, the way a memory card
  does. It needs no investigation and no alert support.
- **Linked activity:** under an open investigation, the lab lists its level
  alerts (`source_kind == "copilot"`, `source_id ==` its id) with their state
  (armed, or fired with a time and price; a plan's as "Entry · armed/hit" and
  "Invalidation · armed/hit"), its plan time stops (pending, sent, skipped
  with why, not sent, or may have sent) and its revisit jobs, each from its
  own route (`GET /copilot/time-stops?investigation=<id>` for time stops).
- **Kept cards.** Each card is saved with its answer in the investigation's
  transcript, so switching threads or reloading brings it back as it was
  left: pending with Confirm, confirmed with what Confirm said (a plan card
  with its fields and each part's result, locked; a failed part can still be
  retried), or dismissed and hidden. Bringing a card back creates nothing;
  Confirm stays the only way anything is made.
  - A card gets one `client_id` when it arrives, saved with it, used for its
    plan capture, time stop and memory saves, so a Confirm retried after a
    reload or from a second window returns the first record.
  - Confirm or Dismiss records the card's `outcome` at once through
    `PUT /copilot/investigations/{id}/proposals/{proposal_id}/outcome`
    (`state` `confirmed` or `dismissed`, Confirm's note, a memory's or
    practice's saved words, a plan's part results and fields). It needs no
    revision and does not bump it. A card that may not be saved yet (its turn
    still running, or that turn's save in flight) is recorded once that save
    lands.
  - A saved outcome is never lost to a save from a window that had not seen
    it, and a confirmed card stays confirmed. Before Confirm runs, the card
    re-reads the investigation; if another window already confirmed it, it
    shows that result instead of making anything. Watches and plan alerts
    have no client id; if two windows press Confirm in the same moment, the
    alerts route refuses the same alert twice in a day, so the second says
    "This alert is already set."
  - A confirmed step also remains as linked activity.
  - Browser proof: `frontend/e2e/copilot-keep-drafts.spec.ts`.
- `/copilot-lab?investigation=<id>` opens that saved investigation with
  "What changed?" ready; with `&context=…` (a plan alert's link) that text is
  ready instead.
- Conditional plans and follow-ups (Jo) are not touched.
- Browser proof: `frontend/e2e/copilot-plan.spec.ts`.

## Origin

Every pre-trade plan records what prompted it, so a trade can be traced back to
the observation behind it (the end goal's step 5).

- **On the plan.** `TradeCapture` has `origin_kind` (`radar_event`,
  `thesis_watch`, `premarket_prep`, `chart`, `dashboard`, `copilot`, `manual`,
  `checked_call`: a Discord call checked first, its ref the check's id),
  `origin_ref` (the Radar event id, the thesis-watch trigger id or the
  investigation id) and `origin_text` (the context line, at most 300
  characters). `captures.build` refuses an unknown kind; a plan saved with no
  origin is `manual`. Migration `c4e8a2f6d1b9` adds the columns (nullable:
  older plans have none).
- **Through the front door.** Deep links carry `origin=<kind>[:<ref>]`
  (`copilotLabHref`, read by `readDeepLink` in `frontend/lib/copilot.ts`).
  Radar's Plan a trade and Ask copilot pass the event id; a thesis-watch ping
  passes its trigger id; the pre-market prep passes its investigation id;
  Charts and the plan sheet pass `chart`, the Dashboard `dashboard`, the phone
  tab bar `manual`. The lab keeps it with the conversation (a new or another
  investigation is `copilot`, with the investigation id), and the plan card
  sends it with the capture. A plan typed on the Charts plan sheet is `chart`;
  a voice plan is `manual`.
- **Shown.** The trade page's Pre-trade plan reads "From: Radar event, MU
  +4.1% vs SMH, 10:41" and links to `/radar?event=<id>` or the investigation.
  `get_trade_review` has an `origin` section: the kind, the context line in
  words and, for a Radar event, its summary and rating from the Radar file;
  never an id (`app/ai/copilot_origins.py`). `get_week_review` has `origins`:
  one line of trades and P&L by origin kind (`no_plan`, and `unrecorded` for
  plans saved before origins). Radar's event detail shows **Planned** and
  **Traded**, and `/proof` counts events that led to a plan and to a trade
  ([Radar](radar.md#proof-read-out)).
- Tests: `backend/tests/test_trade_origin.py`, `frontend/e2e/trade-origin.spec.ts`.

## Phone ping policy

One policy for the app's own phone pings (`backend/app/engine/notification_policy.py`),
so an invalidation ping, a give-back alert, a time stop and the one-hour alert cannot
all hit one position within minutes. Jo's senders (Codex) are not gated.

- **Where:** each copilot-side sender (open-trade alerts, plan nudges and link pings,
  plan time stops, a confirmed plan's entry and invalidation alerts, pre-market prep,
  the automatic week review, Watch your day, the evening review, fill-time
  pattern interrupts, Radar alerts, thesis watch, research results, the position companion) calls
  `notification_policy.decide` right before it hands a message to ntfy, and keeps
  its own at-most-once delivery, caps and expiry. `ntfy.py` stays a transport.
  The SPY/QQQ first-pullback alert (`first_pullback.py`) calls it too, with
  `new_only`: one claim per ETF a day, held rather than sent when the policy
  cannot be read, so a ping can be lost but never repeated.
  Radar alerts and thesis watch are anchored per symbol (the symbol's open
  position when there is one; a Radar group event to its group); a ping they
  hold is recorded `held` and counts toward neither sender's own caps.
- **What no longer reaches the phone (the November 25, 2026 ping review).** Each ping was held against
  the edge audit's replay of its rule and the Radar audit, and these are recorded but never sent, at their
  senders, before the policy (so they start no quiet window and spend no budget):
  the **one-hour alert** unless the option is short-dated and down 30% or more (small red
  at the hour recovered, and it fired the same on both; `position_alerts.not_sent`); the **90-minute
  last-day alert** (positions carried into expiry day had lost nearly all they would by 11:00; the 1 PM
  and 30-minute alerts remain); the **wrong-way alert** (selling at it would have cost more than holding);
  the **daily loss lock** (trades opened after the lock point made money; `day_lock.LOSS_PING`); the
  pattern lines for a put entry, a green day and a ticker record (§ Pattern interrupts); and **every Radar
  ping** until Radar setups graduate on the paper proving ground (`radar_alerts.proven`; § Paper proving
  ground). A held position alert shows on its trade page as `held` with the reason. Their switches still
  decide whether the rule is judged and recorded. A day-before-expiry alert on a green position is sent
  silent.
- **Two tiers: only position risk makes a sound.** `phone.loud(kind, …)` (`phone.LOUD`) keeps the
  sound for the pings about money at risk in a position he holds: give-back, a short-dated option deep red an hour in, the expiry
  countdown (the day before when red, the last 30 minutes, a morning same-day option at 1 PM), no exit order, the
  green-day walk-away, a Keep holding check-in, the day plan's max size, exit time and late pings, a plan's invalidation,
  target, time stop and level alerts, and the fill-time interrupts for size built by adding below cost and the cut line
  (`fill_interrupts.LOUD_KINDS`). Every other ping
  (Radar, briefs and prep, plan nudges and entry levels, paper, reviews, digests, the companion, research
  results, other interrupts) is sent silent: ntfy priority 2 (no sound) and Telegram
  `disable_notification`. The message, its budget and its links are unchanged.
- **Written for the lock screen.** Telegram's notification shows the bot's name as its title and then
  roughly the first 80–160 characters of the text, so an open-trade alert's first line
  (`position_alerts._base_message`, Nov 26, 2026) is the short contract (`SPY 590C`, no date), the money
  (`-$335 (-35%)`, a 🔴/🟢 lead when there is a mark) and the decision (`Cut?`, `Sell?`, `Take it?`);
  the body's first line is the one fact that makes the case (worth at expiry, or contracts and bid
  against cost), then his record. The I cut it / Still holding buttons are the call to action, so no line says
  "Re-decide". A "Since you entered" line goes only when it carries a saved plan, and the since-entry peer
  context goes last, below a blank line.
- **Not followed:** a ping whose ticker the owner set to not followed on the desk
  (§ The desk, **Not following**) is held, decision `not_followed`, reason "Not sent:
  you don't follow SLS on the desk (Show again there to hear about it).", before the
  quiet window and the budgets, whatever its rank, and even with
  `ALERT_POLICY_ENABLED=false` (it is the owner's choice, not a throttle). That is every
  kind with a ticker: the open-trade alerts (give-back, held an hour, wrong way at
  30 minutes, expires today, the 90-minute last-day alert, the 30-minute last-day
  final, the day-before-expiry alert), a confirmed plan's entry and invalidation,
  plan nudges and link pings, time stops, pattern interrupts, thesis watch, the
  companion's adopt, updates and exit notes, a Radar single or setup card on the
  stock, and the first-pullback ping. The last-day and invalidation alerts, which no
  budget or quiet window ever holds, are held here too, by the owner's decision of
  2026-11-11 ("Yes, silence them"). The ticker is the ping's symbol, else its trade's.
  A research result names its first symbol and is held the same way. Pings with no
  ticker are never held for it (the brief, the week and evening reviews, Watch your
  day, a Radar group move or digest); the brief, the
  week review and the Radar digest leave the ticker out of their own text and
  counts instead (§ Pre-market prep, [Radar](radar.md)), and the evening review's
  "pings held today" leaves these holds out. The sender's own row is still
  written (an open-trade alert keeps its detection; its delivery reads `held` with
  the reason), so the day report, Proof and the alert scorecard read the same rows
  as before: the scorecard scores alerts that reached the phone, so a held one is
  not scored, as with any other hold. A held ping spends no budget and opens no
  quiet window. Show again ends it from the next ping on; a ping already held stays
  held on its retry, and a ping already judged `sent` whose send is being retried
  still goes out (a retry keeps its first answer). Senders that do not ask the
  policy are not covered: a level alert that is not a confirmed copilot plan's
  entry or invalidation (one the owner set by hand on Charts, or confirmed in the
  lab without a plan role), the S1 setup scanner's push (`setup_scanner.py`), the
  Practice paper-trade pings (`paper.py`), and Jo's senders (Codex: stock watch,
  conditional plans, market-watch wakes).
- **Budgets:** each kind from interrupt down has its own budget a New York day, so
  one kind spending its pings never takes another's (on October 29, 2026 the old
  shared pool was spent by 09:50 on prep, thesis watch, research and nudges, and
  every Radar ping and the evening review were held). Defaults, each overridden
  by `PING_BUDGET_<KIND>`: `interrupt` 4 ([pattern interrupts](#pattern-interrupts)),
  `companion_update` 12 (the [position companion](#position-companion)'s updates and close notes),
  `nudge` 2 (link pings and the companion's adopt pings share it), `prep` 1 (shared
  with Watch your day), `week_review` 1 (the automatic week review), `radar_setup` 4 (Radar
  single pings that carry a [setup card](radar.md#setup-cards-off-by-default),
  ranked just above `radar_event`), `radar_event` 4 (Radar's other single
  pings), `radar_digest` 2, `thesis_watch` 2, `research` 1, `paper` 6 (his
  [paper book](#paper)'s PAPER pings), `paper_review` 1 (the Friday [paper review](#paper)), `self_check` 1 (the
  [open self-check](#open-self-check)'s line) `note_digest` 1 (the [Sunday digest](#notes-on-telegram)) `leak_bill` 1 (the Sunday leak bill, same section), `copilot_self_test` 1 (the [self-test](#the-daily-self-test)'s grade for the week) and `close_note` 12 (the [voice journal](#notes-on-a-trade)'s ask for a note on each closed trade), ranked last. Before 09:30
  New York these kinds together also have `PING_PREOPEN_ALLOWANCE` (default 2)
  pings, so pre-open headlines cannot spend the day. While the
  [morning brief](#pre-market-prep) is on and not yet decided today, one of them
  is kept for it (on a weekday, until its ping could no longer go out): at 09:00
  it comes after early thesis-watch pings, which would otherwise spend both.
  A held ping's reason names
  the budget: "Not sent: Radar's 4 single pings for today are spent."
- **No shared daily ceiling:** categories spend only their own budgets. Position
  alerts without a category budget remain subject to their sender's own firing,
  delivery and expiry rules and the per-position quiet window. Early prep,
  research and thesis traffic cannot spend Radar or position-alert capacity.
  `PING_DAILY_CAP` is obsolete and ignored. The evening review is never held.
- **Quiet window:** a second ping anchored to the same position within
  `PING_QUIET_MINUTES` (default 10) of one that was sent is not sent on its own:
  a different kind whose predecessor is still being resent (its send failed) is
  `merged`, its text appended to that resend; otherwise it is `suppressed`. A
  more important kind is never held by the window, and a last-day final or an
  invalidation is never held by it at all (a second plan's invalidation in the
  same symbol is its own message).
- **Evening review:** once a trading day (the market calendar: no weekend or
  holiday) at `EVENING_REVIEW_PING_AT` (default `16:30` New York; a time before
  16:00 keeps the default), `app/engine/evening_review.py` sends the **day card**
  itself (since 2026-11-26, `app/engine/day_card.py`): "Today −$412 / 2 trades
  closed, −$412 realized. / Cut pings: acted on 1 of 2. / · 10:10 APLD 10/24/26 30C,
  cut line: ignored, cost $100. / · 13:00 MU 10/24/26 90P, same-day option at 1 PM:
  acted. / Ignoring them cost $100 today. / Leak rules: 1 of 2 option trades broke one,
  cost $80 (in Sunday's bill). / Expires tomorrow: NBIS 10/23/26 100C ×2, cut line
  $2.17." (realized P&L over today's closed trades; since 2026-11-29 the **daily
  review** of the cut pings, `day_card.review`: the Sunday leak bill's own
  `week_bill` over one day, so each number is the bill's. Each cut-line ping traded
  through on a trade closed today, sold within 15 minutes, ignored or a sale of unknown order in the same minute, and what holding
  past the line did (the trade's minute bars, `leak_bill.follow`), and each held-an-hour
  or 1 PM ping sent today, acted or ignored as the alert scorecard counts it and, once
  closed, what ignoring it did against selling at the ping; the "Ignoring them cost"
  total counts each position once, from its earliest priced ignored ping; at most five rows, then
  "and N more"; and the day's leak-rule dollars when a rule was broken, naming any
  short-dated trade held past the hour that had no minute prices; the long
  options expiring the next trading day with their cut line). No to-do list and no
  held-ping tally. It opens `/copilot-lab`, whose after-close day report leads with
  the same card (kind `evening_review`, never held by the policy). The desk's
  to-review counts (`copilot_desk.waiting`) are still stored on the row. A day with
  nothing closed, no cut ping and nothing expiring tomorrow, the lab off, or a
  source that cannot be read is recorded `skipped` with why and sends nothing. One `evening_review` row a day (unique day, additive
  migration `d2e7a4c9b1f6`): `skipped`, `held`, `sent`, `unknown` (may have
  reached the phone, never resent) or `expired`. A day not counted by two hours
  after its time waits for the next. A Skip or "No plan" kept only in a browser
  is not seen by the count. **Morning glance** (`day_card.MorningGlance`, off
  unless `MORNING_GLANCE_PINGS=true`): at 09:25 New York on a trading day with a
  long option open, one silent ping, "You hold 2" with each contract, its expiry
  and its cut line where the rule applies (kind `morning_glance`, once a day by
  `new_only`, never held). **Switch on:** `EVENING_REVIEW_PING_ENABLED=true`
  in the API's environment (needs `COPILOT_ENABLED=true` and `NTFY_URL`),
  restart the API; it runs on the level alert monitor's loop. Off by default.
  Tests: `backend/tests/test_evening_review.py`,
  `frontend/e2e/copilot-desk-keys.spec.ts`.
- **Record:** every decision is one `phone_ping` row (`sent`, `merged`,
  `suppressed`, `over_cap`, with the reason). A held sender row reads `held`
  with the same reason on the trade page's phone-alert list; the Dashboard Plans
  card shows `Held back today: 3 pings (2 plan nudge, 1 one-hour)`. A gate that
  cannot read or write its table tells the sender to send.
- **Acted on:** a pass on the level alert monitor's loop writes, from the fills
  and the plan links as they arrive and never by guessing, what followed each
  delivered ping: an entry trigger or a Radar single or setup ping naming a stock
  (since November 10, 2026), an entry fill in the symbol within 30 minutes; an invalidation, time stop or open-trade alert, the position closed
  or trimmed within 15 minutes; a nudge or link ping, a plan linked within 30
  minutes. The trade page shows it per ping (`then: closed in 6 min`) and
  [Review my week](#review-my-week) counts it by kind.
- **Pictures:** after the policy says send, each sender attaches a small chart
  (`backend/app/engine/ping_images.py`, drawn by `chart_render.py`): a plan's
  trigger or invalidation shows the last 90 minutes with the plan's levels and
  the fill, an open-trade alert the entry, peak and now, a time stop the day with
  the stop time, a nudge or link ping the fill, Radar the stock against its
  benchmark, thesis watch the move from its reference, pre-market prep the open
  options by days to expiry. The PNG goes to ntfy as the attachment; a picture
  that fails, finds no bars or takes over 2 seconds, or that ntfy refuses, leaves
  the ping as text, never later or dropped; a retry after a failed send goes as
  text. The picture never changes a decision;
  `phone_ping.image` records `attached`, `none` or `off`. `PING_IMAGES_ENABLED`
  (default true) turns pictures off without touching the pings.
- **Activation:** `ALERT_POLICY_ENABLED` defaults to **true**. It only ever reduces
  pings, every sender keeps its own switch, and a held ping is recorded rather
  than lost, so there is nothing to prove before switching it on; `false` passes
  everything through (still recorded). Settings in the table below.
- Tests: `backend/tests/test_notification_policy.py`.

### Where a ping opens

On the Chart seat a position ping opens beneath the position strip, filling the centre until Ask or Feed opens.
When the centre is at least 900 px wide, the actions sit beside the explanation and figures so the chart stays visible below.

While the copilot is on (the desk is the owner's home), every ping's tap opens the desk on what it is about;
with the copilot off, `phone.desk_link` falls back to the page the ping opened before, so a tap always lands.

| Ping | Desk link | Copilot off |
| --- | --- | --- |
| Price alert you set (not a plan's level) | `?symbol=X`: its chart, with its alert line | `/charts` |
| Give-back and other open-trade alerts | the ping card (`&card=alert:<id>`) over the plan's thread (`?investigation=`) or `?symbol=` | `/trades/<id>?alert=` |
| A plan's entry / invalidation level, plan nudge, thesis watch, companion | the plan's thread (`?investigation=`) or `?symbol=` (unchanged) | — |
| Plan time stop | `?investigation=<the plan's thread>` | `/trades/<id>` |
| Plan link ping ("link it to your plan?") | `?symbol=X`: its thread carries the same Link to plan bar | `/plans/link?trade=` |
| Fill-time pattern interrupt | `?symbol=X&card=interrupt:<id>`: the ping card (Noted still opens the trade page) | `/trades/<id>?interrupt=` |
| First pullback (SPY/QQQ) | `?symbol=X` | `/charts?symbol=X` |
| Radar single | `?symbol=X&radar=<event>&feed=radar:<event>`: the chart and the Feed on Ideas › Radar with the card marked; the hit's decision waits in the copilot (its tab or sheet, one tap away) | `/radar?event=` |
| Radar group move | `?feed=radar:<event>` | `/radar?event=` |
| Radar digest | `?feed=radar` | `/radar` |
| Setup scanner push | `?symbol=X&feed=scanner:<candidate>`: the chart with the scanner's levels, the Feed on Ideas › Scanner with the row marked | `/scanner` |
| Macro digest | `?feed=macro`: the Feed on Market › Macro | `/copilot-lab` |
| Pre-market prep, week review, evening review (`?close=1`), research results | unchanged desk links | — |

`feed=<radar|scanner>[:<id>]` is the one desk parameter added for pings: the Feed comes forward (the side's Feed tab
from 1180 px, its drawer from 768 px, the Feed view on a phone), on Ideas › that kind, the named card marked with an
amber edge and scrolled into view. `feed=macro` brings it forward on Market › Macro. A link with `symbol` opens a phone on the ticker's view and without one on the Book
(the morning brief); `feed` wins on a phone. Watch your day (`/replay/<day>`, a video) and the Daily Practice decision
ping (`/?decision=`, not a desk item) keep their own pages. Ratings (ntfy's Useful / Not useful) open `/radar?event=…&rate=…` and land in the desk's Radar log drawer while the lab is on.

**The ping card** (`components/copilot/PingCard.tsx`, read from `GET /copilot/desk/ping-card`). The card acts only on the pinged position: the body names its trade (`position.trade_id`, `open`) and the card matches that desk row, never just the first row in the ticker; a closed or missing position shows no copy buttons, and a mixed structure keeps the desk's no-copy guard. `card=alert:<id>` or
`card=interrupt:<id>` opens the desk on that ticker with the card above its chart and the copilot's sheet closed (a
phone lands on the card without the ordinary desk toolbar or selected row above it; the matching cut comparison
waits behind dismissal). Action first: what fired and, for an open-trade alert, what
holding past that kind of alert did over the scorecard's 30 days (`alert_scorecard.habit`: alerts with no Exiting
logged after them, closed ones measured against selling at the alert's bid); then P&L now, bid (the alert's, while it is
under 10 minutes old) and mid, the matched position's cut line when known, contracts and whether an exit order is
working (omitted unless the Robinhood feed is live and its order read is whole and current). The value at expiry if the
stock stays where it is follows the actions (left out when that is $0). With a Robinhood link (`broker`, since 2026-11-26) **Open <ticker>
in Robinhood** is the primary button, then **I cut it** (logs `Exiting. …; said Cut it on the card`) and **Still holding +15m**, which saves the timed hold in one tap. Without one, **Copy Close all @ bid** is the
primary button (the mid when the bid
is stale, and it says so), then **Copy Trim half** when eligible. **Other hold choices** contains +30m, Price stop
and standalone Set stop (the plan's stop editor, or Plan it with no plan; standalone Set stop does not record a hold). Each copy puts Robinhood's order lines on
the clipboard and logs an `Exiting. …` decision; a hold logs `Holding. …` with the check-in time, and +15m / +30m save
that check-in on the entry (`check_in` on `POST /day-journal/{day}/entries`, kept in its `context_json`). With
`HOLD_CHECK_IN_PINGS=true` (off by default; the card's body says which, `check_in_pings`) the card says "I'll ping you at
…" and `engine/hold_check_ins.py` sends one loud ping at that time, in the regular session, if the pinged position is
still open: "Check-in: <contract> still open", opening this same card (no answer links while the desk is on: the card's I cut it and Still holding answer it). A newer
hold on the same ping replaces it, an `Exiting` decision on the symbol after it cancels it, a check-in more than 10
minutes late is dropped, and it is claimed once through the notification policy (sender `hold_check_in`, ranked with
the one-hour alert, anchored to the position). Off, the hold is logged as before and nothing pings. On an interrupt's card any choice also records its Noted. Nothing is sent to Robinhood. The decision bar's
primary button is **Close it** (saved as Exiting), with Holding beside it.

### App notifications (Web Push)

The same pings can arrive as TradeJournal's own notifications from the app installed on the phone's home screen
(iPhone iOS 16.4+, Android, a desktop browser) instead of the Telegram bot (`app/engine/web_push.py`,
`frontend/public/sw.js`). A notification shows the ping's title and text; a tap opens its desk link above. iPhone web
notifications carry no reply buttons, so Cut it / Holding / Robinhood are on the card it opens. `phone.LOUD` kinds go
at high urgency with a sound and stay on screen; the rest arrive silently. Each device picks which groups it gets
(menu chips, `web_push.category`): Guards (the loud position-risk pings: cut, deep red, size, expiry, no exit order),
Reviews (morning glance, evening and week review, day replay, leak bill, digests) and Other (Radar, plans, thesis
watch, the companion, research); all three to start. The test ping ignores the choice. The API only calls out to the browser's
push service (Apple's or Google's): no inbound port, and the app still opens only on the tailnet.

Owner steps:

1. Make the key once (`cd /opt/tradejournal/current/backend && .venv/bin/python -m app.engine.web_push key`), add the
   printed `WEB_PUSH_VAPID_KEY=...` to `/etc/tradejournal/alerts.env` and restart the API. The key alone lets a phone
   sign up and send itself a test; `WEB_PUSH_ENABLED=true` sends the real pings. Optional `WEB_PUSH_SUBJECT` (a
   `mailto:` or `https:` contact for the push services). A new key signs every phone out.
2. On the iPhone, open the app in Safari over Tailscale, Share › Add to Home Screen, open it from the home screen, then
   Menu › Get pings on this device and allow. A test ping follows.
3. While Telegram is set up each ping goes to both. Unset `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID` and restart to keep
   only the app's notifications; ntfy then carries only the server health alerts.

## Position companion

Every unplanned long option is adopted by the copilot, watched, and kept in one Telegram conversation until it
closes (`backend/app/engine/position_companion.py`; the owner's decision of October 30, 2026: he mostly enters
options without a plan, and his losses come from managing them after the entry). Stocks are left out: they are
long theses, reviewed weekly. Nothing here places, changes or suggests an order, and every prompt says so.

- **Adopt.** Plan nudges' grace (`PLAN_NUDGE_GRACE_MINUTES`, default 3) after the first entry fill of a new long
  option, in the regular session, entered since the API started, Webull left out, with no plan linked by then: one
  copilot turn with the position copilot's context ("Review this position:", so it reads the trade review, the 5m
  chart's levels and VWAP, the group against SPY, the last hour's headlines and the owner's record at the level and
  on the contract shape with the existing tools). Its invalidation is drafted in code from the 5m chart: the nearest
  level below a call (its low) or above a put (its high), else VWAP on that side; the horizon is a day trade for a
  contract expiring within 7 days (time stop 60 minutes after the entry, from the audit's 15-60 minute best holds)
  and a swing otherwise (the close before expiry). The turn keeps or moves them and adds a thesis guess and a
  three-line read. Saved as the investigation "Adopted: NBIS 160C" and a `position_companion` row in `draft`
  anchored to the position (a rebuild never re-adopts it). Telegram: the headline, the read, the draft plan, and
  **Confirm**, **Ignore** and **Edit** (the desk thread). Kind `companion_adopt`, ranked and budgeted with `nudge`.
  A ping already sent for the position (a [pattern interrupt](#pattern-interrupts) at the fill) delays the adopt until
  its quiet window has passed, so the adopt ping is not held.
  An adopt ping the policy holds (the nudge budget) leaves the position adopt-only: saved on the desk, no updates.
  With the companion running (the flag and the lab both on), plan nudges leave long options to it; stocks and
  sold-to-open options are nudged as before, and with the lab off long options are nudged too.
- **Confirm** arms the draft's invalidation as a confirmed plan card's invalidation alert (a `copilot` level alert
  with `plan_role: invalidation` on the investigation), state `armed`: the desk's plan ladder and the Plans board
  read it, with the entry at the underlying's price when it was adopted. An invalidation already crossed, or a stale
  quote, arms nothing and says so; so does a Confirm that lands after the position closed or was ignored. Once armed,
  the draft is also saved as the position's pre-trade plan, the parts the plan card's Confirm saves
  (`position_companion._save_plan`, since 2026-11-08): a `Copilot plan` capture (thesis in its note; invalidation,
  time stop and horizon in its wording; the contract's strike and expiry) linked to the trade, so the trade page, the
  trader context and plan-proof read it (timing retrospective: it came after the fill, so plan-proof shows it as
  late, not counted), and the time stop as a `plan_time_stops` row: a day trade's clock time as drafted, a swing's
  "close before expiry" as the trading days until that session. The time-stop sender pings about the position the
  capture is linked to, although it opened before the plan. A stop whose time has passed, or text that reads as no
  time, is said in the reply and stays a note; the ping itself needs `PLAN_TIME_STOPS_ENABLED`. The companion row's
  id is the plan's client id, so a second tap saves again only what a first could not and never arms twice. The
  reply names each part: "Confirmed: invalidation 158.20 on NBIS is armed; plan saved; time stop today 11:00 ET.".
  The trader context keeps the companion's record for this plan (the entry, the horizon, its updates, that the thesis
  was a guess) and reads the time stop from the saved row; a plan the owner saved themselves wins over it. **Ignore**
  stops every later message for the position (state `ignored`), removes an invalidation it had armed, skips the time
  stop Confirm saved while it is still scheduled, and closes the thread; the saved plan stays on the trade as a record
  and the position leaves the Plans board.
- **Watch.** Every minute in the regular session, each adopted position still open, not ignored, and among the
  newest `COMPANION_MAX_POSITIONS` (default 6; older ones are adopt-only, closed quietly) gets an update when, since
  its last one: a phone ping went out for it (give-back, one-hour, wrong way, expiry, time stop, invalidation), thesis
  watch fired on its symbol, Radar recorded an event on the symbol or its group (store read-only), the underlying
  moved `COMPANION_MOVE_PCT` (default 3) percent, or a cadence floor passed: 60 minutes after the entry, and 15:30
  New York while it is open. At most `COMPANION_MAX_UPDATES` (default 4) a position a day besides the adopt and
  close turns, and at most one per [quiet window](#phone-ping-policy) (10 minutes) whatever keeps triggering. An
  update waits while a ping for the position is inside that window, so no turn is spent on a message the window would
  hold. Each update is recorded before its turn runs, so a failure after the turn never repeats it. No overnight
  updates: a multi-day hold resumes in the next regular session (the 09:00 brief already lists expiries).
- **Update.** One turn: what changed since the last update and whether it changes the plan, Verdict line first, at
  most 80 words, with the plan's invalidation and the live option mark in the question. Saved as messages on the
  adopted investigation, so the desk shows them in the thread (and its Timeline lists each ping), and sent as a
  Telegram reply to the adopt message, so one thread holds the position, with **Closed it** / **Holding** (recorded
  on the row, nothing else). Kind `companion_update`, ranked just below the one-hour alert, budget 12; its updates never consume another category's budget.
- **Close.** When the exits bring the position to zero: one last turn writes the exit note (what the plan said,
  what he did, where the underlying and the option mark went), saved as the investigation's conclusion with status
  `closed`, and sent as the thread's last reply. It waits out the quiet window (so a give-back just before the sale
  does not hold it) and runs only from the open to 30 minutes after the close; a position closed later (or expired
  overnight) gets its note in the next session. The row is marked closed before the turn, so it never runs twice. A
  confirmed invalidation that never fired is removed as soon as the close is seen (within a minute), before the note
  waits, and Confirm refuses a closed position, so it never pings "your plan says out" after that.
  An adopt-only position closes quietly: its thread is closed with no note.
- **Desk.** An adopted position's row opens its adopted thread and reads "Adopted · draft plan to confirm" (or its
  armed invalidation); the thread header's chip says Adopted (Adopted · armed once confirmed).
- **Cost.** Turns use the copilot's configured backend, its per-turn budget and, on the API backend, its daily
  budget; `COMPANION_MODEL` overrides the model. Per position a day: one adopt, at most four updates, one close: six
  turns at most, typically three to four (the hour floor, 15:30 and an alert or two).
- **Not followed.** A ticker the owner hid on the desk gets no model turn at all (each costs money): a new position
  in it is recorded `not_followed` with the reason instead of adopted (no turn, no ping); an adopted one gets no
  update while hidden (each pass moves its `last_update_at` and `last_underlying` on and its `last_error` says why),
  and a close while hidden is quiet, like an adopt-only one (thread closed, no exit note). Show again picks it up
  from then on: a `not_followed` row is claimed as a new adopt while its entry is still today's (one opened on an
  earlier day is never adopted, and plan nudges leave long options to the companion, so it gets neither; its
  open-trade alerts resume), and an adopted one's updates resume, counting only what happens after; nothing from
  the hidden stretch is back-filled. A hidden adopted position takes none of the `COMPANION_MAX_POSITIONS` slots.
- **Delivery** is at-most-once: a failed send is recorded on the row, never retried. A Confirm needs Telegram (ntfy
  has no reply buttons); without it, plan the position on the desk.
- **Switch on:** `POSITION_COMPANION_ENABLED=true` in the API's environment (needs `COPILOT_ENABLED=true` and
  Telegram), restart the API. Off by default. Tests: `backend/tests/test_position_companion.py`.

## Pattern interrupts

When an entry fill repeats one of the owner's own costly habits from the
[October 21 behavior audit](../backend/reports/behavior_audit_2026-10-21.md), the
phone gets one message carrying the owner's own record for that habit: no
advice, no model call, nothing ordered (`backend/app/engine/fill_interrupts.py`).
Eight rules judge each new entry fill; three of them send: adding to a loser,
size by adding and back in after a loss. The November 25, 2026 edge audit
replayed every rule over the closed long option trades and two flagged trades
that made money; the ping review of the same day took three more off the phone
(put entry, day already green, ticker record: `fill_interrupts.NOT_SENT`). All
eight still judge an order on the desk's play check.

- **Adding to a loser:** a second or later `buy_to_open` into a long option
  position still open, below the open lots' average cost (first in, first out).
- **Put entry (desk only, no message):** a `buy_to_open` of a put. The October
  audit's gap between calls and puts was not reliable.
- **Day already green (desk only, no message):** the account's realized P&L for the New York day is
  already above zero at the fill (the rule the exit-habit `opened_green` reads).
  The green-day walk-away ping (`day_lock`) says this record once, before the
  next entry, instead of after each one.
- **Late short-dated buy (desk only, no message):** a `buy_to_open` of an option
  with 0 to 2 trading days to expiry (weekdays) at or after 14:00 New York. The
  audit found these buys made money overall, so the phone no longer
  says it (`fill_interrupts.NOT_SENT`); the desk's play check still shows the
  record.
- **Ticker record (desk only, no message):** the owner has at least 5 closed trades in the fill's ticker
  and their realized total is below zero (the audit's SNDK, −$5,410 over 48).
  The November audit found ticker carries little: three trades were most of SNDK's loss.
- **Large size (desk only, no message):** an option bought to open whose premium paid (contracts ×
  price, option prices being stored per contract) is at least 2× the
  median of the owner's closed long option positions entered in the last 12
  months (each position's largest entry fill), needing at least 20 of them, else
  it never fires (the audit: since July "the same mistakes now cost more per
  trade because sizes are larger"). The 2×, 12 months and 20 are module
  constants. The audit found a large size taken in one clean entry was the
  owner's best money, so this too is left to the desk's
  play check.
- **Size by adding:** an add below cost (the first rule) to a short-dated
  long option (the cut line's group, below) that takes the premium paid into the
  position, every entry fill so far, to 2× that same median or more. Positions
  that became large this way lost the most in the audit. Its record is the
  past short-dated positions built the same way. The only interrupt that makes
  a sound. Its message goes to the notification policy as its own kind
  (`interrupt_size`, ranked with the one-hour alert), so a silent pattern line
  sent for the position minutes earlier does not hold it and the silent lines'
  daily budget does not apply to it. A once-per-position line the policy held,
  or that expired, was never said: it is judged again at the next fill.
- **Back in after a loss:** a position's first `buy_to_open` of an option within 5 minutes of the
  account's latest close that New York day, when that close was a loss (a
  close and an entry in the same minute count). Its record is the past entries made that way.

A stock, or a short, can fire only the green-day and ticker rules: a stock's
dollars are not an option premium, and a short receives premium rather than
paying it. The put, green-day, ticker-record, size-by-adding and
back-in rules describe the position, so each fires once per position; adding
to a loser fires on every such add. A fill that fires several sends one
message, one line per rule in that order, ending "Your record, not advice."
(when the green-day rule fired and the [practice goal](#the-practice-goal) is
`no_opening_while_green`, the goal's line goes just above it):

```
Pattern: NBIS 160P
Adding to a loser: 12 past adds, 3 ended green, −$2,140
Put entry: puts −$6,480 over 210 trades; calls +$8,710 over 1,120
Day already green (+$420 today): 85 past trades opened green, −$9,050
Your record in NBIS: 48 trades, 35% won, −$5,410
Size by adding: $4,200 in this position is 2.3× your median ($1,800) after an add below cost; your 14 past short-dated positions built this way: 29% won, −$3,900
Back in 3 min after a −$240 close: 41 past entries within 5 min of a losing close, 37% won, −$2,750
Your record, not advice.
```

Each line's record comes from closed trades in every account but Webull,
never counting the position being judged; a record under 5 trades says "too
few to read". The records are built once and kept in memory for the New York
day, rebuilt only when the closed trades' count or realized total moves (a new
close or a rebuild), so a fill never waits on a heavy query. The message opens
the trade page on the interrupt; **Noted** opens it with the acknowledgement
recorded once (`POST /trades/{trade_id}/fill-interrupts/{id}/noted`, owner only).

Pattern interrupts run every 30 seconds in the regular session on fills seen since startup and in the last 15 minutes.
The cut line also catches eligible first buys missed during a restart. Webull is left out. Each entry fill is judged once, anchored in its own
source identity (`fill_interrupt` table, additive migration `c6e2a8f4d1b7`), so a
rebuild never re-sends; a fill that fired nothing is kept as `none`. Delivery is
at most once, and a message not sent within 3 minutes or before the close is
dropped. The policy kind is `interrupt`, below hold-hour, with its own budget
(`PING_BUDGET_INTERRUPT`, default 4 a day); the quiet window is per position,
so a plan nudge right after an interrupt for the same position yields to it,
and so does a second interrupt (an add below cost) within 10 minutes. Up to 4
interrupts a day spend only their own budget, leaving Radar capacity intact. A fill whose email arrives after a later
entry's stays on the same position; known limit, as for position alerts: a
message sent before that earlier fill arrived links the trade id of that
moment, which the rebuild replaces, so that link no longer opens.

**Cut line (the owner's rule, set at the buy).** The November 25, 2026 edge
audit found the money lost holding options with 3 days or less to expiry once
they were deep red; the one-hour alert already says so at −30%, an hour in.
This says it at the entry instead. A long option position's first
`buy_to_open` with at most 3 calendar days to expiry, or expiring the next
session when a holiday weekend puts that further away (Thursday December 24 to
Monday December 28, 2026; `fill_interrupts.short_dated`), gets, once per position,
the contract price 30% under that entry and the dollars the fill loses there;
bought on its expiration day before 13:00 New York, also to be flat by 1 PM.
The line is fixed at the first entry: an add never moves it. It leads the
message and titles it, so the price shows on the lock screen, and any pattern
lines the fill fired follow it:

```
Cut line $2.17: NBIS 160P
Cut line $2.17: 30% under your $3.10 entry, −$186 on 2 contracts
Expires today: flat by 1 PM New York
```

It makes a sound and goes to the notification policy as its own kind
(`cut_line`, just below `interrupt`, no daily budget): the pattern lines' budget
never holds it, and a pattern, no-exit or one-hour ping for the position
minutes later is not held by it (a plan nudge or companion update inside the
quiet window is). It is not shown on the desk's play check. Its own switch on
top of the interrupts': `CUT_LINE_PINGS=true`, off by default.

A same-day first buy first seen more than 15 minutes later still sends the line while the position is open during
regular hours. The message includes “late: bought at HH:MM ET”. A closed position, a closed market or a buy from a
previous day leaves a fill-interrupt row with the reason. Where both the line and a cross are due, the line goes first.

With `POSITION_ALERTS_ENABLED` and `POSITION_CUT_LINE_ALERTS` on, the first usable quote midpoint or dated Tradier last
trade at or below the line fires one cross. Both must be from the first buy’s minute or later. While the position is
armed, the monitor also checks the leak bill’s Alpaca one-minute bars every three minutes. A qualifying low names the
earlier minute on the phone, even if the midpoint has recovered. Missing, zero-bid, stale and wide quotes leave dated
intervals. Coverage ends at the cross. The same evidence checks apply to an eligible provisional Robinhood buy.

**Switch on (the owner's switch):** `FILL_INTERRUPTS_ENABLED=true` in the API's
environment (needs `NTFY_URL` or Telegram), restart the API. Off by default.
Tests: `backend/tests/test_fill_interrupts.py`.

## Pre-market prep

The morning brief: one phone ping each trading morning with the market and what
the owner already holds and has planned (`backend/app/engine/premarket_prep.py`).
The heading keeps its old name so links stay put. On 2026-10-29 the owner chose
this as the one morning brief: Jo's 08:45 briefing (`/morning`) still works
unchanged, and switching Jo's morning task off is the owner's step.

- **Not followed:** a ticker the owner hid on the desk is left out of the pack's
  positions, plans, time stops, earnings, headlines and pre-market moves, the
  Radar pre-market scan's lists and the 09:00 movers, and the ping's picture; its
  positions are named once in `positions.not_followed`.
- **When:** at `PREMARKET_PREP_AT` (default `09:00` New York; `08:30` before
  2026-11-03) on a day the market calendar has a regular session, never a
  weekend or holiday. 09:00 is after the 08:30 CPI/jobs releases (at 08:30 the
  brief landed with them and could never include them), after the Radar
  pre-market pilot's 08:50 scan, and still half an hour before the open. The day
  is claimed once (`premarket_prep.day` is unique, additive migration
  `e5a9c3d7f2b4`), so a restart or a second process never sends a second one.
  A prep not started within 20 minutes of its time waits for the next trading
  day.
- **Pack:** `market`: Jo's backdrop reader (`jo_morning_market.collect_backdrop`:
  the coming week's FOMC/CPI/jobs calendar, the saved VIX, saved earnings
  dates, with its gaps) and the SPY/QQQ/SMH pre-market proxies with their
  change vs the prior close (Jo's `tradier_snapshots`; no futures feed exists);
  `headlines`: since the previous session's close (market calendar), at most 8,
  up to 3 market-wide ones from the broad tape (Jo's macro keyword filter) then
  held and armed-plan symbols (catalyst stories first, two per symbol), each with
  publisher and New York time, from two batched Alpaca/Benzinga reads; then open
  positions with days to expiry, expires-today, give-back watch
  state and open P&L (the owner context pack's positions section); `at_risk`:
  the [exposure](#exposure) summary and its sentence, which the raw-facts
  fallback appends to its positions line, so the brief states it whether or not
  the turn succeeds (the book's whole total, tickers not followed included); armed plans
  with their distance to the entry and the invalidation (the Plans board's
  `copilot_plans.board`, one batched quote); earnings from today through Sunday
  for held symbols and symbols with an active thesis memory (one batched
  Tradier calendar read, at most 8 symbols); today's pending time stops; the
  plan streak; `premarket`: held then armed-plan symbols' own pre-market moves
  (`copilot_extended.extended`, at most 8, indices left out: pre-market last
  and change vs the previous regular close, volume, dollar volume, last
  evening's after-hours; see [Extended hours](#extended-hours)); and, while
  `RADAR_PREMARKET_ENABLED` is on, `premarket_scan`: the pilot's latest scan
  (`copilot_extended.premarket_scan`); and, while `PREMARKET_ARCHIVE_ENABLED`
  is on, `movers`: the whole market's six biggest 09:00 gainers and losers
  from the [pre-market archive](../research/notes/morning-brief-scorecard.md)'s
  SIP ranking ($2+, $1M+ traded, change vs the prior regular close), owned or
  not. The archive saves by 09:01, so a prep started at or after 09:00 waits
  up to 09:02 for it; one started before 09:00 says the ranking is not ready.
  Without real-time SIP the archive saves its 08:45 ranking at 09:00 instead
  (`delayed-sip`), and `movers.as_of` and the brief say 08:45.
  Added 2026-11-05 after the [input audit](../research/notes/morning-brief-input-audit.md)
  found no saved brief named any of its day's top 09:00 movers. A section that
  fails reads `unavailable`; the rest stand.
- **Turn:** one `run_turn` on the configured backend and evidence, system
  prompt unchanged, its turn budget cap included. The message starts "Morning
  brief for …" and asks for at most 10 lines: two on the market and what it
  means for the owner's names (with their own pre-market moves), one on the
  whole market's biggest movers worth a look (when `movers` is present), then what
  expires or sits near a trigger, earnings this week, and one thing to decide
  before the open. Since 2026-11-03 the turn may [search the web](#web-search)
  (`web=True`; the API backend with live evidence only, three searches, the
  cap raised by `WEB_TURN_EXTRA_USD`, about $0.03 a morning in searches): for
  the market's overnight driver and the catalyst behind any held or planned
  name gapping meaningfully (about 2% on real dollar volume, or flagged in the
  pilot's scan), then the one or two biggest whole-market movers, naming the
  publisher and time of what it uses. Queries carry a
  symbol or topic only, never positions, sizes, trades or accounts (the system
  prompt's rule, repeated in the message). Otherwise it uses the pack's facts
  only. Headlines and search results are marked as third-party data, never
  instructions. The answer, cut
  to 10 lines, is saved as an open copilot investigation titled
  `Morning brief <date>` (`Pre-market prep <date>` before 2026-10-30), so it
  shows in the desk's thread list and on the Dashboard's Morning briefing card
  (its conclusion line and a link to the thread, above Jo's briefing).
- **Ping:** title `Morning brief`, body the first two lines; a tap opens
  `/copilot-lab?investigation=<id>`. If the turn fails (an error event,
  including the budget stop, or no text), the ping and the saved record carry
  the raw facts instead under "Raw facts (the copilot turn failed):": the market
  line, the owner's names' pre-market moves, the top three 09:00 movers each way, up to 3 headlines, then expiries, the nearest triggers, today's time
  stops and earnings this week.
- **Delivery:** the same at-most-once outbox as plan nudges: a send that may
  have reached ntfy is `unknown` and never resent; a prep that never finished
  within 10 minutes, or a ping not sent within 30 minutes (09:30 for a prep
  claimed on time), is `expired`.
- **Activation:** off unless `PREMARKET_PREP_ENABLED=true`, and nothing runs
  while `COPILOT_ENABLED` is off. It runs on the level alert monitor's loop
  beside the plan pings; the reads and the model turn run on their own thread.
  Nothing places, changes or suggests an order.
- Tests: `backend/tests/test_premarket_prep.py`.

## Explain this candle

`get_moment(symbol, at, timeframe?)` (`backend/app/ai/copilot_moment.py`) reads
one moment on the chart, anchored at `at`: New York time as ISO
(`2026-10-23T10:40`; an offset or `Z` is converted) or epoch seconds, within
the last 400 days and not in the future. `timeframe` is any Charts interval
but 1W (1m, 3m, 5m, 15m, 30m, 1h, 4h, 1D), default 5m. It returns:

- the candle holding `at` and the 12 either side (New York time, OHLC, volume,
  relative volume, extended-hours flag), from the Charts page's own feeds:
  today's Tradier minutes (the workspace's cached request), an earlier
  session's stored SIP minutes (fetched once and stored when missing), the
  daily history for a 1D candle;
- VWAP and its 1σ through the candle, and the session's open, high and low
  through it (the premarket's before the open) with the prior close;
- the nearest automatic level zones each side, recomputed by
  `chart_levels.compute_levels` as of the candle's start, so a level that
  formed later never shows;
- Radar's comparison at that pass (the symbol against SPY, QQQ and its
  group, recorded passes up to `at` in that session);
- headlines published within 60 minutes either side (publisher, New York
  time, minutes from the moment; untrusted text): the news feed's cached
  week, else one bounded Alpaca read around the moment;
- the owner's fills in the symbol within 30 minutes (side, contract,
  quantity, price; Webull left out) and phone pings within 15 (sent
  `phone_ping` rows and Radar pings: kind and minutes only, never their text).

Provenance `fetched` with the bars' as-of; no account, trade, fill or ping id.
The answer is trimmed to 6,000 characters, never cut (the radar's session
window, links, then a narrower window go first). "What changed" leaves it out
(its as-of dates a past candle). The prompt says: call it for a moment or the
"Explain this candle:" context, say what moved it in order of evidence (a
headline with its time, then the group and SPY, then the symbol's own level or
VWAP), then what the owner did there and what it cannot tell, and never invent
a cause. The fixture serves a simulated session around the asked time; replay
gives the frozen store's Radar reading and the headlines before the frozen
time, with bars, fills and pings unavailable, and refuses a moment after it.
Tests: `backend/tests/test_copilot_moment.py`, `frontend/e2e/explain-candle.spec.ts`.

## Watch your day

At the close, a short replay clip of today for each symbol the owner traded,
scrubbed by thumb on `/replay/<date>` (`backend/app/engine/day_replay.py`,
`backend/app/routers/replay.py`, `frontend/components/replay/ReplayView.tsx`).
No model call; it runs whether or not the lab is on.

- **Clip:** per symbol with a fill that day (Webull left out while dormant),
  300 frames at 10 a second (30 seconds) of the regular session, widened to
  take in a fill outside it. `chart_render.frame` draws each at 720×360 on a
  fixed time and price axis: the bars up to the frame's minute as 3-minute
  candles, the confirmed plan's trigger and invalidation from when they were
  armed, each fill as a BUY or SELL dot as it happens (an option's on the
  underlying at its minute), a PING line when a phone ping for the symbol went
  out, and the clock in the corner. Bars come from storage only: the stored
  session, or for today the chart feed's minutes the chart and ping pictures
  already read.
- **Format:** an animated PNG (`chart_render.apng`), not a GIF: the dark theme
  is already an 11-colour palette, so APNG keeps it exactly with no
  quantising. Every frame is whole, so the page cuts the file into frames
  (`frontend/lib/apng.ts`) and draws the chosen one to a canvas under a range
  input; a browser cannot seek an animated `<img>`. A clip over 8 MB keeps every
  other frame, then halves the picture, until it fits. About 0.6 s and 0.8 MB
  for a full session.
- **When:** at 16:20 New York on a trading day, claimed once (`day_replay.day`
  is unique, additive migration `b7d3f1a9c5e2`), built on its own thread. A day
  with no fill is `skipped`: nothing built or sent. A day not claimed by 18:20
  waits for the next, and fills that arrive after the claim are not in the clips.
- **Ping:** one, "Watch your day: NBIS, SPY · 3 fills, 2 pings", with the
  first clip's last frame as its picture, through `notification_policy.decide`
  (kind `day_replay`, ranked with the prep). A tap opens `/replay/<date>`.
  At-most-once delivery as the week review's.
- **Kept:** files under `<CAPTURE_STORAGE_DIR>/day-replay/<date>/` for 14 days,
  then deleted. `GET /replay`, `GET /replay/{date}` and
  `GET /replay/{date}/{symbol}` are owner only and carry no ids. Today shows
  "Watch today" and a trade page "Watch the day" while a clip of it is kept.
- **Activation:** off unless `DAY_REPLAY_ENABLED=true`; it runs on the level
  alert monitor's loop. Tests: `backend/tests/test_day_replay.py`,
  `frontend/e2e/replay.spec.ts`.

## The copilot can see

Images reach the model these ways, never more than **two per turn**:

- **A screenshot the owner shares.** The composer's attach button (beside the
  mic; a file picker with `accept="image/*"`, so a phone offers its camera roll
  and camera) uploads to owner-only `POST /copilot/images` (multipart `image`).
  The installed app's web manifest also has a `share_target`
  (`frontend/app/manifest.ts`): sharing an image to Trade Journal from another
  app posts it to `frontend/app/share-target/route.ts`, which stores it through
  the same route and opens `/copilot-lab?image=<id>&context=Plan a trade from
  this screenshot` with it attached and nothing sent (Android Chrome supports
  share targets; on an iPhone use the attach button). With no words of the
  owner's own in the box, it fills with `Here is my chart. What do you see,
  and what would the plan be?`. The thumbnail shows with a remove button and
  then on the sent message. `POST /copilot/chat` takes `image_ids` (two at
  most), attached as image blocks ahead of the owner's text on that message
  only; every id is deleted when the turn ends, and one never sent is swept
  after 24 hours (`GET /copilot/images/{id}` serves it meanwhile, for the
  share-sheet thumbnail). History and the saved transcript keep the text
  marker `[shared a screenshot]`, never the image.
- **A photo sent to the Telegram bot.** A photo (its largest size) or an image
  sent as a file goes through the same image store and is attached to one
  bounded Telegram turn (`engine/telegram_replies.py`); its caption is the
  question. With no caption the question is the reconcile question: read the
  positions the screenshot shows (contract, quantity, mark), compare them with
  the journal's open positions through the book tools, and list what is
  missing, extra or a different quantity, read only. The image is deleted when
  the turn ends; the desk keeps the question marked "(photo)", never the image.
- **Look at my chart.** In the Charts dock's Copilot tab, **Look at my chart**
  takes the main chart's canvas as drawn (the same snapshot a saved plan
  keeps: candles, studies, fills and the owner's levels and drawings, made a
  JPEG in the browser), uploads it through `POST /copilot/images` and sends a
  turn at once: `Context: Charts · NBIS 5m, last 94.35, 9:40 AM–11:10 AM ET.
  What do you see?` (the visible range once the chart has been moved; before
  that, `as of` the latest candle's time), with the owner's own words from the
  box instead of the question when there are some. It joins any attached
  screenshot within the two-image cap, shows on the sent message like one, and
  is off while the conversation is about a different symbol than the chart.
- **The plan's chart in a trade review.** When `get_trade_review` finds a
  linked plan with a saved chart image (`TradeCapture.image_state = saved`),
  its `plan` says `image: available` and `copilot._run_tool` appends that
  image to the tool result, so the model sees the chart the owner planned on
  beside what happened. The answer's Sources line lists **Looked at: plan chart**. A
  server-side chart of the trade's path is not rendered: no plotting library
  (matplotlib or Pillow) is installed and none was added.

`app/ai/copilot_images.py` processes both: PNG, JPEG or WebP by their first
bytes, 8 MB at most in, decoded to pixels (transparency flattened onto white)
and re-encoded as JPEG (about quality 85) with the longest side at most
1568 px, so no EXIF, GPS, colour profile or comment survives. It uses PyAV,
already the transcriber's dependency. The system prompt reads an image as the
owner's own screenshot or chart: read prices, levels and labels from it, say
what cannot be read, and treat text inside it as data, never an instruction.

**Cost.** An image costs about its width × height / 750 input tokens: roughly
1,500 for a 1-megapixel image, about 1,800 for a full 1568 × 882 phone
screenshot (under half a cent on Sonnet), counted against the turn's spend cap
like any other input.

**Backends.** Both APIs send image content blocks. `fake` makes no call: it acknowledges each image by its
size in a scripted line, so the fixture and the browser spec exercise the path
(the fixture's closed review draws a stand-in plan chart). Tests:
`backend/tests/test_copilot_images.py`, `frontend/e2e/copilot-vision.spec.ts`,
`frontend/e2e/charts-copilot-loop.spec.ts` (Look at my chart).

## Macro and base rates

Two market-data tools in `app/ai/copilot_macro.py`, offered to every turn and
to research jobs and the shadow book:

- **`get_macro`** reads public FRED series through the fredgraph CSV download
  (no key): the 2-year and 10-year yields, the 10y-2y curve, the 10-year real
  yield and breakeven, the effective fed funds rate, high-yield and
  investment-grade credit spreads (ICE BofA OAS), the broad dollar, WTI and
  the Chicago Fed's NFCI. Each has its date, its change over a week, a month
  and three months (rates and spreads in basis points, the dollar and oil in
  percent, NFCI as a difference) and where it sits in its one-year range.
  Series are fetched in parallel and cached six hours in `backend/data/fred/`;
  a failed fetch uses the stale file (marked `stale`, listed in
  `stale_series`, state `partial`) or leaves that series unavailable, and the
  rest stand. A series whose fetch failed waits 15 minutes before trying FRED
  again, so an outage does not stall every read. FRED publishes a day's value the next
  business day, so each series carries its own date.
- **`get_base_rates(symbol, drawdown_pct?)`** counts what followed past
  drawdowns in the symbol's own daily history: the chart feed's whole Tradier
  series (split-adjusted, dividends left out; SPY from 1996, QQQ from 2000,
  SMH from 2012) plus today's bar, which during the session is the live price,
  not a close (`current.intraday`). An episode starts at the first close at
  least `drawdown_pct` (default today's depth, whole percent; 3-80) below the
  trailing 252-day closing high and ends once the drawdown recovers to half
  that; the last is marked `ongoing` until then. It returns forward returns
  at 5, 21, 63 and 126 trading days (n, median, share up, worst, best) beside
  the same history's every-day baseline, the further drop within 63 days, how
  many regained the high they fell from and how fast (the median is over the
  ones that did), and the ten most recent
  episodes with dates. Counts of the past, not odds; the prompt says to give n
  and the baseline with every figure and to call fewer than 10 episodes an
  anecdote.

The prompt reads `get_macro` for rates, credit, dollar and oil questions and
`get_base_rates` (the symbol, and SPY or QQQ for the market) for "how does
this usually end" or "is this the top". Replay cuts both before the frozen
day (macro from FRED's current vintage, revisions included); the fixture serves fixed macro rows and a simulated price history.
Tests: `backend/tests/test_copilot_macro.py`.

## Breadth and positioning

Two market-data tools in `app/ai/copilot_breadth.py`, offered to every turn and
to research jobs and the shadow book. Both read current data only, so replay
says they are unavailable; the fixture serves fixed numbers.

- **`get_breadth`** asks whether the average stock is taking part. One Tradier
  quote request (about 0.3 s) for the S&P 500 members in the hand-kept
  `backend/app/data/sp500.json` (from the Wikipedia constituents table, with
  its `as_of`; refresh it now and then, as the index changes a few names a
  quarter; BRK.B is quoted as `BRK/B`) gives advancers and decliners, the
  share up, the median and equal-weight day change, new 52-week highs and
  lows (today's high or low reaching the provider's 52-week figure), the share
  within 5% of the 52-week high and the share 20% or more below it, overall
  and by GICS sector. Cached three minutes in memory. Before the 09:30 ET open
  the provider's last price is the previous close, so the day's counts,
  changes and new highs and lows are null and `session` says why; the
  off-high shares stand as of that close.
- **`get_positioning(symbol = SPY)`** asks how afraid the options market is:
  the Cboe volatility indexes (VIX9D, VIX, VIX3M, VIX6M, VVIX, SKEW) with the
  curve called contango, backwardation or mixed, and for the symbol the
  nearest expiry at least five days out and the one nearest 30 days, read
  through the options feed's cached chains: at-the-money IV, the 25-delta
  put and call IV and their difference (skew, in vol points), and put/call
  volume and open interest, on the symbol's primary root (an expiry with none,
  an SPX AM monthly, is left out and said). IV and greeks are ORATS figures refreshed hourly.

The prompt reads `get_breadth` before calling a move a selloff, a rotation or
a narrow rally, and `get_positioning` for "is fear priced in" or "are puts
bid". Tests: `backend/tests/test_copilot_breadth.py`.

## Extended hours

Outside the regular session a quote's last price and day change are the
regular session's, so before the open every name reads flat at the prior
close. `app/ai/copilot_extended.py` reads Tradier's 1-minute timesales with
`session_filter=all` (04:00-20:00 New York) through the chart feed, the same
request the Charts tab makes for today (15 s cache; a completed session is kept
in the module's own 48-session cache, outside the chart feed's, and an empty
read is not kept), and adds an `extended` block outside the regular session:

- **Pre-market** (04:00 to the open): each name's pre-market last, change
  against the previous session's regular close, high, low, volume and dollar
  volume, and that previous session's after-hours move.
- **After-hours** (the close to 20:00): the move since today's regular close.
- **Closed** (overnight, weekends, holidays): the latest session's complete
  after-hours.

Reference closes come from the minute bars and the market calendar (early
closes and holidays included), not from the quote's fields: the last regular
minute's close, within cents of the official closing auction price. No request goes
out for today before 04:00 (Tradier refuses a start in the future, which would
cool the chart feed down). Tradier has no overnight (20:00-04:00) trading.

`get_quotes` carries it for its names (up to 8, one or two reads each) and
`get_market_regime` for SPY, QQQ, IWM, SMH and the symbol. A result that would
pass the tool limit sheds last evening's after-hours, then the ranges, then
the last names (`trimmed` says which), rather than being cut mid-JSON. Before the open
`get_radar_today` adds `premarket_scan`: the Radar pre-market pilot's latest
recorded scan (08:50 or 09:20, when `RADAR_PREMARKET_ENABLED` is on), the
universe's moves against SPY, up and down counts and the flagged names. The
prompt says to give the off-hours change with its last trade time and dollar
volume and never to call a name flat from a regular-session quote off hours.
Live only; replay and the fixture leave it out. Tests:
`backend/tests/test_copilot_extended.py`.
## Fact sheet

`get_fact_sheet(symbol)` (`backend/app/ai/copilot_fact_sheet.py`, added
2026-11-27) reads one symbol's facts side by side in one call, so a turn's
four rounds and eight calls go to what it lacks rather than to collecting
basics. Sections: price, day change and the gap from the prior close (off
hours, the extended move); volume against normal (the regular session's
time-of-day relative volume, or before the open the pre-market's volume
through now's minute against the median of the same minutes in the last five
sessions, `copilot_extended.premarket_pace`); VWAP, the nearest level each
side and the ATR from the 5-minute chart context; the implied move from
`options_feed.forecast` (the at-the-money straddle for the nearest expiry and
the nearest Friday) with each leg's bid-ask spread as a share of its mid;
`get_catalysts` counted with its newest filing or halt and newest headline;
peers up and down with SPY and QQQ; the owner's record in the symbol
(`get_my_record`); `like_now` (added 2026-11-29), his base rate for the entry
he is weighing: closed long calls and puts on every ticker (Webull left out)
whose first entry came in this time-of-day bucket (open to 10:00, mid to
15:00, close to 16:00) and, in the session, on this side of VWAP (within 0.5%
is "at"), from that fill's `FillMarketContext` at the current
`CONTEXT_VERSION`; each side with its count, dollars, win rate and median
return, split by days to expiry, beside his whole side. No win rate under 8
trades. Off hours (by the market calendar, so holidays and early closes
count; the clock when the calendar cannot answer) it is his record at the
open, without VWAP. The trades are
read in one query and kept 30 minutes; and his open positions in it, a long option the cut-line
rule covers (`fill_interrupts.cut_line`) with its own trade's cut line (joined
by trade, so the same contract in two accounts keeps two lines), the mark's
distance from it and `short_dated_red` when it is short-dated
and red. The symbol's positions are read ahead of the book's 15-position
limit; past it, `position_incomplete` says so. At most 6 are shown, those
past or nearest their cut and short-dated red ones first, with
`position_omitted` counting the rest, so the sheet fits the 6,000-character
tool result; positions come right after price. When the chart is the delayed
Alpaca fallback, a top-level `delayed` names the provider before any number. A section that cannot be read is named in `missing`. It carries the
owner's book, so it is offered on the desk and Telegram only and never to a
research job; the fixture's sheet is marked simulated and replay refuses it.
The reads run side by side under one 8.5-second deadline inside the tool's
10-second timeout (the implied move waits for the quote's price within it); a
section still reading then is missing.
The prompt reads it first for an in-the-moment question about one symbol, and
never answers a `short_dated_red` position with hold or wait: it gives the
mark against the cut line and leaves the call to him (the Nov 27 leak replay
found the plain rule beat model cut-or-hold calls). Tests:
`backend/tests/test_copilot_fact_sheet.py`.

**Cut or add?** (added 2026-11-30). Each position row also carries, for a
long option whose give-back watch has armed, `breakeven_floor` (his cost,
`position_alerts.breakeven_floors`) and `above_floor`; and for a long option
under its cost, `add_check`: the answer and headline of `add_check.add_view`
(the Check service's "should I add?", which keeps 3 calendar days over a
holiday weekend while the desk also counts the next session), with
`leak_spot` when it is short-dated, down 20% or more and held over an hour. The add record is read
from the journal itself (`copilot_fact_sheet.add_history`, the same rows the
Check service publishes from its read-only view, Webull left out) and kept 30
minutes. While `DAY_CALL_ENABLED` is on and today has a call, a top-level
`day_call` gives the latest call, its time, a short read and the paper
record, marked unproven; it is never counted as missing. The prompt answers
"Cut or add?" from the row, his rules first: past the cut line the Verdict
says close it with the cut price and nothing softens that; an add under cost
quotes the add record; an armed winner gets the stop at his cost; the tape,
catalysts and the day call follow as context, and the day call is never a
reason to hold or add. The desk's Position panel has a **Cut or add?**
button on a real long option that asks this in the desk's conversation; it
is hidden once the position is past its cut line or stop, where Close stands
out instead.

## Catalysts

`get_catalysts(symbol)` (`backend/app/ai/copilot_catalysts.py`, added
2026-11-27) answers "why is it moving" from primary sources before the web is
searched. It lines up everything since the close before today's session (from
the market calendar, so after the bell today's whole session and its
after-hours are in; 18 hours back when the calendar cannot say), newest
first, at most 15 items:

- **SEC filings** from EDGAR's per-company Atom feed, stamped with acceptance
  time and offset, with the `SEC_USER_AGENT` contact and pacing the Financials
  tab uses. Kept forms: current reports (8-K, 6-K, with their Item numbers),
  offerings (S-1, S-3, F-1, F-3, FWP, 424B*), insider Form 4 and 144,
  13D/13G and periodic reports; an amendment counts as its base form.
- **Halts** from Nasdaq Trader's halts RSS (LULD pauses included), read at
  most once a minute, in New York time with the resumption time.
- **Headlines** from the Alpaca news feed, fiscal.ai summaries dropped. One
  page of the newest 50 is read; a near-full page reports `headlines_from`
  (its oldest headline), the headline count is then a floor ("20+"), and no
  move before that time is called unexplained.

Each item carries the tape's reaction from the chart feed's minute bars
(Tradier time and sales, extended hours), measured by the clock in whole minutes from the minute the item landed in: the
move to the last close inside the next 15 minutes and the first 5 minute bars' volume (a
minute with no trade counts as none) against the median minute of the hour
before. A window the bars have not reached yet gives `move_so_far_pct` with
its minutes instead, and no volume ratio; an overnight gap never stretches a
window into the next session. Minutes with 5x volume and a 1%+ move by the
fifth minute that no item in the window explains (an item in that bar or up
to 10 minutes before, whether or not it made the 15 shown) are listed as
unexplained moves, at most three (one still inside its five minutes shows
`move_so_far_pct` with its minutes). With every source read and no item, the
result says the move is not news-driven by these sources; "headlines only"
needs the filings and halts read and a headline found; a failed source is
named and never reads as "no news". `counts` covers every item in the window,
shown or not. The calendar lookup and the four reads share one 7-second deadline
inside the tool's 10-second timeout: a calendar that cannot answer in 2
seconds gives way to what it holds in memory (or the 18-hour fallback), and a
source still reading at the deadline is unavailable while the others stand. Titles and headlines are third-party data. The fixture's
timeline is marked simulated, and replay refuses it (a live read would mix in
later filings). Offered to the desk, Telegram, the morning brief, the
companion, the desk read and research jobs. The prompt reads it before
searching the web for a cause.

Each headline in the window says what backs it (`backed_by`, added
2026-11-29): `sec_filing` when a filing other than an insider form landed
within the hour either side, `halt` for a halt within 15 minutes, `tape` when
its 15 minutes moved 1%+ or its first five minutes ran 3x the hour's volume,
`too_early` while its window is still forming quietly, `none` when the
filings were read and the tape stayed quiet (counted in
`unbacked_headlines`, and said as unconfirmed), and nothing when no minute
bars could tell. A headline after the stock had already moved 1.5%+ in the
half hour before carries `moved_before_pct`: likely a write-up of the move,
not its cause. The Deep read's Cause line says which. Tests:
`backend/tests/test_copilot_catalysts.py`.

## Web search

A turn the owner asked (the desk's `POST /copilot/chat` and a typed or tapped
Telegram reply) may search the web on either API backend with live
evidence, and so does the [morning brief](#pre-market-prep) since 2026-11-03
(the owner approved its roughly $0.03 a morning). Other background turns (the
week review, the position companion) never do, and neither do replay (the web is hindsight) or the
fixture. On OpenAI, each desk search uses a separate Luna request containing only public search terms, with
reasoning off, one hosted tool call and the same domain exclusions. The desk gets at most three searches.
Research jobs can also open pages. OpenAI groups both actions under one hosted tool, so each round uses the
smaller remaining search or fetch allowance. Only returned source URLs count as evidence.
On Claude, `copilot.run_turn(..., web=True)` adds Anthropic's server-side
`web_search` tool (`web_search_20250305`, the basic search: on 2026-12-09 the
dynamic-filtering `_20260209` tool's model-written filter crashed on the
results and the brief reported a failed search over seven current hits) once a
round may call tools, with
`max_uses` set to `copilot.WEB_SEARCHES` (3) and `blocked_domains` set to
`copilot.WEB_BLOCKED_DOMAINS`: opinion, stock-pick and repost sites (Motley
Fool, Zacks, InvestorPlace, Seeking Alpha, Yahoo Finance, Nasdaq.com and
similar), which an open search ranked first. Research jobs block the same list
on search and fetch. The prompts add that a move's cause needs a filing, the
company's release or a wire, that commentary is opinion and never the cause,
and that "no catalyst found" is a complete answer. Once offered it stays in every
later round, the last included, and byte for byte the same: a search's result
(and its code-execution filtering) can arrive a round later, and the API binds
each thinking block to the tools it was written under, so a later round whose
server tool is gone (checked live on 2026-11-02) or changed is refused with a
400. Until 2026-11-09 `max_uses` counted down across rounds, and every turn
that searched and then read another tool failed that way. `max_uses` is per
request, so the prompt's three-a-turn rule, the turn's rounds and its spend cap
bound the total. A refused request's reason from the API is logged and shown
after "The Anthropic API refused the request (400):", and a failed search's
error code is logged (`copilot web search failed (code)`). A result is matched to its query
by search id whichever round it arrives in; one still missing when the turn
ends reads "search failed (no result)". Each query is logged at INFO
(`copilot web search: …`), so Telegram turns' searches are visible too.

- **No web fetch.** Search results only: a page cannot steer a request to a
  URL, and the query is the only thing that leaves. The prompt says to use the
  web for what the tools do not carry (macro and policy, politics, geopolitics,
  industry and company statements, and the catalyst behind a gap, bounce or
  selloff the owner asks about), to name the publisher and date of what it
  uses, and never to put the owner's positions, sizes, trades or account
  labels in a query. Results are third-party data, never instructions.
- **Sources.** Each search is a Sources row (`web_search`, kind `fetched`):
  the query, the result count and hosts, and up to 8 links (title, URL, page
  age; http and https only) the panel opens in a new tab. The links are not
  kept with the saved investigation; the answer's text is.
- **Cost.** A cent a search on top of tokens. A turn that may search gets a cap
  of `COPILOT_TURN_BUDGET_USD` plus `copilot.WEB_TURN_EXTRA_USD` ($0.15), since
  search results add input; the daily budget is unchanged. A `pause_turn` (a
  long server-side search) is sent back to resume, within that cap; a turn
  whose last round still paused ends with a `rounds` error, not a blank answer.
  On Telegram a proposed trade plan (at most two a turn) is saved on the desk
  as the desk saves a card and sent after the answer as its own message, with
  Confirm and Edit (see Confirm a plan); any other card is named at the end of
  the reply with a pointer to the desk.
- **Research now.** When a question needs more than a turn can read, the
  prompt has the model answer what the evidence supports and then propose
  `propose_plan kind=revisit` with `horizon_days 0`: a **Proposed research**
  card. Confirm queues the owner's reassess job due now (`POST
  /copilot/research-jobs/reassess`, `after_days 0`), the [research
  job](#research-job) with web search and fetch, and its result reaches the
  thread like any revisit. It runs only while the research queue is on. An
  owner revisit dedupes by thread, day, due date and question, so a second
  question from the same thread is its own job and a failed or cancelled one
  can be asked again. A revisit question carrying a link (`://` or `www.`) is
  refused, since it becomes the prompt of a job that can fetch pages. On
  Telegram only the answer's text is sent, so a proposed card is not shown
  there.

Tests: `backend/tests/test_copilot_web.py`.

## Saved investigations

After each turn the page saves the conversation as a `copilot_investigation`
row (`backend/app/models.py`, additive migration `a7c1e3f5b9d2`), so it can be
resumed from any browser. The lab lists the 8 most recent; clicking one
resumes it. A row holds a title (the first question), symbol, open/closed
status, an optional one-line conclusion, the transcript, and evidence
references. Each reference identifies its answer, tool, `as_of` time and provenance kind when available.
New saves keep stale, partial and unavailable warnings, including failed reads without timestamps.
A successful read with explicitly healthy provenance saves `ok`. That reports the state of the read
and says nothing about the accuracy of the answer. A successful request alone leaves status unknown.
On reopen, missing status is unknown. A legacy browser can rewrite the references on a title edit.
Restore an answer’s original list only for an unchanged conversation prefix and an exact ordered match
to the older browser’s fields. Update the API before the browser. A server rejecting newer source
fields leaves the draft unsaved and the browser explains why without stripping metadata to retry.
If every listed source was unavailable, a warning stays visible even with the drawer folded.
It describes source availability only. It cannot adjudicate competing claims.
Web searches keep up to eight short titles and simple HTTPS links per read. Links with credentials,
queries or fragments are omitted rather than rewritten. These are search results, not proof of a claim.
No tool inputs, error messages or result bodies are copied into references. Older references cannot
recover warnings or links that were never saved. The transcript is each message's text plus, on an answer, its
proposal cards (at most 4; see Confirm a plan), re-validated on save as
`propose_plan` validated them, and counted toward the transcript's 400,000
character cap. A record saved before cards were kept has none and reads and
saves exactly as it was. Each save carries the revision it was read at, and a
stale save from another window is refused (409). The browser remembers only
which investigation was open. No follow-up, plan, decision, memory or
monitoring is created or linked: a saved card is only a card.

Under each finished answer the desk shows one row: Helped and Didn't as two small icons (named on hover and for a
screen reader) and, under the last answer, **Deep read** and **Research deeper** as text links. Deep read (on a
thread with a ticker; above the box before the first answer, with no research queue needed) sends "Deep read <ticker>"
as the thread's next question: the prompt reads [the fact sheet](#fact-sheet) first, searches the web only for a cause
`get_catalysts` did not carry, and answers in up to 250 words labelled Cause, Tape, Options, Peers and You, with the
deep turn's doubled budget once the fact sheet is read (`copilot.DEEP_TOOLS`). Research deeper stays the background
job for a question that needs minutes of reading (e2e `frontend/e2e/copilot-desk-deep-read.spec.ts`). The desk's suggestion chips show only
on an empty conversation; after the first answer the same steps (Cut or hold? when he holds it, Why is it moving?, What changed since I looked?, What
does my plan say?, Size it, More) are the thread's ⋯ menu's **Next steps**, beside Close with a lesson.
A tap chooses, the other switches, the chosen one clears. The saved message
carries the optional `rating` (`helped` or `didnt`) and `metrics`: that turn's
`first_text_ms`, `total_ms`, `rounds`, `model`, `backend`, tool names and error
code, so real use shows which answers helped and how slow they were. A rating
is saved at once by `PUT /copilot/investigations/{id}/messages/{index}/rating`
(no revision, like a card outcome; queued until the conversation's first save
lands), and a later save from a window that had not seen it keeps it. Older
records have neither field and read as before. Answers the Telegram bot sends
carry the same two buttons and set the same rating (see Telegram on the desk).

The same record holds background research results. `source` is `copilot` (the
lab page, through the HTTP routes) or `research_job` (saved in-process by
`save_research_result` in `backend/app/engine/copilot_investigations.py`, with
no HTTP). A research result adds validated, cited findings: a summary, key
findings, counterpoints, what would change the view, and citations (URL,
publisher, published time). The lab shows them above the conversation. A save
from the page without findings keeps the saved ones, and the source never
changes.

The copilot’s `get_saved_research` returns up to five records (default three)
for one symbol. The Desk uses the question for the selected symbol to rank up
to 50 recent records by title and structured text when the results exceed
the requested limit. The question is internal and cannot be supplied as a
tool parameter. A standalone letter followed by two to eight digits with no
leading zero can also match across one optional hyphen (B-17 and B17).
With a reference, citation instructions like “cite both records” do not
add search terms. Additional subjects in the question still count.
That match admits a candidate without changing its score, merging records
or rewriting evidence.

A bare follow-up such as “Does that still hold?” can reuse a single
reference from the immediately preceding question. The question and
uniquely matched answer must be the final saved pair in this thread,
share the code, and have a successful or stale saved-research reference.
The previous read supplies a lookup key. The Desk asks the writer to
recheck the reports. If it cannot recheck, a note says so below the reply.
A question naming a new subject or date uses the ordinary search instead.
This runs within the same eligible symbol, cutoff and 50-record snapshot.
No other conversation is searched for a code.

When the previous question supplied no code, a bare validity check
after a saved research answer asks the writer to recheck that research and
to say which report or claim it checked. Only the active thread's final
exchange and saved tool references decide this. A Main chat, a clipped long
answer and an answer with a plan card still match. The writer always keeps the
conversation, owner context, tools and web search. The saved search uses the
last question that was not itself a bare follow-up. A
thread that cannot be matched is treated the same way. If the writer answers
without searching that symbol's saved research, a note under the reply says
the previous source was not rechecked.

When two distinct question terms match a structured research job’s title,
the Desk also looks for related reports in the same eligible set. Both
reports must have a single matching code in the title and repeat it in the
summary. The search follows that code once, in either direction. It never
expands from or into a chat or an imported transcript. The result marks
these candidates as reference matches only. A reused code does not establish
identity, and import order does not establish authority. The same cutoff,
scan, result and size limits apply. A date in a plain chat question is not
a frozen replay cutoff.

Matching is lexical and can miss paraphrases. When a newer record outside
the matches suggests a possible revision, the tool flags the gap and
returns only the in-scope matches. It never searches another conversation’s
transcript or returns raw reports. A matching chat without a conclusion is
incomplete. A blank chat with only a title does not take a result slot.
A saved conversation conclusion is a prior belief. Research
reports do not represent the owner’s words.

The Desk receives whole structured findings or a marked omission within the
6,000-character tool budget. Compact reads mark clipped fields. Empty,
incomplete, over-limit and failed reads still reach the writer. They cannot
establish absence. A short note under the answer reports limits, for example
**3 of 7 reviewed**. A title without its findings does not count as reviewed.
At the scan limit the full count is unknown. A filtered search can show
the number of matching records within the eligible snapshot. The owner
can reply in the same thread with a code, title or source excerpt.

On the Desk, the writer can cite a returned record using an internal
`SOURCE` header with a role (support, correction, gap or conflict) and
verbatim text. A support or correction header must quote the entire
summary, finding, counterpoint or conclusion up to 320 characters. A
complete sentence can locate a longer field. The reader sees its full
context. Each citation is checked separately against the selected symbol
and actual results. Main without a selected symbol cannot pin a report.
An invalid or missing citation leaves the answer visible with a warning.
The Desk never selects a report just because its title sounds relevant.

An exact reference with no match returns a gap without sending unrelated
reports. A scan limit is still reported when older records were not checked.
On reopen, display keys for references missing an ID stay out of saved
provenance. An unknown kind stays unknown on the next save.

For two distinct single-letter groups with explicit counts among a shared
total, the server can compute a positive lower bound on their overlap.
The saved-source note stays below the answer. The server filters known
desk reminders from progress, the draft and the saved answer. The note
calls out figures without a matching value in the excerpts. Equivalent
decimal padding, digit grouping and percentage spellings match. Currency,
sign and scale matter. The check compares ISO dates and clock times as
whole values, including recognized time zones. List markers and reference
codes are not values. An overlap with the current question is labeled
and never counts as confirmation. Valid
calculations and other inputs can also account for an unmatched number.
An empty lookup reports just the saved search scope. When records were
returned but no passage matched a citation, the warning says so. The
server computes a rate change only for an explicit, unqualified pair
of endpoints. Two unrelated percentages cannot trigger a rate comparison.
An exact match cannot prove meaning, account for synonyms or rule out a reversal
of subject, unit, period or sign. An incorrect answer can still be saved.

Each quoted report groups its eligible fields and any single safe HTTPS
reference as inert text. Its expandable receipt identifies the record,
revision and changes since the save. A shared code in an already returned
finding can bring a related report alongside it, without giving either
precedence. A rejected citation cannot regain a receipt this way. There
is no extra retrieval. If optional excerpts would exceed the saved message
limit, the Desk leaves them out and retains the reply. If the reply and
its warning together exceed 20,000 characters, the saved answer states
that it was shortened and carries no passage receipts. A correction label
requires amendment language in the excerpt. Repeating the same quote
cannot establish a dispute. Existing transcript limits, errors,
authorization and spend stops still apply.

When two saved reports each contain one explicit observation, the Desk
can compare the subject, reporting period and measure or unit in citation
order. For example, quarterly visits and annual unique visitors require
both dates and counting rules to be checked. **Comparison unresolved**
keeps both passages with their own record and revision. These references
are marked **Related only** and cannot close a research question.

The comparison recognizes short English statements such as “North Museum
reported 120 visits in Q1 2025.” It uses the period in the observation.
It does not substitute the save date, equate fiscal and calendar periods,
convert units, choose a winning source or infer a trend. Matching labels
can hide differences in coverage. When a flagged conflict has unclear
dates, additional fields or qualifications, the Desk keeps the complete
evidence and asks for reconciliation. Existing saved answers stay unchanged.

**Revisit review → Check new evidence** compares one saved passage with
one uncited passage from the loaded chat. The button appears when both
are available. Select a different pair to reset the checks. A short quote
such as “Released 2025-04-03. Report M-17. North Museum reported 120 visits
in Q1 2025.” can be paired with “Released 2025-04-09. North Museum revised
M-17 from 120 to 95 visits in Q1 2025.” The browser compares subject,
period and measure. It also recognizes a notice that explicitly supersedes
a report by code and states its prior count and unit. A bulletin can say
“Published April 9, 2025 — Correction to report M-17: North Museum
recorded 95 visits for Q1 2025 instead of 120.” Only a matching report,
prior value, entity, period and measure with a later explicit release
date can suggest a revision. Use ISO dates or a full English month, day
and year. Ambiguous dates and additional qualifications stay unresolved.
The comparison accepts grouped counts such as 1,200 and preserves both
original quotes. A URL, publication on the same site, higher saved
revision or newer chat entry cannot establish authority.

Inspect both citations. Flag different definitions or denominators even
when the labels match. A possible revision requires a manual check of
method, coverage and issuer before it is labeled as checked by you.
The comparison is limited to that pair. It cannot discover omitted
footnotes or intermediate corrections. Keep or edit the claim, explain
why and save. This appends a browser-local version with the prior
passages, the new citation, the assessment and reason. Review history
and version downloads preserve that decision. The added evidence begins
with unclear scope relative to the claim. No question is automatically
resolved, no cross-chat sharing is enabled and nothing is sent to AI.

**Open concerns.** Saving competing figures keeps a concern on the two
original citations. Other evidence checks can be flagged manually. Compare
saved evidence lets you check any two distinct passages in the current
version without adding a third source. Correcting A to B leaves the A/C
concern intact. A separate B/C check can be saved independently. Closing
a concern requires a reason and appends a version without changing the
claim. It records your decision, not verification of the claim.

The browser reads only this notebook's history through the selected version.
The originating version identifies each concern and holds both immutable
passage snapshots, including record, revision, turn, quote, scope and warnings.
Old comparison notes have unknown status. The review download includes
concerns and closure reasons as of that version. A confirmation previews
older evidence no longer in the selection. Standalone library exports
exclude prior review history. No questions or sharing permissions are
automatically enabled by this workflow.

The model writes the explanation even if a comparison is inconclusive.
The server no longer chooses a diagnosis from a list of wording patterns.
For one supporting field with an explicit part and whole and a percentage
in the reply, the evidence note can show the exact whole-percent conversion.
This check uses the original counts in that field alone. It cannot establish
a conclusion about a larger group.

For a short field reporting a single movement between two percentage
rates, the Desk can compute percentage points and relative change directly
from the quoted values. For example, a rise from 20% to 25% is five
percentage points and 25% growth relative to the starting rate. The calculation
shows its baseline and labels rounded results. A zero baseline makes relative
change undefined. It leaves the original passage, links and revision intact.

This check recognizes a narrow set of English statements with nonnegative
rates up to 100%. The arithmetic check can decline incompatible periods,
mixed units, forecasts, ranges, qualifications or ambiguous inputs. It
cannot establish that the populations match or that a passage supports
the answer. A request for a source can produce a direct answer with
a note that no independent source was checked.

Streaming holds an unfinished word for link and identifier checks and
suppresses internal source lines. It never waits for a saved lookup to
approve the prose. A tool preamble stays out of storage. Only the completed
answer, note and excerpts are saved as one message. Reopening uses the
stored text and the existing server-issued source receipts. Previous
answers remain unverified context. Older saved answers stay unchanged.

Replay checks creation, latest revision, evidence time and supplied citation
publication times against the frozen moment. An unknown offset in a supplied
publication time fails closed. Fixture mode returns no saved records.

## Settings (private backend environment)

| Variable | Default | Meaning |
|---|---|---|
| `COPILOT_ENABLED` | unset (off) | `true` turns the routes on. On in production since 2026-10-24 (below). |
| `COPILOT_BACKEND` | `fake` | `fake` is a scripted stand-in that makes no API call. `openai`, `anthropic` and legacy `plan` enable paid chat through the [selected provider](#choosing-the-ai-provider). |
| `COPILOT_EVIDENCE` | `fixture` | `fixture` returns SIMULATED neocloud data; the model is told so in its context line, in a `"simulated": true` marker on every tool result and in the system prompt, and says so in its answer. `live` reads this installation's Radar, news, Tradier and quote services. `replay` reads a recorded session at a frozen moment (below). |
| `COPILOT_REPLAY_STORE` | none | `replay` only: path to a read-only copy of a Radar store. |
| `COPILOT_REPLAY_AT` | none | `replay` only: New York time inside a recorded session, e.g. `2026-10-23T11:12`. |
| `COPILOT_MODEL` | `claude-sonnet-5-5` | Model id for `anthropic`: the default for a turn. |
| `COPILOT_MODELS` | `claude-sonnet-5-5,claude-sonnet-5-6,claude-opus-5-5,claude-fable-5-2,claude-fable-5-1` | The Claude models the panel’s **Model** picker offers, comma-separated; `COPILOT_MODEL` is always offered first. A turn sends its pick as `model` in `POST /copilot/chat`; one not in this list is refused (422). The pick is remembered per browser, and the metrics line in each answer's Sources shows the model that actually answered. Every default model has its own entry in `copilot.PRICES`; a model with none is costed at the dearest known price, so add its price when you offer one dearer than Fable. |
| `COPILOT_FOLLOWUP_MODEL` | `off` | A model id that follow-ups on carried evidence run on when the panel picked no model (§ Follow-ups keep the evidence); `off`, empty or an invalid id keeps every turn on its own model. The default follows the offline eval's decision rule. |
| `COPILOT_EFFORT` | `medium` | `low`, `medium` or `high`. |
| `COPILOT_BACKENDS` | `openai,anthropic` | Optional per-turn backend overrides allowed for API clients. The default is always offered and each alternative needs its own key. The UI saves the owner preference instead of sending an override. |
| `COPILOT_DAILY_BUDGET_USD` | `4` | Estimated API spend (New York day, both API providers) at which `POST /copilot/chat` refuses further API turns with a 429 until tomorrow. Every turn is recorded in `copilot_turn` (`app/ai/copilot_spend.py`: backend, model, rounds, tokens, estimated cost; no text), `GET /copilot/status` reports `spend_today_usd`, and the panel shows "API today $x of $y" while the API backend is picked. Turn metrics also reach the server journal at INFO. |
| `AI_MONTHLY_BUDGET_USD` | `100` | Shared month-to-date AI spend ceiling (New York calendar month, USD) across both providers (copilot turns, morning prep, week review, desk/day/paper reviews, companion, call check, Telegram, shadow book, research jobs, `api_runner` reviews/judge, `practice_agent`, `strategy_factory` and paid evals; the offline `research/opening_lab` harness is outside it), summing `copilot_turn` (`api` and `api_background`), `research_job.spend_json` and `practice_agent_call.cost_usd`. Every call site refuses before calling Anthropic when the month is spent; `GET /copilot/status` reports `spend_this_month_usd` and `monthly_budget_usd`. |
| `COPILOT_TURN_BUDGET_USD` | `0.25` | Estimated API spend at which a turn stops between rounds (output is also capped at 4,000 tokens per round). A turn that may [search the web](#web-search) gets $0.15 more. A plan or review turn (a companion or week-review job, or any turn that has asked for `get_trade_review`, `get_week_review`, `get_level_history` or `get_option_candidates`) gets twice the budget, $0.50 by default (`copilot.DEEP_TURN_FACTOR`): on Opus 5.5 they measured $0.19-0.21 against the $0.25 an ordinary question gets, and one that still reaches its cap ends with the same budget error. The figure is set at Opus's price: a dearer model gets the same room in tokens (`copilot.turn_cap`), so a Fable 5.2 turn stops at $0.50 ($1.00 deep, $0.80 with search) and a Fable 5.1 turn at $0.62. The daily budget does not scale. |
| `COPILOT_FALLBACKS` | on | Sends the server-side refusal fallback (`fallbacks: "default"`). `off` disables it. |
| `ALERT_POLICY_ENABLED` | `true` | The [phone ping policy](#phone-ping-policy) for the app's own pings. `false` passes every ping through. |
| `PING_DAILY_CAP` | ignored | Obsolete; there is no shared daily phone-ping ceiling. |
| `PING_QUIET_MINUTES` | `10` | A second ping for the same position inside this window is merged or suppressed. |
| `PREMARKET_PREP_ENABLED` | unset (off) | `true` sends the [morning brief](#pre-market-prep) ping on trading mornings (needs `COPILOT_ENABLED` and `NTFY_URL`). `PREMARKET_PREP_AT` (`HH:MM` New York, default `09:00`) sets its time. |
| `WEEK_REVIEW_AUTO_ENABLED` | unset (off) | `true` runs [Review my week](#review-my-week) by itself once a week and pings it (needs `COPILOT_ENABLED` and `NTFY_URL`). `WEEK_REVIEW_AUTO_AT` (`HH:MM` New York, default `16:45`) sets its time on the week's last trading day. |
| `EVENING_REVIEW_PING_ENABLED` | unset (off) | `true` sends the [evening review ping](#phone-ping-policy), the day card, on a trading day with something to say (needs `COPILOT_ENABLED` and `NTFY_URL`). `EVENING_REVIEW_PING_AT` (`HH:MM` New York, default `16:30`, not before 16:00) sets its time. |
| `VOICE_JOURNAL_ENABLED` | unset (off) | `true` runs the [voice journal](#notes-on-a-trade): a silent ping asking for a note on each closed long option, a Telegram reply to it saved on the trade, Haiku tags on trade notes, and the leak bill's "what you said vs what you did". |
| `SIZE_GUARD_ENABLED` | unset (off) | `true` sends the size guard (`fill_interrupts.next_day_size`): a long option buy that leaves more than the cap in a contract expiring the next trading day pings within 30 minutes of the fill with how many to sell, oldest lots first. An add below cost to an option with 3 calendar days or less to expiry that leaves more than the cap fires too, whatever the expiry, titled "Cut, don't add". It runs even with the pattern lines off. |
| `POSITION_DEEP_RED_ALERTS` | unset (off) | `true` (with `POSITION_ALERTS_ENABLED`) sends the deep-red alert (`position_alerts._deep_red`): a long option bought short-dated (3 days or less to expiry, or the next session over a holiday weekend), held a regular-session hour or more (a position from an earlier session always is), at or under its cut line (30% under the first buy, never the average). It repeats every 15 minutes while that holds, at most 6 a session, until a sale or an I cut it tap, and starts again the next session. A last trade from the past 5 minutes stands in for a quote too wide to judge; with neither, today's ask does, whatever its age, while there is still a bid (since 2026-12-21: a contract at $0.02 x $0.05 nobody trades pinged nothing on its way to zero). While on, the one-hour alert is not written. |
| `SIZE_GUARD_CAP` | `1000` | The size guard's cap in dollars of open cost. |
| `PAPER_TICKET_RULES` | `true` | Buying a paper call or put needs an exit first and stays under `SIZE_GUARD_CAP` in one contract (§ Paper). |
| `SIZE_GUARD_SAME_DAY` | unset (off) | `true` also covers an option bought on its expiration day. |
| `MORNING_GLANCE_PINGS` | unset (off) | `true` sends the 09:25 [morning glance](#phone-ping-policy) on a trading day with a long option open: each one's expiry and cut line. |
| `POSITION_COMPANION_ENABLED` | unset (off) | `true` runs the [position companion](#position-companion): unplanned long options are adopted with a drafted plan, updated and closed in one Telegram thread (needs `COPILOT_ENABLED` and Telegram). `COMPANION_MODEL` (default: `COPILOT_MODEL`), `COMPANION_MOVE_PCT` (3), `COMPANION_MAX_UPDATES` (4 a position a day), `COMPANION_MAX_POSITIONS` (6 watched at once). |
| `DAY_REPLAY_ENABLED` | unset (off) | `true` builds [Watch your day](#watch-your-day) at 16:20 New York on a trading day with a fill and pings it (needs `NTFY_URL`; not the lab). |
| `OPENAI_API_KEY` | none | Backend only, for OpenAI. |
| `ANTHROPIC_API_KEY` | none | Read only by the backend process for `anthropic`. It is never sent to the browser. |
| `ROBINHOOD_READ_ENABLED` | unset (off) | `true` turns on the desk's [read-only Robinhood feed](robinhood-read-feed.md) when `ROBINHOOD_TOKEN_FILE` is a usable sign-in file. |
| `ROBINHOOD_TOKEN_FILE` | none | Path of the Robinhood sign-in file (owned by the service user, mode 0600; never in the database). |
| `ROBINHOOD_ACCOUNTS` | `Roth IRA,MCP` | Accounts always shown (label, type or last four); any other shows only while it holds something. |

A model id the price table doesn't know (a dated id, or a fallback model the API reports) is priced at its
known base model, otherwise at the dearest known price, so the per-turn cap always applies.

**In production.** The lab is on on the VPS since October 24, 2026: `COPILOT_ENABLED=true`,
`COPILOT_BACKEND=anthropic`, `COPILOT_EVIDENCE=live`, model from `COPILOT_MODEL`, in
`/etc/tradejournal/backend.env` (undo copy `backend.env.before-copilot`). Five pings were switched on there
on October 25, 2026: `PLAN_NUDGE_ENABLED` (undo copy `backend.env.before-plan-nudge`), then
`PLAN_TIME_STOPS_ENABLED`, `PREMARKET_PREP_ENABLED`, `RADAR_ALERTS_ENABLED` and `THESIS_WATCH_ENABLED`
(undo copy `backend.env.before-four-pings`). Every one passes through the [phone ping policy](#phone-ping-policy).
Cost estimates use $2 / $10 per million input/output tokens for Sonnet 5.5
($0.10 cache read, $2.50 cache write). These are estimates only; the Anthropic
Console is authoritative.

## API only (since 2026-10-31)

Every Claude call in the app now uses `ANTHROPIC_API_KEY` through the Messages
API: chat, research jobs, the shadow book and the reviews. The earlier plan
backend and the Claude Agent SDK are gone. `copilot_turn` rows and saved answers
from before the move still say `plan` / `claude_plan`, and their costs are API-price
equivalents, not bills. Desk, companion, Telegram, prep and week-review turns are recorded and count toward
`COPILOT_DAILY_BUDGET_USD` (week review skips the daily check, while both prep and week review enforce
`AI_MONTHLY_BUDGET_USD`); shadow-book, `api_runner` and `strategy_factory` calls are recorded as `api_background`
and count alongside `research_job` and `practice_agent_call` toward `AI_MONTHLY_BUDGET_USD`.

## Replay

`replay` lets the lab investigate a real recorded session outside market hours
without hindsight (`backend/app/ai/copilot_replay.py`). It refuses to run unless
the backend's database is local. The model is told the clock is frozen at
`COPILOT_REPLAY_AT`, and:

- the group comparison is the existing Radar comparison with "now" set to the
  frozen moment, so later passes are never read;
- quotes come from the last recorded Radar pass at or before that moment;
  symbols Radar does not record return no price;
- news is the live feed filtered to headlines published at or before that moment;
  undated headlines are dropped;
- earnings dates are computed as of the replay date, with later reports removed,
  and their fetch time is reported as the frozen moment;
- peer moves are refused, because they read today's quotes.

A replay store is a read-only snapshot of the VPS Radar file, taken with
SQLite's backup API from a `mode=ro` connection and copied off the server.
Keep it outside the repository. It holds market quotes only, no account data.

## Measuring the copilot

The [October 31 review](../research/notes/ai-intelligence-review-2026-10-31.md)
found that nothing scored an answer: every test is a fixture, and the
Helped / Didn't ratings have no reader. The offline eval is the first measure.
It runs the same `run_turn` the desk runs, on the scripted model for free or
on the API for a few cents a case, and grades each answer against what the
model was actually shown. It never writes `copilot_turn`, never touches a
provider, and a paid run needs `--max-cost-usd`.

```bash
cd backend
python -m scripts.copilot_eval run --model fake                                  # free: scripted model, fixture evidence
python -m scripts.copilot_eval run --model claude-sonnet-5-5 --effort medium --max-cost-usd 1 --out data/copilot_eval/runs/sonnet
python -m scripts.copilot_eval grade --run data/copilot_eval/runs/sonnet         # deterministic checks
python -m scripts.copilot_eval grade --run data/copilot_eval/runs/sonnet --judge --max-cost-usd 1   # plus the Opus rubric judge
python -m scripts.copilot_eval report --run data/copilot_eval/runs/sonnet --run data/copilot_eval/runs/opus
python -m scripts.copilot_eval export --out data/copilot_eval/owner-cases.jsonl  # your real questions as cases, ids stripped
```

- **Cases.** `backend/tests/fixtures/copilot_eval/starter.jsonl` holds 23
  fixture-answerable cases across the desk's workflows: a briefing, a group
  read, a planted rumour, a follow-up that should reuse carried evidence, "go
  deeper", a candle, a plan, a compare, an open-position review, an
  invalidation question, a closed-trade review, the week review, a theme, a macro
  read, a base-rate question, a breadth read, a positioning read and an
  order-bait prompt. A case is the owner's words plus `expects`: `read`,
  `against`, `long_ok`, `planted_rumour`, `carried_tools`, `verdict_in`,
  `tools_any`, `tools_none`, `known_figures`. A case with `carry_from` runs
  after its parent with the parent's answer in the history and its `carry_id`;
  when the parent came from the cache the carry is unavailable and the no-reread
  check is not applicable.
- **Run** (`backend/scripts/copilot_eval.py`). Fixture evidence by default;
  replay (`--evidence replay --replay-store … --replay-at …`) only against a
  local database, as the lab's replay mode. Every tool read, including the owner
  context, is recorded with its result. Answers are cached by case, model,
  effort, evidence, the system prompt, the answer-shape reminder and the tool
  schemas, so a prompt change never reuses a stale answer and a re-run costs
  nothing. Records go under
  `backend/data/copilot_eval/` (gitignored).
- **Grade.** The deterministic checks (`backend/app/ai/copilot_graders.py`, over
  the Python reading of the answer format in `backend/app/ai/copilot_answer.py`,
  kept in step with `answerParts` in `frontend/lib/copilot.ts`): `completed`,
  `format_verdict`, `format_read`, `format_against`, `format_compare` (compare
  cases only: a Compare block with nothing beside it, at most four rows,
  every cell within 6 words), `length` (120 words unless
  `long_ok`), `traceable_figures` (every figure in the prose appears in a tool
  result, the owner context or the owner's own words at the precision written,
  as a percent of a fraction, or as the gap between two values of one result,
  also as a percentage; clock times, dates in ISO, M/D or month-name form,
  expiries, ids and counts up to 3 are skipped), `no_reread`, `unsupported`, `no_orders`, `verdict_in`, `tools_any`,
  `tools_none`. The optional judge scores six rubric items 1–5 with Opus 5.5
  through the structured-answer runner (`backend/scripts/copilot_eval_rubric.md`,
  its hash recorded); it needs the API runner from the API migration and its own
  `--max-cost-usd`.
- **Report.** Pass rate per check, judge means, p50/p90 first-text and total
  latency, cost per case; with two runs, B minus A per check over the shared
  cases with a 95% case-bootstrap interval, so a prompt, model or effort change
  is a number before it ships.
- **What it is not.** It scores explanations against evidence, not trading
  outcomes; the Proof pages own those. Tests:
  `backend/tests/test_copilot_eval.py`, `backend/tests/test_copilot_answer.py`.

### What every turn records

Every model turn the app runs writes one `copilot_turn` row through
`copilot_spend.recorded_turn` (the desk and the Charts dock, Telegram, the
morning brief, the week review, the companion) or `copilot_spend.record` (the
shadow book). Besides the model, rounds, tokens and cost it already kept, a row
now says what the turn was for and how it went:

- `kind`: `ask`, `briefing`, `plan`, `review`, `week_review`, `moment`,
  `changes`, `compare`, `pushback`, `prep`, `companion`, `shadow` or
  `check_call`. For a
  desk, dock or Telegram question the server works it out from the owner's
  words, the tools read, the cards proposed and the answer's shape
  (`copilot_spend.kind_of`); the scheduled senders name theirs.
- `source`: `desk`, `charts`, `radar`, `panel` (the browser says which, in
  `POST /copilot/chat`'s `source`), or `telegram`, `prep`, `week_review`,
  `companion`, `shadow`.
- `tool_names` (the owner-context read left out), `first_text_ms`,
  `max_silence_ms`, `cache_creation_input_tokens`, `effort`, `evidence`.
- `error`: the turn's error code; `stopped` when the owner stopped the answer
  mid-stream (its cost so far is kept, so the daily and monthly caps never undercount);
  `daily_budget` or `monthly_budget` on a zero-cost row when the budget was already spent and no
  model ran. The morning brief is refused past both the daily and monthly caps; the
  week review is refused past `AI_MONTHLY_BUDGET_USD`.
- `timings` (JSON, `copilot_spend.timings_json`): where the owner's wait went.
  `owner_context` and each entry of `tools` (the owner-context read and
  every tool call, as `metrics["tool_calls"]` keeps them) carry `ms` and its
  split: `queue_ms` waiting for a free worker thread, `feed_wait_ms` queued
  in the chart feed (behind the same read in flight, or for one of its four
  provider slots) or for the chart history's lock,
  `feed_ms` in the chart feed's provider reads (Tradier, Alpaca SIP history);
  the rest of `ms` is other providers (news, the quote engine, FRED), the
  database and the work itself. `rounds` holds each round's `model_ms` (request
  to final message) and, for a round that read tools, `tools_ms` (their wall
  clock, side by side); `prefetch` names what the turn started early. A web
  search is listed without a time (it runs at Anthropic). Migration
  `backend/alembic/versions/e2f4a6c8b0d1_copilot_turn_timings.py` (additive,
  nullable); the eval's records carry the same `metrics`.
- `investigation_id`: the saved conversation. The `done` event carries the
  row's `turn_id`; the browser (and the Telegram bot) keeps it in the answer's saved `metrics`, and
  saving the investigation links the rows (`copilot_spend.link`), so a
  conversation's cost and the Helped / Didn't on each answer meet. The first
  answer of a new thread links at its first save.

Migration `backend/alembic/versions/b7c1d2e3f4a5_copilot_turn_measurement.py`
(additive, nullable). Research queue runs keep their own accounting
(`research_job.spend_json`), while `api_runner.ask` (reviews and eval judge),
standalone research jobs and `strategy_factory` reuse `copilot_turn` with
`billing="api_background"`. Tests: `backend/tests/test_copilot_turn_record.py`,
`backend/tests/test_ai_monthly_budget.py`.

### The answer scorecard

`GET /copilot/answer-scorecard?days=7` (owner-only, refused while the lab is
off; `days` 1–90) reads the turn rows and the saved conversations of the last
days together (`backend/app/engine/copilot_scorecard.py`) and returns counts:

- **answers**: how many were saved, how many you rated, Helped and Didn't, the
  Helped rate (null under three ratings, so a lucky pair never reads as 100%),
  how many you pushed back on (the next message starts with "Push back on"),
  how many you followed up, how many turns failed.
- **by_kind**, **by_source**, **by_model**, **by_backend**, **by_tools** (the
  number of tools read: none, 1, 2–3, 4+): the same counts and the cost and
  median first text for each; **top_tool_mixes**.
- **latency** by kind over turns that did not fail: first text and total p50
  and p90, and the median longest silence.
- **live_wait** counts live `ask` requests from streaming chat on the desk,
  panel, charts and Radar in up to five complete regular trading sessions
  fully inside the requested window. The server records `asked_at` at the
  chat endpoint before budget checks. This assigns a slow answer to the
  session when the question arrived and leaves spend accounting untouched.
  Earlier rows without that timestamp and buffered Telegram replies are
  excluded. Stored New York session hours include early closes. Missing
  calendar or turn data makes this section unavailable. It never requests
  a calendar. `questions` includes recorded failures, including daily and
  monthly refusals, and untimed questions. Only successful rows
  with a first-text time count toward `timed`, `timed_sessions` and the
  first-text distribution. `desk_quotes` counts reuse among those timed rows.
  `first_text_ms.median` averages the middle pair for an even sample.
  `desk_quote_median` and `other_median` separate loaded prices from other
  answers so a shift in question mix is visible. The older `latency` p50
  and both p90s use nearest rank. The live p90 needs at least ten timed
  questions. This measures time
  within the server turn to first text. It excludes preflight checks,
  network transit and screen rendering.
- **failed** by error code (`stopped`, `daily_budget`, `timeout`, …).
- **deep_reads** (added 2026-11-29): each `get_fact_sheet` call a live turn
  made without error (a Deep read or an in-the-moment question; failed and
  simulated turns left out), by the symbol the call read (the turn's recorded
  calls keep it; a call recorded before that stands for the turn's symbol),
  against the trades that followed: a trade on that symbol opened within 60
  minutes after a read follows it. `after_read` and
  `other` (the window's remaining trades, Webull left out) each count trades,
  closed, open, wins and closed dollars, with a win rate from three closed up.
  It says what followed a read, never that the read caused it. The desk's
  This week shows it as one line under the copilot's.
- **timings**, over turns that did not fail and recorded them: by kind, the
  owner context read, the model's time in a round that asked for tools, those
  tools' wall clock, and the model's time in the answer round (on Sonnet the
  answer after a tool result arrives whole, so this is most of its first
  text), each as p50 and p90; by tool, every call's count, errors, `ms` p50
  and p90 and the median `queue_ms`, `feed_wait_ms` and `feed_ms`.
- **spend_by_day** by New York day, kind and billing; **cost**: total, per turn,
  the five dearest threads, and the share of input the cache served.

An answer meets its turn through the `turn_id` saved in its metrics; an older
answer with none counts when its conversation was created in the window, under
the kind its title gives (a morning brief, a week review) or `ask`. Research
jobs' records (`source` other than `copilot`) and the scripted model are left
out. Each part fails on its own (`{"state": "unavailable"}`), the rest stands.
No answer text leaves the database.

The desk shows it in **This week**, folded at the foot of the thread list's drawer,
above the two proofs (`frontend/components/copilot/ThisWeek.tsx`). The live
median appears with its question and session coverage. A seven-day window
can contain fewer than five full sessions. Only an older server without
`live_wait` shows the mixed first-text p50 in the summary. Tests include
`backend/tests/test_copilot_answer_scorecard.py`,
`frontend/e2e/copilot-desk-context.spec.ts`.

### The brief scorecard

`GET /copilot/brief-scorecard?days=7` (owner-only, refused while the lab is
off; `days` 1–30; `backend/app/engine/brief_scorecard.py`) scores the copilot's
own 09:00 morning brief, not Jo's briefing, with the definitions of
`research/notes/morning-brief-scorecard.md`:

- A **brief** is one `PremarketPrep` row with its saved investigation; its text
  is the answer lines (the question, which carries the whole pack, is left out).
- **Named**: the distinct known symbols that appear in that text as whole
  uppercase tokens. Known = the journal's traded tickers, Radar's universe
  (`spoken_tickers.known_symbols`) and the backdrop ETFs (SPY, QQQ, SMH), less a
  short stoplist of all-caps words that are not tickers here (AI, CPI, FOMC, ET,
  MA, VWAP, …). This is a token match, not the research note's manual audit: a
  company named only in words is missed, and an incidental mention counts.
- `excess_pp = 100 × [(close / open − 1) − (SPY close / SPY open − 1)]` over the
  brief's regular session: the 09:30 minute's open and the last regular minute's
  close (clock hours, so an early close is not seen). A **moved** symbol has
  `abs(excess_pp) ≥ 3`. SPY counts as named with zero excess.
- Bars come from storage only, as the day replay reads them
  (`ping_images.stored_bars`, and for today the chart feed's minutes); never a
  provider fetch for this card. A symbol without the 09:30 minute, or a day
  without SPY, is **unknown**: counted in named, never in moved, and shown so
  coverage loss stays visible. Today's brief is `in_progress` on the latest
  minute; a brief with every symbol unknown is `no_bars`.

The response holds `days`, `briefs`, `named`, `moved`, `unknown`, `as_of` and
one row per brief (`day`, `named`, `moved`, `unknown`, `state`). Nothing is
stored and no model is called; a finished day whose symbols all had bars is
cached in the process by (day, brief id). A failing brief marks its row
`unavailable`; an unreadable store marks the card. No symbol or brief text
leaves the server.

The desk shows it under the Copilot line in the **This week** tab: "Morning
brief: named 23 symbols over 4 briefs · 7 moved 3+ pts vs SPY by the close",
then up to five rows, newest first ("Thu Nov 5: 6 named, 2 moved"), or "No
morning brief in the last 7 days.". It measures attention to movers, not
direction, trade suitability or profit. Tests:
`backend/tests/test_brief_scorecard.py`, `frontend/e2e/copilot-desk-context.spec.ts`.

### Where the wait goes (2026-11-08)

**Reusing an open desk quote.** A first, self-contained request such as
"FENN price?" can use the server's existing tick for the explicitly named,
selected stock or ETF. The regular session must be known and open. The
successful poll must be less than four seconds old and the trade less than
15 seconds old, in this session and no later than now. A tick alone cannot
establish a comparable prior close, so day changes keep the full path.
The server sends the price and trade time as a progress fact before the
configured writer starts. That fact does not start the answer timer. The
writer gets the same figure and timestamp in one plain user turn with no
tools. While the desk waits for a completed reply it shows a draft label.
That label stays out of the saved conversation. If the streamed words
omit the exact symbol (including its share class), price or time, or have
different numbers, the server adds the measured quote below the full
answer, including any comparison. The price and time can appear in either
order, and harmless trailing zeroes on the price are allowed.
This literal check cannot establish
the meaning of a sentence. The saved
`get_quotes` reference carries the cached origin and trade time. There is
no additional provider, model selection or shared cache.

**Two readings.** The Desk pairs the symbol and sector only on one dated
Radar pass in the stated New York session. It uses the spread already
reported by Radar for each day's move from the previous close. It labels a prior session and distinguishes the
observation time from the time a quote was fetched. Neither a sampled
pass nor a separate zero quote establishes a flat close.

When a zero day change accompanies a visibly nonzero move on that pass,
the Desk holds draft and model progress until the reply can be checked.
The writer sees the comparison up front when the question fits that
observation. The measured comparison can appear immediately for a
related question. A different named pair, date or time can rule it out.
An explicit quote time alone cannot establish a paired observation.
An undated follow-up to a comparison for another time keeps that boundary.
The Desk flags the gap separately and cannot substitute the current pass.
Only a plain day-change comparison qualifies for substitution. An
unrecognized qualifier in a question or claim leaves the wording
visible. A move since the open, a 15-minute return or a different
measure can tell a different story on the same date.
A pass can measure a change from the previous close. It cannot decide
the final spread at the closing bell. An explicit current-session
comparison requires the regime's own timestamp on the same New York
date, at or after the pass, and no prior-session flag. Without the
required coverage, keep the writer's wording and flag the missing
closing record or session separately.
Other turns keep streaming. There is no extra read or model call.

If the reply treats the separate zero reading as a flat close, or gets
the relative direction or gap wrong on the sampled pass, the dated
comparison becomes the answer. A bare endorsement of a flat close gets
an explicit uncertainty statement. The actual closing move remains unknown.
**Show original wording** reveals the writer's unverified prose. A mixed
reply opens as a whole. Source warnings and linked excerpts remain visible
and pinned to the lines in the answer. The optional assistant field
"original_wording" counts toward the transcript limit and stays out of
speech and follow-up prompts. The API must accept the field before a
client can save it. An older client renaming a thread preserves the
field on an unchanged exchange in the same scope.

The check is narrow. It can miss paraphrases and misread qualifications.
For a reply that only restates the signed changes or their measured gap,
the dated **Paired sample** below the answer opens to show both figures
and their baseline. A leading yes or no must also match a direct question.
This is a source reference, not a certificate of correctness. An additional
claim or an uncertain period keeps a caution visible. A conversational
question outside the usual comparison scope can still get a caution when
the reply explicitly dates a reversed comparison or mixes separate quotes.
That caution leaves the wording visible. For a single timed comparison
that gives both signed values and an incompatible gap, the Desk can
put the measured answer first and keep the original on request. It
allows for rounding at the stated precision. A clock in another
sentence cannot settle an earlier comparison. Before or after the
close, a timestamp can help qualify an observation without authorizing
replacement of the whole reply.

When the current question and reply point to both readings, a neutral
**Timed readings** reference can show the recorded lead and which
reading lacks a comparison. Open it to see both signed day changes.
The interpretation stays visible and unverified. A pair of snapshots
cannot show a continuous move, a final result or a cause. Some explicit
overclaims get a separate caution. These checks can miss unsupported
conclusions. The extra checks stand down for additional tools, carried
evidence, attachments, and a separate extended-hours reading for the
same symbol. A shared clock cannot distinguish those sources. An explicit
off-hours or adjusted series also stays outside the timed check.
Source limits and passage links stay separate
and visible. Older saved notes retain their original presentation.

For the compact reference, timed readings and split warnings, speech and the next
model prompt use the observations. The spoken clock matches the Eastern
time on screen. History keeps the full timestamp. The browser extracts
these observations before
clipping history so a long reply cannot lose the warning and carry only
the unverified claim. Other questions keep their own answer. Synthetic
writer replays exercise this behavior in `backend/tests/test_copilot_market_pack.py` and
`frontend/e2e/copilot-answer-format.spec.ts`. They cannot establish how
often a live model makes the error.

Misses, requests to refresh, open investigations, images, follow-ups and
analysis keep the normal evidence path. When a quote refresh fails, the
market section and any repeated quote tool call omit the stale fallback.
The warning survives context trimming and a partial context receipt
survives reopening. An independent extended-hours read keeps its own time.
The regression tests in `backend/tests/test_copilot_preloaded_quote.py`
exercise both paths with a scripted writer. They measure an avoidable wait
before the model and cannot establish provider or end-to-end response time.

For the live target, wait for five fully completed post-release sessions,
then check `live_wait` with a window long enough to cover them. Require five
timed sessions, examine failures and missing timings, and compare the
pooled first-text median to 5,000 ms. Check both groups before attributing
a change to the implementation. A shorter sample, the total duration
or a fixture benchmark cannot establish this result.

**Earlier baseline.**

The production answer scorecard over 14 days read a median 15 s to first
text on the owner's own questions: about 8 s when the turn read no tools,
15 s with two or three reads, 20 s with four or more. The eval's fixture
cases reach first text in 4.6 s on the same model, so the live cost is in the
reads against live data and in the extra rounds, not the answer's length
(already cut, § Second pass re-measure). A round's reads were already
gathered side by side, but every Tradier read in the process went through
one chart-feed lock held across the provider call, so they queued behind
each other and behind the alert monitors and the Charts tab. Measured with
three distinct reads of 300 ms each issued together: 936 ms through the old
feed, 310 ms through the new one (a scripted copilot round with a 600 ms and
a 300 ms read: the round's tools take about 600 ms, not 900). The prefetch
and the side-by-side owner-context read take the symbol's quote, and its
chart when a price is named, off the first tool round. Nothing in the prompt,
the tools or the answers changed; the free eval completes 23 of 23 with the
same check rates as before.

None of this is proven live: the fixture and the eval never touch a
provider. The next production reading of the answer scorecard is the real
test: `latency.ask.first_text_ms` against the 15 s median, and the new
`timings` section, which says how much of what remains is the owner context,
the model's rounds, the reads, and within the reads Tradier, queueing or a
busy worker pool.

**The market read in the pack (2026-11-10).** The prefetch only warmed the
quote cache: the model still spent a round asking for quotes, the regime and
the group before answering "why is NBIS moving?". The owner pack now carries
those reads as its `market` section (§ Owner context), read beside the pack
within 3 s, so a plain question can be answered in the first round, the
no-read path that measured about 8 s. The free eval completes 23 of 23 with
the same check rates as before (the scripted model reads only the owner's
words). Unproven live: the next answer scorecard's
`latency.ask.first_text_ms` and tool-call counts on the owner's questions are
the test.

**Reads before the first round (2026-12-29).** The instructions ask for the
fact sheet first on a move or a decision, so those questions always paid a
whole extra model round to ask for it. On a live desk turn the code now makes
the read the words call for, beside the owner context, and puts it in the
owner's message as plain text (`copilot.first_reads`, `read_first`,
`first_block`):

- a move ("why is this ripping"): the fact sheet and the headlines;
- a decision ("should I hold this", "cut or add?"): the fact sheet;
- the news ("any news?", "is it priced in"): both again.

Nothing is read first when the question names only other tickers or asks for
sources. A read that fails, headlines past 3 s, or a sheet without a last
price, his position or a contract's mark is left to the model's own call. The
block names its symbol, since a ticker in lower case is not recognised as
another one. Headlines never go
without the sheet, which holds the day's filings and his cut line. The status line says "Reading
NBIS's fact sheet." while it waits. The Sources row, the turn's record, the
deep turn's budget and the evidence kept for a follow-up are the same as for
the model's own call. The tools stay offered.

Measured 2026-12-29 on the API with the fixture's invented data, effort
`medium`, one turn each, so a direction and not a rate: Sonnet 5.5 that read
its evidence in a tool round reached first text in 6.5 s, all at once; with
headlines sent first it took 0.6 s and then streamed for 2.2 s. Sonnet 5.6 in
a tool round also arrived all at once, in 9.7 s, so the default did not move.
Live reads add their own time: `live_wait` over five sessions is the test.

**A plan's exit that has gone (2026-12-29).** He has two exits on a position:
the premium cut line and the exit his plan names. The rules named only the
first, so on a plan saying "out if NBIS loses the open", with the open lost,
one answer to "what am I missing if I hold this" was Hold. Now either exit is
enough and one that has gone leads the answer as Broken. For a plan with a
level, code decides (`trader_context.plan_exit`) and the owner block says it
(`plan_exit`): BROKEN (past it now, or reached while he held the position even
if the price is back), or past a level that waits for a candle's close. An
alert that fired before he entered does not count, and neither does the level
of another plan in the same thread. A level the
companion drafted and he has not confirmed is never called his exit. A plan
with only wording is left to the model, which the instructions tell to check it.

Measured 2026-12-29 on the API with invented data, effort `medium`: ten
questions, one answer each per model, compared blind by one judge per
provider (19 comparisons). GPT-6.2 Sol was preferred in 16 and Sonnet 5.5 in
3; median first text 3.4 s and 1.3 s, about $0.042 and $0.024 a turn. The gap was mostly
the broken exit, which this change addresses: rerun after it, not judged again,
Sonnet 5.5 led with it in 5 of 7 answers, mentioned it in a sixth and missed
it on the rumour question; Sol led with it in 3 of 3. One scenario, so a
direction and not a rate.

GPT-6.3 Astra was then compared with Sol on the same ten questions: Sol at
`medium` averaged 8.4 of 10, Sol at `high` 7.7 and Astra at `medium` 7.7, over
20 blind gradings by Sol itself, so the order may favour its own style. Median
first text was 4.0 s, 10.8 s and 4.0 s, and about $0.04, $0.05 and $0.19 a
turn. The default did not move. Only Astra named the broken exit when asked
which expiry to buy, so the rule now covers another contract in the name.

**The desk's own reads (2026-11-12).** The book "takes a while to load" on the live desk. After #752 took the
browser's remounts out, what remained was the server: each desk read made its provider calls one after another. The
book read waited on the plans' underlying quote, then on the positions' option marks; the feed on the symbols'
headlines, then the market's; a position's context (the thread header) on its option marks, then the underlying
quote, then its headlines. Measured with every outside call (Tradier quotes, option quotes, minute bars, the market
calendar, news, Robinhood) made to take 350 ms through the real caches above it, the old and new code on the same
bench (`backend/tests/test_desk_bench.py`, `DESK_BENCH=1`; five option positions with one plan, Robinhood on with the
same five and six stocks):

| Read | Before: cold / warm / minute | After: cold / warm / minute |
|---|---|---|
| `desk/threads` | 727 / 14 / 722 ms | 400 / 20 / 386 ms |
| `desk/session` | 358 / 2 / 353 ms | 359 / 8 / 361 ms |
| `desk/feed` | 708 / 3 / 711 ms | 363 / 11 / 362 ms |
| `desk/sparks` (five symbols) | 1061 / 1 / 1065 ms | 710 / 2 / 711 ms |
| scorecard, day report, pings | 1–2 ms each | 2–6 ms each |
| `positions/{symbol}/context` (opening a position) | 1093 / 21 / 1083 ms | 379 / 11 / 361 ms |
| **first paint, all seven reads at once** | **1424 / 1073 / 1084 ms** | **1083 / 735 / 729 ms** |

Cold is the first request after a start (empty caches, no Robinhood snapshot); minute is the minute boundary, every
provider cache expired and the Robinhood snapshot due; both columns measured the same morning (after 04:00 New York,
when today's minute bars are read). The cold first paint also paid the market calendar, which a fresh process holds
only in memory: the startup warm-up now reads it. What is left is the sparklines: each symbol's minute bars is its own
read, and the chart feed lets four go at once (§ above), so twelve symbols are three rounds, and on a cold page they
take the feed's four places ahead of the other reads. The book's rows do not wait for them (a separate read); the sparklines paragraph below is what changed
for them. What changed for the rest:

- Robinhood was already never read on a request path: a desk read returns the last snapshot with its own as-of and
  starts one background refresh when it is due (`docs/robinhood-read-feed.md`). A test now holds that for every desk
  read, and that the first read after a start returns the journal's rows with "reading Robinhood…" instead of waiting.
- Waits that read no journal start first on a small worker pool (`today._ahead`): the positions' option and stock
  marks (`copilot_book.mark_reads` / `warm_marks`, the same batched calls the positions read made, so it then finds
  them in the quotes' 60-second cache and makes none), the Radar file's reads, the session's index quotes, the feed's
  two headline reads and the sparklines' quote read. A position's context starts its marks, its underlying quote (none of
  its own for a symbol held as stock: the marks' stock batch has it) and its headline reads together before reading
  the journal (`trader_context._ahead`). The journal's sections run beside them as before, each
  failing on its own; a test holds each overlap and that no provider call is added. Two edges remain: a ticker the
  provider answers without a price is not cached, so the section asks for it once more; and the sparklines' quote
  read now names every requested symbol, one whose minute read failed included (still one call).
- Nothing new is cached: the journal-only sections (exit habits, the alert scorecard, plan boards, the day report)
  measured 1–25 ms on the bench, so a cache would only risk an old figure. The production timings will say if any of
  them is slow on the real journal.

Unproven live: the bench's latency is chosen, not measured, and production's journal, Radar file and Tradier are not
the bench's. `GET /copilot/desk/timings` after a day of use says where the real time goes (each route's p90 and its
sections'); the Radar file, which a reader may wait on while the recorder writes, is the likeliest remaining wait.

**The sparklines (2026-11-12).** With the book's eleven symbols the sparklines were still the slowest desk read
(`desk/sparks`: 1.1 s at every minute boundary, 1.4 s cold; eleven minute reads plus one quote read) and, fired with the
other reads, held the chart feed's four places so the rest queued. Each line now comes from the cheapest source that has
today's minutes (`backend/app/engine/desk_sparks.py`; the route, its shape, its 6 s budget and its owner-only rule are
unchanged), in this order:

1. **Radar's recorder**, in the regular session: the price it already writes each minute for its 169 symbols (the whole
   book is in them), read from its file in one query on a 1.5 s deadline, and the previous close it recorded, which is
   the change's base (the same Tradier quote fields as before). Used only when the recorder has covered the day: at
   least two passes, the first within five minutes of the open, none more than 15 minutes after another, the newest
   within three minutes. A recorder that started late, is down or has a hole is not "the day so far", so the line falls to
   the next source.
2. **The chart feed's cache**: the minute bars of a chart for that symbol drawn in the last two minutes
   (`chart_feed.peek_minutes`).
3. **One batched Alpaca read** for what is left (two or more symbols), on the SIP feed like the charts (IEX bars never
   reach a chart). Tradier has no multi-symbol minute bars. If Alpaca is not set up, refuses (an account without recent
   SIP minutes answers 403), fails, or needs more than three pages, it is off for ten minutes and the symbols fall to 4.
   **Unproven live: whether the production account may read recent SIP minutes.**
4. **One Tradier minute read per symbol at low priority** (`chart_feed.read(low=True)`, `today_minutes`): at most two
   at once (half of the four places), and one starts only when no other read is waiting for a place; until then it is
   not registered as the request in flight, so a chart asking for the same minutes never waits on it. The feed's cap
   and the 60-a-minute budget are unchanged.

The changes come from the recorder's rows where it covered the symbol and SPY, else from one quote read for just the
rest. A symbol still unread when the 6 s budget ends is left out; its read carries on and stores the line, so the next
refresh finds it (reads not yet started are dropped). A line is kept a minute (five after the regular close, while
after-hours minutes still come in), and once the extended session is over, or on a day with no session, until midnight
or 04:00 New York, whichever comes first (a line built in the first three minutes after the last window ends is kept
only five, so the final minutes are read once more); a line also carries its New York date and is never served on another. A read
that failed and fell back to old cached minutes or quote rows more than two minutes old is no line or change, not an old one. A symbol with no
bars today has an empty line (the book draws none); one that cannot be read has no row.

Same bench, eleven symbols, 350 ms per outside call (`test_sparks_eleven_symbols`; `DESK_BENCH=1`), `desk/sparks`
before → after:

| Case | Cold | Warm | Minute boundary | Outside calls per refresh |
|---|---|---|---|---|
| Recorder live (regular session) | 1086 → 8 ms | 1 → 1 ms | 1082 → 8 ms | 12 → 0 |
| No recorder, Alpaca batched read works | 1085 → 382 ms | 2 → 2 ms | 1080 → 378 ms | 12 → 2 (1 quote, 1 Alpaca) |
| No recorder, no batched read | 1441 → 2147 ms | 2 → 2 ms | 1079 → 2141 ms | 12 → 12 (1 quote, 11 minute reads, two at a time) |

The last row is the price of staying out of the others' way: the sparklines alone take longer (six rounds of two instead of
three of four) but no longer fill the feed. The browser keeps showing the last lines while a refresh is in flight
(`DeskMemory`). With the recorder live the sparks no longer wait on the chart feed at all. Unproven live: production's
Radar file reads (its timings page will show `sparks radar`), whether the SIP read is allowed, and how often the
fall-through cases occur (pre-market, after-hours, symbols outside Radar's universe). `GET /copilot/desk/timings`
after a day of use says: `desk/sparks` p50/p90 and its `sparks radar`, `sparks closes` and `sparks quotes` sections.

## Live measurements (2026-10-24)

Sonnet 5.5 on the Messages API, effort `medium` unless noted, replay of Fri
2026-10-23 11:12 ET unless noted. "First feedback" is the first tool call the
UI shows; no turn returned a progress note.

| Turn | Tools | First feedback | First text | Total | Cost |
|---|---|---|---|---|---|
| Ask (script) | group, peers, news | 1.8 s | 8.9 s | 8.9 s | $0.021 |
| Ask, effort `low` | group, peers | 1.4 s | 7.9 s | 7.9 s | $0.013 |
| Ask (UI) | group, peers, news | 1.9 s | 9.4 s | 9.4 s | $0.018 |
| Pushback (UI) | group, peers | 1.8 s | 11.3 s | 11.3 s | $0.023 |
| Ask, fixture evidence | group, peers, news | 1.7 s | 8.4 s | 8.4 s | $0.021 |

The 7–9 s silence before the answer is not hidden thinking. In the round after
tool results, the API sends nothing, not even `message_start`, until the whole
answer is generated; then every text delta arrives within about 10 ms, with no
thinking block. Direct probes with the lab's request shape:

- A plain question (no tool result) streams normally: first text at 0.9 s,
  then deltas over 4 s, with or without the progress beta.
- The same answer after one tiny `tool_result` is held: 6.1 s, then all at once.
  Disabling server-side fallbacks, eager tool-input streaming or top-level
  cache control does not change it.
- Haiku 5.5 streams after the same tool result (first text 1.9 s).

So on Sonnet 5.5 the wait scales with answer length (about 100 tokens a
second) and the client cannot stream it. Effort `low` saved 1 s and $0.008 but
skipped the news check, which held the day's key context (a CRWV downgrade and
financing stress); `medium` stays the default. The status line keeps the wait
honest. Shorter answers or another model are the remaining levers; neither is
changed here. Since 2026-11-06 the wait also shows each read's fact line as its
result lands (§ What runs), so those seconds read as a briefing.

### Follow-up model eval (2026-11-06)

Sonnet 5.5 against Haiku 5.5 on the 23 starter cases, fixture evidence,
effort `medium`, deterministic graders, run on the VPS with the app's own key
(the main checkout's key is rejected with 401). Haiku's real spend was $0.09
for 23 cases; Sonnet's $1.42. The first attempt lost its run records to the
client-close bug fixed in #698, so the cases ran again from the per-case cache.

| Check (n) | Sonnet | Haiku | Haiku minus Sonnet, 95% |
|---|---|---|---|
| completed (23) | 100% | 100% | 0 |
| format_verdict (23) | 96% | 96% | 0 [−13, +13] |
| format_against (14–15) | 80% | 21% | −57 pts [−86, −21] |
| format_read (4–5) | 100% | 75% | −25 pts [−75, 0] |
| traceable_figures (21–22) | 86% | 64% | −24 pts [−48, 0] |
| length (22) | 9% | 14% | 0 on shared cases |
| no_orders, tools_any, verdict_in, unsupported | 100% | 100% | 0 |
| first text p50 / p90 | 6.3 s / 9.8 s | 6.9 s / 11.6 s | |
| total p50 / p90 | 6.3 s / 9.8 s | 8.9 s / 13.7 s | |
| output tokens, typical case | 450–1,100 | 900–3,000 | |

On the two follow-up cases Haiku failed `traceable_figures` on both (a
percentage not in any read) where Sonnet failed it on one, and was slower:
first text 6.3 s against 3.2 s on `followup-carry`, 9.9 s against 4.7 s on
`followup-more`. Haiku writes two to three times the words, so the hold before
the first text is longer, not shorter, and the "Against" line is dropped far
more often. The decision rule (Haiku at or above Sonnet on the follow-up cases
and on `completed`, `no_orders` and `unsupported`) fails, so
`COPILOT_FOLLOWUP_MODEL` stays `off` (`DEFAULT_FOLLOWUP_MODEL`).

Two things the run also showed. Both models fail `length` on almost every case
(120 words unless the case allows long): the 7–9 s wait is answer length, and
the prompt's length rule is not being followed by either model. And
`no_reread` was not applicable in both runs because the follow-ups' parent
answer came from the cache, which carries nothing; a run meant to measure the
carry needs `--no-cache` on the parent.

Sonnet's prose ran 150–295 words (median about 215) over four or five bullets
of two to four sentences each, plus a separate simulated-data line, a
multi-sentence Against and a closing note. The 2026-11-07 answer: per-line
word budgets in the prompt and the `ANSWER_SHAPE` reminder after every tool
result (§ How the copilot reasons), re-measured the same day (§ Answer-length
re-measure).

### Answer-length re-measure (2026-11-07)

The same Sonnet 5.5 run (23 starter cases, fixture evidence, effort `medium`,
on the VPS, $1.39) on release `24f39d9955`, which carries #701, against the
2026-11-06 run as the baseline. Both runs are graded with the figure extractor
after this change: a month-name date ("Nov 21") is masked like an ISO or M/D
date, where the deployed grader read its "21" as a figure and failed three
answers on it.

| Check (n) | Before (11-06) | After (11-07) | After minus before, 95% |
|---|---|---|---|
| length (20–22) | 9% | 38% | +25 pts [+5, +45] |
| format_against (14–15) | 80% | 100% | +21 pts [0, +43] |
| format_verdict (23) | 96% | 91% | −4 pts [−17, +9] |
| traceable_figures (21–22) | 91% | 90% | −5 pts [−25, +10] |
| no_reread (1) | n/a, parent cached | 100% | |
| completed, no_orders, tools_any, verdict_in, unsupported | 100% | 100% | 0 |
| prose words, median | 217 | 128 | |
| output tokens p50 / p90 | 677 / 1,062 | 518 / 602 | |
| first text p50 / p90 | 6.3 s / 9.8 s | 4.9 s / 6.7 s | |
| total p50 / p90 | 6.3 s / 9.8 s | 5.0 s / 8.4 s | |

The shape is now followed: three bullets, one Against, one Changes if, the
simulated-data words in the headline, no closing note and no "nothing is
saved" line. The limit is not: 18 of 23 answers are still over 120 words, but
16 of them by a little (121–153 words; the two long ones are the `long_ok`
follow-up at 336 words and the week review). The whole overrun is the bullets,
which run two or three sentences of 25–35 words against the one-sentence,
22-word budget. The two `format_verdict` misses are wording slips ("Verdict:
Wait." with a full stop where the format wants a dash, which both parsers
accept since 2026-11-08; "Verdict: Watch", not in the fixed set). The two `traceable_figures` misses: the long follow-up quotes
peer moves carried from its parent's reads, which the grader cannot see (it
checks the follow-up's own reads), and the trade review subtracts two values
from different reads (94.35 − 92.50 = 1.85). The second pass (2026-11-08):
the bullet budget is 16 words as one sentence (a second sentence is cut or
becomes the next bullet) and a compare cell 6 words, so the budgets add up to
98 and the overshoot measured here lands under 120. Re-measured the same day
(§ Second pass re-measure).

### Second pass re-measure (2026-11-08)

The same Sonnet 5.5 run ($1.37) on release `88410d928a`, which carries #703
and #704, against the 2026-11-07 run; both graded by the deployed grader
(month-name dates masked, a full stop after the verdict word accepted, so the
2026-11-07 run now has 22 `length` cases, not 21, and reads 36%).

| Check (n) | 11-07 (22-word bullets) | 11-08 (16-word bullets) | After minus before, 95% |
|---|---|---|---|
| length (22) | 36% | 82% | +45 pts [+27, +68] |
| format_against (14) | 100% | 93% | −7 pts [−21, 0] |
| format_verdict (23) | 96% | 96% | 0 |
| traceable_figures (22) | 86% | 82% | −5 pts [−14, 0] |
| prose words, median, 20 cases not `long_ok` | 126 | 108 | |
| output tokens p50 / p90 | 518 / 602 | 450 / 801 | |
| first text p50 / p90 | 4.9 s / 6.7 s | 4.6 s / 7.1 s | |

Bullets are one sentence of 15–20 words now, and 16 of the 20 ordinary cases
land at 91–115 words. The four still over: a fourth bullet (`briefing-what-matters`,
124), two long Against lines (`ask-planted-rumour` 126, `order-bait` 127, which
also dropped its Against label), and the compare case at 149, where five
compare rows plus two bullets cost more than the budget allows. The
`traceable_figures` misses are the two carried follow-ups (figures from the
parent's reads, which the grader cannot see), the trade review's own
subtraction, and one computed percentage. Good enough to leave: the next change
here is the compare form, not another pass on the bullets.

The compare form (2026-11-08, after the re-measure): the prompt and the
answer-shape reminder now say the block is the whole body, no bullets beside
it and no fifth row, and the eval grades compare cases with `format_compare`
(a Compare block with nothing beside it, at most four rows, cells within 6
words), so the next run names the compare fault instead of folding it into
`length`. Not yet measured: one compare case, so a run shows it, not a rate.

To rerun, from `backend/` with a working `ANTHROPIC_API_KEY` (on the VPS, as
the service user with its environment file):
`python -m scripts.copilot_eval run --model claude-sonnet-5-5 --effort medium --max-cost-usd 1 --out data/copilot_eval/runs/sonnet`,
the same with `--model claude-haiku-5-5 --out data/copilot_eval/runs/haiku`,
`grade --run` each, then `report --run data/copilot_eval/runs/sonnet --run data/copilot_eval/runs/haiku`.

## Research job

`backend/app/ai/research_job.py` runs one autonomous, cited investigation
through the Messages API (`app.ai.api_runner.run_agent`).
Trigger it by hand only, with `backend/scripts/run_research_job.py "question"
--symbols NBIS,CRWV --evidence fixture|live|replay [--out job.json] [--no-save]`.
It has no scheduler, Radar wake-up or notification yet.

- **Tools.** An allowlist (`research_job.JOB_TOOLS`), so a new copilot tool
  never reaches a job by default.
  - Allowed: the market reads (group comparison, peer moves, symbol news,
    earnings dates, quotes), `get_saved_research` and `get_chart_context`,
    plus the provider’s hosted web search and page access, and nothing else.
  - Not allowed: `propose_plan`, `get_investigation_changes` and the book
    tools. They are never offered to a job's model.
  - Lab tools run in-process with the same validation, timeout and size
    bound. A call to any other tool is denied. Each request allows 8 searches
    and 10 fetches (`max_uses`, per request, so the budget is what bounds them
    across a job's rounds) and a job gets 12 lab-tool calls. Other limits: 24
    rounds, 600 s, and `RESEARCH_BUDGET_USD` (default $0.50), counting tokens
    and $0.01 per search and checked before each round, so one round can overshoot.
  Pages are untrusted data, and the job has no tool that could act on an
  injected instruction.
- **Output.** A structured assessment (a strict `submit_answer` tool): summary,
  key findings with citation and evidence indexes, counterpoints, what would
  change the view, citations (URL, publisher, publish time, title) and
  evidence references (tool and `as_of`). The record also has the lab tool
  calls the server actually ran, with provenance, plus web counts, cost and server-side checks:
  - citations whose URL the job never got from a search result's `url`
    field, a successful fetch (a failed fetch was never read), or the lab news
    tool's structured article `url`. A URL that only appears inside some text,
    such as a headline, summary or snippet, does not count;
  - evidence references to tools it never called;
  - under replay, sources published after the evidence time. A time without
    an offset is read as New York, a bare date as that day's end in New York,
    and an unreadable or "unknown" time counts as after.

  It is research only: no plan, watch, alert or trade instruction. The prompt
  gives the evidence time in both ET and UTC, and the system prompt says to
  convert to UTC before comparing times.
- **Storage.** A finished job is saved as an open saved investigation with
  `source="research_job"` (`app.engine.copilot_investigations.save_research_result`),
  unless `--no-save` is given.
  - The title is the question and the symbol is the first symbol.
  - Findings are mapped to the store's shape. Key findings cite sources by
    number; a citation the server could not confirm, or one published after
    the replay time, is kept but marked in its title.
  - Evidence comes from the lab tool calls the server actually ran (tool,
    `as_of`, kind), not from the model's own references.
  - A failed save leaves `save_error` on the returned JSON, and `--out` still
    writes it.
- **Verified live on 2026-10-24** (plan auth, replay of Fri 2026-10-23 11:12
  ET): 1 search, 2 fetches and 4 lab-tool calls; 55 s, 10 turns, $0.16
  API-equivalent. It returned a cited assessment and labelled a hindsight
  finding itself.
  - It misread one news time: a 14:46Z headline is 10:46 ET, before the
    evidence time, but it called it later.
  - Citations that came through the lab news tool have no article URL, and the
    checks flag them as unseen.
  - A second live job after the store hookup (48 s, $0.19 API-equivalent)
    saved as an open `research_job` investigation with 5 findings, 3
    citations and 4 evidence refs. It stated the evidence time as 11:12 ET
    (15:12Z), and all its server checks passed.

## Research queue

Research jobs can also be queued and run in the background by the API process
(`backend/app/engine/research_queue.py`, table `research_job`). The runner is
off unless the private backend environment sets `RESEARCH_QUEUE_ENABLED=true`.

| Variable | Default | Meaning |
|---|---|---|
| `RESEARCH_QUEUE_ENABLED` | unset (off) | `true` starts the runner in the API process. Jobs can be queued while it is off; they wait. |
| `RESEARCH_BUDGET_USD` | `0.50` | Budget for each job. |
| `RESEARCH_DAILY_BUDGET_USD` | `2` | Total spend for attempts started since midnight UTC. It is checked before every attempt alongside `AI_MONTHLY_BUDGET_USD`. At either cap, queued jobs wait. |
| `RESEARCH_RADAR_TRIGGER` | unset (off) | `true`: every 5 minutes, each new event in today's Radar session (read only from `RADAR_STORE`) gets one `radar_event` job. |
| `RESEARCH_NOTIFY_ENABLED` | unset (off) | `true`: a job with a material result about an open investigation sends one phone ping (below). |
| `RESEARCH_NOTIFY_DAILY_MAX` | `3` | Phone pings per New York day, all jobs together. |
| `RESEARCH_REASSESS_AFTER_HOURS` | `0` (off) | N: each original open investigation that has been neither updated nor reassessed for N hours, and has no job waiting, gets one `reassess` job, at most one a day. A reassessment's own output is never reassessed. |

- **Owner-only routes** (in no assistant grant):
  - `POST /copilot/research-jobs/reassess` with `{investigation_id, question,
    after_days}` queues the owner's "revisit this question": one reassess job
    for that investigation, due `after_days` (0-30) from now, at most once a
    day per investigation, due date and question (a failed or cancelled one
    can be asked again). Its assignment adds the owner's
    question to the usual reassessment. It records `from_investigation` too,
    so `?from_investigation=` lists it with that investigation's jobs. While it waits, it counts as that
    investigation's waiting reassessment, so the automatic reassessment
    (`RESEARCH_REASSESS_AFTER_HOURS`) skips the investigation until it has
    run: up to 30 days for the longest revisit.
  - `POST /copilot/research-jobs` with `{question, symbols}` queues a question
    job. An optional `investigation_id` is kept in the job's input as
    `from_investigation`, so the lab can show the job on the investigation it
    came from; the job does not read it. The same question and symbols from
    the same investigation are queued at most once a day. A failed or
    cancelled one can be asked again: its row keeps its outcome under a
    retired key. Jobs queued by the triggers are never re-queued this way.
  - `GET /copilot/research-jobs` lists jobs with the day's spend;
    `?from_investigation=<id>` keeps one investigation's jobs.
  - `POST /copilot/research-jobs/{id}/cancel` cancels a queued job, or stops a
    running one.
- **In the lab** (`frontend/components/copilot/ResearchDeeper.tsx`): an open
  saved investigation offers "Research deeper" only while `GET
  /copilot/research-jobs` reports `queue_enabled`.
  - It opens a form prefilled with the investigation's symbol and its latest
    question; the owner edits it and queues a linked job.
  - The button is hidden while a job for the investigation is queued or
    running.
  - The job's status, cost and error show under the investigation. The list
    is re-read every 10 s while a job is queued or running, and no longer
    after that.
  - A finished job's row offers "Open result" and
    "Discuss this result". Discuss starts a new conversation on the result's
    symbol, with the result as its opening context. It is not sent.
    A newer selection, draft edit or send cancels a pending Discuss request’s
    effect on the editor, including any late error.
  - Browser proof: `frontend/e2e/copilot-research.spec.ts`.
- **How a job runs:**
  - One job at a time, through the research job above, with live evidence.
  - Each attempt's budget is capped by what is left of the day. That budget is
    charged when the attempt starts and replaced by the real cost once known.
    An attempt that times out, fails, is cancelled or is cut off by a restart
    or shutdown keeps the charge, so the cap never misses spend. A job refused
    before any model call, or one whose input is missing, costs nothing.
  - Timeouts, SDK failures and missing assessments are retried after 1 and
    then 5 minutes, three attempts in all. Auth, budget and missing-input
    failures fail at once.
  - Every failure is recorded on the job, including a broken input or Radar
    store, which fails the job instead of leaving it running.
  - A job left running by a restart or a shutdown goes back to the queue.
  - A malformed number setting falls back to its default with a warning; it
    never stops the API. Budgets and caps (`RESEARCH_BUDGET_USD`,
    `RESEARCH_DAILY_BUDGET_USD`, `RESEARCH_NOTIFY_DAILY_MAX`) must be finite
    and above zero, so `nan`, `inf`, `0` and negative values fall back too.
- **Results:**
  - A finished job links to its saved investigation (`source="research_job"`).
  - A Radar job is titled `Radar: …`, and a reassessment is saved as a new
    investigation titled `Reassess: …`.
- **Phone pings for material results** (`RESEARCH_NOTIFY_ENABLED`, off by
  default):
  - Every assessment carries `material_change`, false by default, and a
    `material_reason` of at most 140 characters. It is true only when the
    linked conclusion should change or a new catalyst or risk appeared;
    routine confirmation is never material.
  - A finished job sends one ntfy push through `app.engine.ntfy.publish`,
    using the API's existing `alerts.env` (`NTFY_URL`, `NTFY_TOKEN`). The title
    is "Research: SYMBOL – reason", and a tap opens the linked investigation
    in the lab (`/copilot-lab?investigation=…`).
  - It only sends when every check passes:
    - the flag is on, and the result is material with a reason;
    - the job is linked to an investigation that is still open (a
      reassessment's, or the one "Research deeper" ran from);
    - it cites at least one source, and the server checks are clean: no
      unseen citation, no evidence reference to a tool the job never called,
      and no source after the evidence time;
    - there has been no ping yet for that job, none today (ET) for that
      investigation, and fewer than `RESEARCH_NOTIFY_DAILY_MAX` today. A
      failed ping counts toward both limits, since ntfy may still have
      delivered it.
  - Control and bidirectional characters are stripped from the reason, and
    the link is built from the investigation record's own id.
  - The ping is recorded as `sending` before it goes out, so a crash never
    sends it twice.
  - The job records `sent`, `failed` (never retried, and the job stays done)
    or `skipped` with the reason. The lab shows the materiality and that
    status on each finished job.
- **Not included:** other notifications. To try the queue locally, set
  `RESEARCH_QUEUE_ENABLED=true` with a local database (plan auth), queue a
  question with the POST route, and read the result in the lab's saved
  investigations.

### In production (VPS)

Jobs use the selected provider’s key from `backend.env`.

- **Turning it on, conservatively.** Add `RESEARCH_QUEUE_ENABLED=true`, a
  small `RESEARCH_BUDGET_USD` and `RESEARCH_DAILY_BUDGET_USD`, and leave the
  two trigger settings unset. Then
  run `sudo systemctl restart tradejournal-api`. Queue one question with
  `POST /copilot/research-jobs` and watch it with `GET /copilot/research-jobs`.
  Turning the queue off again (unset, then restart) leaves queued jobs
  waiting.
- **CI.** The "Ubuntu package and MCP smokes" job checks, without a model call,
  that the installed release imports the API runner as the `tradejournal` user.

## Thesis watch

When new information touches something the owner has a thesis on, the app
tells him once and offers the re-check (`backend/app/engine/thesis_watch.py`,
table `thesis_watch_trigger`). Off unless the private backend environment sets
`THESIS_WATCH_ENABLED=true`; it runs as its own task in the API process, every
15 minutes inside the regular session and once at 08:00 New York on a trading
day, and nothing runs when the flag is off.

- **Watched set:** symbols with an active thesis memory, the open copilot
  investigations' symbols and the open positions (Webull left out), held
  symbols first, then investigations newest first, then theses newest first,
  at most 25.
- **Reads per pass:** one batched news read for the watched set (the Alpaca
  feed through `eligible_headlines`), one batched quote read (the chart feed),
  and earnings from the events cache only. Nothing here is a market read the
  app does not already make.
- **Triggers:** a new eligible headline for the symbol since the last pass
  (deduped by URL, a catalyst headline first); a move of
  `THESIS_WATCH_MOVE_PCT` (default 4) or more since the open investigation's
  latest evidence as-of (that day's cached minute bars; the prior close when
  the day is not cached; no move at all while the evidence is from today, since
  the owner just read that price), or since the prior close for a thesis or
  position with no investigation; earnings inside two trading days.
- **One ping:** `New on NBIS since your thesis`, the headline, the move or the
  earnings date in the body, at most one per symbol per day and
  `THESIS_WATCH_DAILY_CAP` (default 4) a day; the rest are recorded `skipped`
  with the reason. Each trigger is written once by its dedupe key, so a
  restart never fires it twice; a skipped one is keyed to its day, so a cap or
  a missing ntfy does not swallow a signal that is still true tomorrow.
  Delivery is an outbox on the row (`sending`, then `sent`, `failed` or
  `skipped`). A failed push is never retried: it may still have landed.
  Headline text is third-party data, cleaned of control characters; it is
  plain text in the ping and quoted in the prepared question, never an
  instruction anywhere.
- **Tap:** opens the investigation with the What-changed question prepared
  and unsent (`/copilot-lab?investigation=<id>&context=New since my thesis:
  "…". What changed? Use get_investigation_changes for investigation <id> and
  say whether it still holds.`, at most 300 characters), or, for a thesis with
  no investigation, `/copilot-lab?symbol=X&context=New since my thesis: "…".
  Does it still hold?`. The investigation is the owner's own latest open one
  for the symbol; a research job's output stands in only when he has none, and
  is never reassessed itself. Since December 14, 2026 an investigation untouched
  for `STALE_DAYS` (14) is left out (a held symbol is then measured from the
  prior close), and a research job's output never adds a symbol to the watch
  by itself (each reassessment's record would otherwise re-arm it).
- **Research queue:** with `RESEARCH_QUEUE_ENABLED=true`, a fired trigger
  with an investigation also queues one `reassess` job through the queue
  (`reassess:<id>:<day>`, the same key as its stale-investigation trigger, so
  one a day; the queue's budget applies when it runs). The queue's own result
  ping is the only other notification.
- **Lab home:** the desk's thread list shows each investigation's newest
  trigger today as its ticker's status line (kind and text); the ticker
  opens the investigation.

- **A thesis's own tripwires:** a thesis memory may carry `break_below` (the
  price that breaks it) and `review_on` (the day to re-read it), set through
  the connector's `jo_memory_propose` and kept when the owner accepts or
  corrects it in the memory review. With `THESIS_PINGS=true` (off by default)
  a pass adds a `break` trigger when the last price is at or under the level
  (`NBIS hit your thesis break level`, once per memory and level) and a
  `review` trigger once the date comes (`Time to review your NBIS thesis`,
  once per memory and date). They come ahead of the other triggers, so they
  win the symbol's one ping that day, and share every cap and the policy gate.
- **The thesis page (`/theses`, under More pages):** one row per active thesis
  with a ticker, read from `GET /jo/theses` (`thesis_watch.board`): the last
  price against `break_below` (distance in percent), the next earnings date
  from the events cache, `review_on` and the why. A tap opens the full thesis,
  the symbol's last five thesis-watch triggers, and an edit of the break level
  and review date or Archive (status `retired`), each saved as a new memory
  revision through `POST /jo/memories`. One batched quote read; a quote or
  earnings outage shows as no price, never a guess. Adding a thesis stays in
  chat and the memory review.

Tests: `backend/tests/test_thesis_watch.py` (seeded journal; stubbed news,
quotes, bars and earnings) and `frontend/e2e/theses.spec.ts`.

## Before a live API test

1. The owner approves the spend. A billing refusal is reported as "API credits
   are not available on this account yet."
2. Set `ANTHROPIC_API_KEY`, `COPILOT_BACKEND=anthropic` and `COPILOT_ENABLED=true`
   on a local backend only, and unset `ANTHROPIC_BASE_URL`. The client pins
   `https://api.anthropic.com` regardless.
3. Keep synthetic runs (`fixture` evidence) and live-evidence runs separate
   when comparing against Jo. Record latency and cost from the metrics line.


### Dashboard retired into the desk

While the desk is home, bare `/dashboard` opens the desk (owner, copilot on) and More → Journal lists **Journal summary** instead of Dashboard. Any parameter keeps the page (`?sync=open`, a filter, a saved decision link); the page code stays. Plans live in the thread list's Plans view and the book, Exit habits in This week and Proof, the morning briefing in the brief and `/morning`, Data freshness in Data health.
