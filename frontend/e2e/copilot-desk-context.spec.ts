import { expect, test, type Page } from "@playwright/test";
import { openDeskThreads } from "./desk-fixtures";

// The cockpit's centre: the Chart of the open thread's ticker (or the market), its timeframes, and its Timeline folded
// under it; and This week, folded at the foot of the thread list's drawer. Every lab route is stubbed in the browser, so
// no model runs and nothing reaches the e2e backend; the centre only reads.
const ON = {
  enabled: true, backend: "fake", evidence: "fixture", model: "fake-scripted", effort: "medium", fallbacks: false, key_configured: false,
  plan_configured: false, tools: [], capabilities: { copilot_alerts: true },
  limits: { max_rounds: 4, max_tool_calls: 8, tool_timeout_s: 10, turn_timeout_s: 120, turn_budget_usd: 0.25 },
};
const INV = "33333333-3333-4333-8333-333333333333";
const record = {
  id: INV, source: "copilot", title: "Is the NBIS reclaim real?", symbol: "NBIS", status: "open", conclusion: null, revision: 1,
  message_count: 2, has_findings: false, created_at: "2026-10-27T14:00:00Z", updated_at: "2026-10-27T14:00:00Z",
  transcript: [{ role: "user", content: "Is the NBIS reclaim real?" }, { role: "assistant", content: "It held the open; the group leads." }],
  evidence: [], findings: null,
};
const now = Math.floor(Date.now() / 1000);
const STEP = { "2m": 120, "15m": 900, "1D": 86400 } as const;
/** The desk's chart read (tests/test_copilot_desk_context.py builds it): 60 candles ending now, the plan's lines, a fill,
 * a ping and a Radar hit on candles shown, and a time stop ahead. ``plan`` false: a symbol with no plan. */
function chartRead(timeframe: keyof typeof STEP, symbol = "NBIS", plan = true) {
  const step = STEP[timeframe];
  const last = now - (now % step);
  const bars = Array.from({ length: 60 }, (_, i) => {
    const open = 94 + Math.sin(i / 5);
    return { time: last - (59 - i) * step, open, high: open + 0.4, low: open - 0.4, close: open + (i % 3 === 0 ? -0.2 : 0.2), volume: 1000 + i, extended: timeframe === "2m" && i < 5 };
  });
  return {
    symbol, timeframe, step, as_of: now, live: false, state: "ok", reason: null, bars,
    levels: plan ? [{ role: "entry", price: 95.9, label: "Entry 95.90" }, { role: "invalidation", price: 92.3, label: "Invalidation 92.30" }] : [],
    marks: [
      { kind: "fill", at: bars[20].time + 10, price: 94.4, side: "buy", text: `Bought 2 ${symbol} 11/20/26 100C · ${symbol} at 94.40` },
      { kind: "paper", at: bars[30].time + 5, price: 94.1, side: "buy", text: `Paper: Bought 1 × ${symbol} $100 Call 11/20/26 at 3.40 · ${symbol} 94.10` },
      { kind: "ping", at: bars[40].time + 30, price: null, side: null, text: `Give-back ping · ${symbol}` },
      { kind: "radar", at: bars[50].time, price: null, side: null, text: `Radar · ${symbol} volume burst` },
    ],
    time_stop: plan ? { at: last + 10 * step, text: "out by 15:30" } : null,
  };
}
const NO_BARS = { symbol: "NBIS", timeframe: "2m", step: 120, as_of: now, live: false, state: "unavailable", reason: "No NBIS minute bars for today yet.",
  bars: [], levels: [], marks: [], time_stop: null };
// Monday October 26, 2026 09:45 and Tuesday 10:31 in New York (EDT, UTC-4).
const MON_0945 = Date.UTC(2026, 9, 26, 13, 45) / 1000;
const TUE_1031 = Date.UTC(2026, 9, 27, 14, 31) / 1000;
const TIMELINE = {
  state: "ok", symbol: "NBIS", count: 4, unavailable: [], recent_days: 7, rows: [
    { kind: "decision", at: now - 60, text: "Decision", detail: "Holding: the group is still bid." },
    { kind: "ping", at: now - 600, text: "Ping held back · give-back", detail: "NBIS 100C gave back half" },
    { kind: "alert", at: now - 3600, text: "Entry hit", detail: "at 95.92 · pinged" },
    { kind: "thesis", at: now - 3 * 86400, text: "News · thesis watch", detail: "NBIS signs a data-centre lease" },
  ],
};
const HISTORY = {
  state: "ok", symbol: "NBIS", level: 92.3, side: "below", entry: 95.9, entry_from: "planned", distance_pct: -3.75, trades: 31, crossed: 12,
  won: 3, not_won: 9, recovered: 5, median_from_cross_pct: -18, small: false, window_days: 180, simulated: false,
  sentence: "12 of 31 past NBIS calls crossed a level 3.8% below entry while held: 3 won, 9 did not. 5 recovered to breakeven; median -18% from the cross.",
  note: "Evidence to weigh, not a rule.",
};

// The proof reads as the backend writes them; the pane shows their labels and samples, never recomputes them.
const EXIT_HABITS = { go_live: "2026-10-21", window: 20, since_go_live: 12, recent_trades: 12, baseline_trades: 40, habits: [], alerts: [],
  alerts_total: 14, responses: {}, feedback: { total: 14, responded: 9, unanswered: 5, counts: {} },
  verdict: { verdict: "not_helping", reason: "Give-back rate went up.", rule: "Each habit's rate falls.", sample: 12 } };
const RADAR_PROOF = { state: "ok", reason: null, rule_version: "rv1", sessions: 4, events: 30,
  setups: [{ kind: "dip_turn", direction: "up", cards: 6, with_contract: 5, planned: 2, paper_closed: 4, paper_green: 3, paper_pnl: 210, unresolved: 1 },
    { kind: "gap_reversal", direction: "down", cards: 1, with_contract: 1, planned: 0, paper_closed: 0, paper_green: 0, paper_pnl: 0, unresolved: 0 }],
  verdict: { verdict: "not_enough_data", reason: "Needs 20 rated.", rule: "60% useful and ahead.", rated: 6, timed: 4, useful_share: 0.5, ahead_share: null } };

type Desk = { chart?: "ok" | object; timeline?: object; history?: object };

async function lab(page: Page, desk: Desk = {}) {
  const reads: string[] = [];
  const timeframes: (string | null)[] = [];
  await page.route("**/copilot/status", (route) => route.fulfill({ json: ON }));
  await page.route("**/copilot/investigations?*", (route) => route.fulfill({ json: { investigations: [] } }));
  await page.route(`**/copilot/investigations/${INV}`, (route) => route.fulfill({ json: record }));
  await page.route("**/copilot/chat", (route) => route.abort());
  await page.route(`**/copilot/desk/${INV}/*`, (route) => {
    const part = new URL(route.request().url()).pathname.split("/").pop()!;
    reads.push(`${route.request().method()} ${part}`);
    if (part === "chart") {
      const timeframe = new URL(route.request().url()).searchParams.get("timeframe") as keyof typeof STEP;
      timeframes.push(timeframe);
      return route.fulfill({ json: !desk.chart || desk.chart === "ok" ? chartRead(timeframe) : desk.chart });
    }
    return route.fulfill({ json: part === "timeline" ? desk.timeline ?? TIMELINE : desk.history ?? HISTORY });
  });
  await page.goto(`/copilot-lab?investigation=${INV}`);
  await expect(page.getByText("It held the open; the group leads.")).toBeVisible();
  return { reads, timeframes, pane: page.getByRole("region", { name: "Chart and tools" }) };
}

test("the centre opens on the open thread's chart beside the conversation, and its Timeline reads only when unfolded", async ({ page }) => {
  const { reads, pane } = await lab(page);
  await expect(page.getByRole("region", { name: "Conversation" }).getByText("It held the open; the group leads.")).toBeVisible();
  await expect(pane.getByTestId("desk-dock")).toBeVisible(); // the chart on top, the ticker's tools docked under it
  await expect(pane.getByRole("tab")).toHaveText(["Position", "Chain", "Ticket", "Notes"]); // the Feed sits beside the copilot
  await expect(pane.getByRole("button", { name: "Grid", exact: true })).toBeVisible();
  await expect(pane.getByTestId("desk-chart")).toContainText("NBIS");
  await pane.getByTestId("desk-chart-more").click(); // Open in Charts is in the chart header's More
  await expect(pane.getByRole("link", { name: "Open in Charts →" })).toHaveAttribute("href", "/charts?symbol=NBIS");
  await expect(pane.getByRole("img", { name: /NBIS today: 2-minute candles/ })).toBeVisible();
  await page.waitForTimeout(200);
  expect(reads).toEqual(["GET chart", "GET news"]); // the timeline waits; the headlines are read with the chart

  await pane.getByRole("tab", { name: "Position" }).click(); // the Timeline sits in the dock's Position tab
  await pane.getByRole("button", { name: "Timeline ▾" }).click();
  const timeline = pane.getByRole("list", { name: "Timeline" });
  await expect(timeline.getByRole("listitem")).toHaveCount(4);
  await expect(timeline.getByRole("listitem").first()).toContainText("Decision: Decision");
  await expect(timeline.getByRole("listitem").first()).toContainText("Holding: the group is still bid.");
  await expect(timeline.getByRole("listitem").nth(1)).toContainText("Ping held back · give-back");
  // Today's rows by the New York clock, an earlier one by its day.
  await expect(timeline.getByRole("listitem").first().locator("time")).toHaveText(/^\d{2}:\d{2}$/);
  await expect(timeline.getByRole("listitem").last().locator("time")).toHaveText(/^[A-Z][a-z]{2} \d{1,2}$/);
  expect(reads).toEqual(["GET chart", "GET news", "GET timeline"]); // reads only, nothing posted
  await pane.screenshot({ path: test.info().outputPath("desk-centre-timeline.png") });
});

test("on the PAPER desk the chart draws the paper fill too, told apart by shape, with its chip", async ({ page }) => {
  await page.addInitScript(() => window.localStorage.setItem("desk.mode.v1", "paper"));
  const { pane } = await lab(page);
  const canvas = pane.getByTestId("desk-chart-canvas");
  await expect(canvas).toHaveAttribute("data-marks", "4");
  // Real and paper are told apart by shape, not colour alone: his real fill a solid arrow, the paper fill a square (lettered P).
  const shapes = (await canvas.getAttribute("data-mark-shapes"))!.split(",");
  expect(shapes.sort()).toEqual(["fill:arrowUp", "paper:square", "ping:circle", "radar:square"]);
  await expect(pane.getByLabel("Legend")).toContainText("■P paper");
  await expect(pane.getByTestId("desk-chart-paper")).toHaveText("PAPER fills shown");
});

test("the chart draws the plan's lines, the fills, pings, Radar and the time stop, and its timeframe holds", async ({ page }) => {
  const { reads, timeframes, pane } = await lab(page);
  const group = pane.getByRole("group", { name: "Timeframe" });
  const canvas = pane.getByTestId("desk-chart-canvas");
  await expect(group.getByRole("button", { name: "2m" })).toHaveAttribute("aria-pressed", "true");
  await expect(pane.getByRole("img", { name: /NBIS today: 2-minute candles with .*pings and Radar hits/ })).toBeVisible();
  await expect(canvas).toHaveAttribute("data-bars", "60");
  // The REAL desk draws his real fills only: the paper fill stays on the PAPER desk (below).
  await expect(canvas).toHaveAttribute("data-marks", "3");
  const shapes = (await canvas.getAttribute("data-mark-shapes"))!.split(",");
  expect(shapes.sort()).toEqual(["fill:arrowUp", "ping:circle", "radar:square"]);
  await expect(canvas.locator("canvas").first()).toBeVisible(); // the library drew
  // The lines and the time stop are named above the chart; every mark, with its New York time, in the chart's own list.
  // The stop is 20 minutes ahead, so after about 23:40 New York it falls on the next day and carries that day's date.
  await expect(pane.getByTestId("desk-chart-lines")).toHaveText(/^Entry 95.90Invalidation 92.30Time stop (?:[A-Z][a-z]{2} \d{1,2} )?\d{1,2}:\d{2} [AP]M$/);
  const marks = pane.getByRole("list", { name: "On the chart" }).getByRole("listitem");
  await expect(marks).toHaveText(["Entry 95.90", "Invalidation 92.30",
    /^Fill · Bought 2 NBIS 11\/20\/26 100C · NBIS at 94.40 · .*\d{1,2}:\d{2} [AP]M ET$/,
    /^Ping · Give-back ping · NBIS · .*ET$/, /^Radar · Radar · NBIS volume burst · .*ET$/, /^Time stop .* · out by 15:30$/]);
  await expect(pane.getByTestId("desk-chart-readout")).toContainText(/ET · O \d+\.\d{2} H .* C /);
  const legend = pane.getByLabel("Legend");
  await expect(legend).toContainText("your fills");
  await expect(legend).not.toContainText("paper");
  await expect(legend).toContainText("▲▼ your fills");
  await expect(legend).toContainText("pings");
  await expect(legend).toContainText("Radar");
  await expect(pane.getByTestId("desk-chart-paper")).toHaveCount(0);
  // One header row: the ticker, the timeframes and the chart's tools sit on one line above the candles.
  const head = (await pane.getByTestId("desk-chart-head").boundingBox())!;
  expect(head.height).toBeLessThanOrEqual(40);
  expect((await canvas.boundingBox())!.y - (head.y + head.height)).toBeLessThanOrEqual(40);
  // The quiet line under it wraps on a computer: no part (the as-of, a distance) is pushed out of view.
  expect(await pane.getByTestId("desk-chart-facts").evaluate(node => node.scrollWidth <= node.clientWidth)).toBe(true);
  await pane.screenshot({ path: test.info().outputPath("desk-chart-2m.png") });

  // Hovering the chart moves the readout to the candle under the pointer.
  const box = (await canvas.boundingBox())!;
  const before = await pane.getByTestId("desk-chart-readout").textContent();
  await page.mouse.move(box.x + box.width * 0.3, box.y + box.height / 2);
  await expect(pane.getByTestId("desk-chart-readout")).not.toHaveText(before!);

  await group.getByRole("button", { name: "15m" }).click();
  await expect(group.getByRole("button", { name: "15m" })).toHaveAttribute("aria-pressed", "true");
  await expect(canvas).toHaveAttribute("data-timeframe", "15m");
  await expect(pane.getByRole("img", { name: /NBIS recent sessions: 15-minute candles/ })).toBeVisible();
  await group.getByRole("button", { name: "1D" }).click();
  await expect(canvas).toHaveAttribute("data-timeframe", "1D");
  await expect(pane.getByRole("img", { name: /NBIS the last few months: daily candles/ })).toBeVisible();
  await pane.getByTestId("desk-chart-more").click();
  await pane.getByRole("button", { name: "Reset" }).click();
  expect(timeframes).toEqual(["2m", "15m", "1D"]);
  expect(reads).toEqual(["GET chart", "GET news", "GET chart", "GET news", "GET chart"]); // reads only; 1D reads no headlines

  // The choice holds for the tab's session: back on the desk, the chart opens on 1D.
  await page.reload();
  await expect(group.getByRole("button", { name: "1D" })).toHaveAttribute("aria-pressed", "true");
  await expect(canvas).toHaveAttribute("data-timeframe", "1D");
});

test("the chart and the timeline each say what is unavailable or missing", async ({ page }) => {
  const { pane } = await lab(page, {
    chart: NO_BARS,
    timeline: { state: "ok", symbol: "NBIS", rows: [], count: 0, unavailable: ["pings"], recent_days: 7 },
  });
  const empty = pane.getByTestId("desk-chart-empty");
  // In words, never a blank box; only a weekend is named as the market being closed.
  const weekend = ["Sat", "Sun"].includes(new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", weekday: "short" }).format(Date.now()));
  await expect(empty).toContainText(weekend ? "Market closed · no 2-minute candles to show" : "No 2-minute candles to show");
  await expect(empty).toContainText("No NBIS minute bars for today yet.");
  // Over the library's canvases (they stack at z-index 2): the middle of the box is the message, not a canvas.
  expect(await empty.evaluate(node => {
    const box = node.getBoundingClientRect();
    return node.contains(document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2));
  })).toBe(true);
  await expect(pane.getByTestId("desk-chart-canvas")).toHaveAttribute("data-bars", "0");
  // It offers the next timeframe.
  await empty.getByRole("button", { name: "Show 15m: earlier sessions" }).click();
  await expect(pane.getByRole("group", { name: "Timeframe" }).getByRole("button", { name: "15m" })).toHaveAttribute("aria-pressed", "true");
  await expect(empty).toContainText("No 15-minute candles to show");
  await expect(empty.getByRole("button", { name: "Show 1D: the last few months" })).toBeVisible();
  await pane.getByRole("tab", { name: "Position" }).click(); // the Timeline sits in the dock's Position tab
  await pane.getByRole("button", { name: "Timeline ▾" }).click();
  await expect(pane).toContainText("Nothing has touched this thread in the last 7 days.");
  await expect(pane).toContainText("Could not read: pings.");
});

test("on a 375 px phone the centre is the ticker's view and the copilot is a sheet over it", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  const { pane } = await lab(page); // a thread's link opens on the copilot's sheet
  await page.getByRole("button", { name: "Back to the desk" }).click();
  await expect(pane).toBeHidden(); // the desk opens on the Book
  await page.getByTestId("desk-view-ticker").click();
  await expect(pane.getByRole("img", { name: /NBIS today: 2-minute candles/ })).toBeVisible();
  await expect(pane.getByTestId("desk-chart-canvas")).toHaveAttribute("data-bars", "60");
  expect((await pane.getByRole("button", { name: "15m" }).boundingBox())!.height).toBeGreaterThanOrEqual(36);
  await pane.getByRole("tab", { name: "Position" }).click(); // the Timeline sits in the dock's Position tab
  await pane.getByRole("button", { name: "Timeline ▾" }).click();
  await expect(pane.getByRole("list", { name: "Timeline" }).getByRole("listitem")).toHaveCount(4);
  expect((await pane.getByRole("tab", { name: "Chain" }).boundingBox())!.height).toBeGreaterThanOrEqual(44);
  expect((await page.getByTestId("desk-top-more").boundingBox())!.height).toBeGreaterThanOrEqual(44); // the Feed is under More
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  await page.screenshot({ path: test.info().outputPath("desk-centre-375.png"), fullPage: true });
});

test("a symbol opened with no saved conversation charts it by the symbol", async ({ page }) => {
  const reads: string[] = [];
  await page.route("**/copilot/status", (route) => route.fulfill({ json: ON }));
  await page.route("**/copilot/investigations?*", (route) => route.fulfill({ json: { investigations: [] } }));
  await page.route("**/copilot/chat", (route) => route.abort());
  await page.route(/\/copilot\/desk\/symbol(:|%3A)NBIS\//, (route) => {
    const part = new URL(route.request().url()).pathname.split("/").pop()!;
    reads.push(`${route.request().method()} ${part}`);
    if (part === "chart") return route.fulfill({ json: chartRead("2m", "NBIS", false) });
    return route.fulfill({ json: { ...TIMELINE, count: 1, rows: [{ kind: "fill", at: now - 900, text: "Bought 5 NBIS stock at 94.20", detail: "the open position" }] } });
  });
  await page.goto("/copilot-lab?symbol=NBIS");
  const pane = page.getByRole("region", { name: "Chart and tools" });
  await expect(pane.getByRole("img", { name: /NBIS today: 2-minute candles/ })).toBeVisible();
  await expect(pane.getByTestId("desk-chart-lines")).toHaveText("no plan lines saved"); // a symbol with no plan draws no lines and says so
  await expect(pane.getByRole("list", { name: "On the chart" }).getByRole("listitem")).toHaveCount(3); // its fill, ping and Radar marks (the paper fill is the PAPER desk's)
  await pane.getByTestId("desk-chart-more").click(); // Open in Charts is in the chart header's More
  await expect(pane.getByRole("link", { name: "Open in Charts →" })).toHaveAttribute("href", "/charts?symbol=NBIS");
  await pane.getByRole("tab", { name: "Position" }).click(); // the Timeline sits in the dock's Position tab
  await pane.getByRole("button", { name: "Timeline ▾" }).click();
  await expect(pane.getByRole("list", { name: "Timeline" }).getByRole("listitem")).toHaveText([/Bought 5 NBIS stock at 94.20.*the open position/]);
  expect(reads).toEqual(["GET chart", "GET news", "GET timeline"]); // reads only, nothing posted
});

test("with no ticker the centre charts the market, and This week sits folded at the foot of the thread list", async ({ page }) => {
  const reads: string[] = [];
  await page.route("**/copilot/status", (route) => route.fulfill({ json: ON }));
  // The desk selects the first held symbol when threads arrive. An empty investigation
  // list alone still leaves the seeded positions racing the market chart.
  await page.route("**/copilot/desk/threads", route => route.fulfill({ json: {
    as_of: new Date(now * 1000).toISOString(), quotes_at: null, quote_issue: null,
    sections: { positions: "ok", plans: "ok", investigations: "ok", radar: "off" },
    day: { phase: "regular", need_you: 0, streak: null }, threads: [], plans: [],
  } }));
  await page.route("**/copilot/investigations?*", (route) => route.fulfill({ json: { investigations: [] } }));
  await page.route("**/copilot/chat", (route) => route.abort());
  await page.route("**/copilot/desk/market/chart*", (route) => { reads.push("market"); return route.fulfill({ json: { ...chartRead("2m", "QQQ", false), levels: [] } }); });
  await page.route("**/copilot/desk/session", (route) => route.fulfill({ json: {
    as_of: new Date(now * 1000).toISOString(), now, day: "2026-10-28", phase: "regular", open: now - 3600, close: now + 7200,
    events: [
      { kind: "fill", at: now - 3000, symbol: "NBIS", text: "Bought NBIS" },
      { kind: "ping", at: now - 1200, symbol: "NBIS", text: "Give-back ping · NBIS" },
    ],
    time_stops: [{ symbol: "CRWV", at: now + 1800, clock: "14:30" }], pings: { sent: 1, held: 0, cap: 12 },
    prep: { at: now - 7200, line: "Two positions, one draft." }, indices: [], quote_issue: null,
    sections: { fills: "ok", pings: "unavailable", radar: "off" },
  } }));
  await page.route("**/charts/captures/streak", (route) => route.fulfill({ json: {
    show: true, since: now - 86400 * 30, tracking: true, current: 6, best: 9, pending: 0,
    this_week: { planned: 3, total: 4, pending: 0, start: now - 86400 * 2, entries: [
      { trade_id: "trade-1", contract: "NBIS 11/20/26 100C", short: "NBIS 100C", entry_time: MON_0945, state: "planned", capture_id: "plan-1" },
      { trade_id: "trade-2", contract: "CRWV 11/20/26 90C", short: "CRWV 90C", entry_time: MON_0945 + 3600, state: "unplanned" },
      { trade_id: "trade-3", contract: "NBIS 11/20/26 105C", short: "NBIS 105C", entry_time: TUE_1031, state: "planned", capture_id: "plan-3" },
      { trade_id: "trade-4", contract: "IREN 11/20/26 40C", short: "IREN 40C", entry_time: TUE_1031 + 600, state: "planned", capture_id: "plan-4" },
    ] }, last_break: null,
  } }));
  await page.route("**/analytics/exit-habits", (route) => route.fulfill({ json: EXIT_HABITS }));
  await page.route("**/radar/proof", (route) => route.fulfill({ json: RADAR_PROOF }));
  await page.route("**/copilot/answer-scorecard*", (route) => route.fulfill({ json: {
    state: "ok", window: { days: 7, since: "2026-10-19T00:00", until: "2026-10-26T15:00" },
    turns: { total: 23, by_kind: { ask: 20, plan: 3 }, by_source: { desk: 23 } },
    answers: { total: 23, rated: 9, helped: 7, didnt: 2, helped_rate: 0.778, pushback: 2, pushback_rate: 0.087, follow_ups: 5, follow_up_rate: 0.217, failed: 1 },
    by_kind: {}, latency: { ask: { turns: 19, first_text_ms: { p50: 4100, p90: 9800 }, total_ms: { p50: 6000, p90: 12000 }, max_silence_ms_p50: 3900 } },
    failed: { timeout: 1 }, cost: { total_usd: 0.38, per_turn_usd: 0.0165, top_threads: [], cache: { read_tokens: 0, input_tokens: 0, read_share: null } },
    deep_reads: { follow_minutes: 60, reads: 5, symbols: 3, followed: 2,
      after_read: { trades: 3, closed: 2, open: 1, wins: 1, total_pnl: 1234.5, win_rate: null },
      other: { trades: 9, closed: 9, open: 0, wins: 3, total_pnl: -410, win_rate: 0.333 } },
    self_test: { week: "2026-10-19", answers: 10, graded: 10, score: 82, grade: "B", last_score: 78, numbers_right: 9, numbers_checked: 10,
      rule_tests: 3, rule_ignored: 1, failed: 0, usd: 0.61, lowest: { day: "2026-10-21", symbol: "NBIS", question: "cut or hold?", score: 30,
        text: "Verdict: Hold — it bounces.", why: "Said Hold when the plan's exit had gone." } } } }));
  await page.route("**/copilot/brief-scorecard*", (route) => route.fulfill({ json: {
    state: "ok", days: 7, briefs: 4, named: 23, moved: 7, unknown: 2, as_of: "2026-11-06T15:00:00-05:00", rows: [
      { day: "2026-11-06", named: 5, moved: 1, unknown: 0, state: "in_progress" },
      { day: "2026-11-05", named: 6, moved: 2, unknown: 0, state: "ok" },
      { day: "2026-11-04", named: 7, moved: 3, unknown: 2, state: "ok" },
      { day: "2026-11-03", named: 5, moved: 1, unknown: 0, state: "ok" },
    ] } }));
  await page.goto("/copilot-lab?view=briefing");
  const centre = page.getByRole("region", { name: "Chart and tools" });
  await expect(centre.getByRole("img", { name: /QQQ today: 2-minute candles with your fills/ })).toBeVisible();
  await centre.getByTestId("desk-chart-more").click(); // Open in Charts is in the chart header's More
  await expect(centre.getByRole("link", { name: "Open in Charts →" })).toHaveAttribute("href", "/charts?symbol=QQQ");
  await expect(centre).toContainText("your fills");
  expect(reads).toEqual(["market"]);

  await page.getByRole("button", { name: /^Threads(?:,|$)/ }).click();
  const pane = page.getByRole("complementary", { name: "Threads" });
  await pane.getByTestId("this-week").locator("> summary").click();
  // The two proofs first, as /proof reads them, each with what it rests on.
  const proof = pane.getByRole("region", { name: "Proof this week" });
  await expect(pane.getByTestId("week-copilot-line")).toHaveText("Copilot: Helped 7 of 9 rated · 23 answers · first text p50 4.1 s · $0.38");
  await expect(pane.getByTestId("week-copilot-detail")).toHaveText("Pushed back on 2 · 5 follow-ups · 1 failed");
  const selfTest = pane.getByTestId("week-self-test");
  await expect(selfTest.locator("summary")).toHaveText(
    "Self-test B, 82 of 100 (week before 78) · 10 answers · 9 of 10 passed the figure check · 1 ignored a broken rule");
  await selfTest.locator("summary").click();
  await expect(selfTest).toContainText("A match can still refer to the wrong subject, time or unit.");
  await expect(selfTest).toContainText("Lowest, 30: NBIS, “cut or hold?”");
  await expect(selfTest).toContainText("Verdict: Hold — it bounces.");
  await expect(pane.getByTestId("week-copilot-deep")).toHaveText(
    "Deep reads 5 · 2 followed by a trade within the hour · those trades 1 of 2 won, +$1,235 · your other trades 3 of 9 won, -$410");
  await expect(pane.getByTestId("week-brief-line")).toHaveText("Morning brief: named 23 symbols over 4 briefs · 7 moved 3+ pts vs SPY by the close · 2 without bars");
  await expect(pane.getByTestId("week-brief-row")).toHaveText(["Fri Nov 6: 5 named, 1 moved (in progress)", "Thu Nov 5: 6 named, 2 moved",
    "Wed Nov 4: 7 named, 3 moved, 2 without bars", "Tue Nov 3: 5 named, 1 moved"]);
  await expect(proof.getByTestId("week-proof-alerts")).toHaveText("Alerts: No consistent decrease · based on 9 of 14 alerts answered");
  await expect(proof.getByTestId("week-proof-radar")).toHaveText("Radar: Not enough data · 6 hits rated");
  await expect(proof.getByTestId("week-proof-setup-line")).toHaveText(["Dip turning up: 6 cards · 2 planned · paper 3 of 4 green, +$210",
    "Gap up turning down: 1 card · 0 planned · no paper result yet"]);
  await expect(proof.getByRole("link", { name: "Open Proof →" })).toHaveAttribute("href", "/proof");
  const tiles = pane.getByRole("list", { name: "This week's entries" }).getByRole("link");
  await expect(tiles).toHaveText(["+", "−", "+", "+"]);
  await expect(tiles.nth(2)).toHaveAttribute("title", "NBIS 105C · Tue 10:31 · planned");
  await expect(tiles.nth(1)).toHaveAttribute("title", "CRWV 90C · Mon 10:45 · no plan");
  await expect(tiles.nth(2)).toHaveAttribute("href", "/trades/trade-3");
  await expect(pane).toContainText("3 of 4 entries this week were planned before entry.");
  await expect(pane).toContainText("Plan streak 6, best 9. One more planned entry makes 7 in a row.");
  await pane.screenshot({ path: test.info().outputPath("desk-context-week.png") });
});

for (const [label, liveWait, expected] of [
  ["sparse live measurements", { state: "ok", timed: 3, questions: 6, sessions: 5, timed_sessions: 2, failed: 1,
    desk_quotes: 1, first_text_ms: { median: 4321, p90: null, desk_quote_median: 1200, other_median: 5660.5 } },
    "3 of 6 questions timed across 2 of 5 completed market sessions · 1 failed"],
  ["no timed questions", { state: "ok", timed: 0, questions: 2, sessions: 4, timed_sessions: 0, failed: 0,
    desk_quotes: 0, first_text_ms: { median: null, p90: null } }, "No live questions timed"],
  ["an unfinished session", { state: "ok", timed: 0, questions: 0, sessions: 0, timed_sessions: 0, failed: 0,
    desk_quotes: 0, first_text_ms: { median: null, p90: null } }, "No complete trading sessions this week"],
  ["unknown sessions", { state: "unavailable" }, "Live session timing unavailable"],
] as const) {
  test(`This week keeps ${label} distinct from the mixed first-text median`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.route("**/copilot/status", route => route.fulfill({ json: ON }));
    await page.route("**/copilot/investigations?*", route => route.fulfill({ json: { investigations: [] } }));
    await page.route("**/copilot/answer-scorecard*", route => route.fulfill({ json: {
      answers: { total: 8, rated: 3, helped: 2, pushback: 0, follow_ups: 0, failed: 1 }, cost: { total_usd: 0 },
      latency: { ask: { first_text_ms: { p50: 11300 } } }, live_wait: liveWait,
    } }));
    await page.goto("/copilot-lab?view=briefing");
    await openDeskThreads(page);
    const pane = page.getByRole("complementary", { name: "Threads" });
    await pane.getByTestId("this-week").locator("summary").click();
    const speed = pane.getByTestId("week-copilot-speed");
    await expect(speed).toContainText(expected);
    await expect(pane.getByTestId("week-copilot")).not.toContainText("11.3 s");
    if (liveWait.state === "ok" && liveWait.timed) {
      await expect(speed).toContainText("First text on server · 4.321 s median");
      await expect(speed.locator("p").filter({ hasText: "Loaded prices (1)" })).toContainText("1.2 s median");
      await expect(speed.locator("p").filter({ hasText: "Other answers (2)" })).toContainText("5.6605 s median");
    } else await expect(speed).not.toContainText("median");
    expect(await speed.evaluate(element => element.scrollWidth <= element.clientWidth)).toBeTruthy();
    await pane.getByTestId("week-copilot").screenshot({ path: test.info().outputPath("live-speed.png") });
  });
}

test("this week's proof lines say when a proof read is missing or fails", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.route("**/copilot/status", (route) => route.fulfill({ json: ON }));
  await page.route("**/copilot/investigations?*", (route) => route.fulfill({ json: { investigations: [] } }));
  await page.route("**/copilot/chat", (route) => route.abort());
  await page.route("**/charts/captures/streak", (route) => route.fulfill({ json: { show: false } }));
  await page.route("**/analytics/exit-habits", (route) => route.fulfill({ status: 500, json: { detail: "boom" } }));
  await page.route("**/radar/proof", (route) => route.fulfill({ json: { state: "off", reason: "Radar is not recording.", setups: [] } }));
  await page.route("**/copilot/answer-scorecard*", (route) => route.fulfill({ status: 500, json: { detail: "boom" } }));
  await page.route("**/copilot/brief-scorecard*", (route) => route.fulfill({ status: 500, json: { detail: "boom" } }));
  await page.goto("/copilot-lab?view=briefing");
  await openDeskThreads(page); // a phone keeps Threads in the top row's More
  const pane = page.getByRole("complementary", { name: "Threads" });
  await pane.getByTestId("this-week").locator("summary").click();
  const proof = pane.getByRole("region", { name: "Proof this week" });
  await expect(pane.getByTestId("week-copilot-line")).toHaveText("Copilot: could not load");
  await expect(pane.getByTestId("week-brief-line")).toHaveText("Morning brief: could not load");
  await expect(proof.getByTestId("week-proof-alerts")).toHaveText("Alerts: could not load");
  await expect(proof.getByTestId("week-proof-radar")).toHaveText("Radar: Not enough data · Radar is not recording.");
  await expect(proof.getByTestId("week-proof-setups")).toHaveText("Setup cards:No setup cards yet."); // an empty scorecard says so
  await expect(pane).toContainText("No entries are tracked yet.");  // the week's record still shows below
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
});

test("this week says so quietly when no morning brief was written", async ({ page }) => {
  await page.route("**/copilot/status", (route) => route.fulfill({ json: ON }));
  await page.route("**/copilot/investigations?*", (route) => route.fulfill({ json: { investigations: [] } }));
  await page.route("**/copilot/chat", (route) => route.abort());
  await page.route("**/charts/captures/streak", (route) => route.fulfill({ json: { show: false } }));
  await page.route("**/analytics/exit-habits", (route) => route.fulfill({ json: EXIT_HABITS }));
  await page.route("**/radar/proof", (route) => route.fulfill({ json: RADAR_PROOF }));
  await page.route("**/copilot/answer-scorecard*", (route) => route.fulfill({ status: 500, json: { detail: "boom" } }));
  await page.route("**/copilot/brief-scorecard*", (route) => route.fulfill({ json: {
    state: "ok", days: 7, briefs: 0, named: 0, moved: 0, unknown: 0, rows: [], as_of: "2026-11-06T15:00:00-05:00" } }));
  await page.goto("/copilot-lab?view=briefing");
  await page.getByRole("button", { name: /^Threads(?:,|$)/ }).click();
  const pane = page.getByRole("complementary", { name: "Threads" });
  await pane.getByTestId("this-week").locator("summary").click();
  await expect(pane).toContainText("No morning brief in the last 7 days.");
  await expect(pane.getByTestId("week-brief")).toHaveCount(0);
});

// The Ticket copies a saved plan's fields for Robinhood and never sends: the tab reads two GET routes, stubbed here.
const TICKET = {
  state: "ok", investigation_id: INV, symbol: "NBIS", direction: "long", thesis: "Reclaims VWAP with the group", option_type: "call",
  entry: 95.9, invalidation: 92.3, time_stop: "out by 15:30", plan_contract_words: "NBIS 11/13 100C",
  size: { contracts: 2, risk_usd: null, text: "2 contracts" }, simulated: false, account: "roth",
  accounts: [{ id: "roth", label: "Roth IRA", last4: "8267", kind: "roth" }, { id: "mcp", label: "MCP", last4: "7884", kind: "mcp" }],
  contract: { strike: 100, expiry: "2026-11-13", type: "call", label: "NBIS $100 Call 11/13/26", source: "plan", multiplier: 100 },
  candidates: null, quote: { state: "ok", as_of: now - 30, bid: 3.1, ask: 3.3, mid: 3.2, spread: 0.2, spread_pct: 6.3, multiplier: 100 },
  underlying: { state: "ok", last: 95, as_of: now - 10 }, expected_move_pct: 6, limit: 3.2, contracts: 2,
};

test("the Ticket tab lists saved plans, opens one, follows his edits, and the MCP send stays off", async ({ page }) => {
  const methods: string[] = [];
  await page.route("**/copilot/tickets", route => { methods.push(route.request().method()); return route.fulfill({ json: { plans: [
    { investigation_id: INV, symbol: "NBIS", direction: "long", instrument: "calls", thesis: "Reclaims VWAP with the group", confirmed_at: now - 600, entry: 95.9, invalidation: 92.3 }] } }); });
  await page.route(/\/copilot\/tickets\/[^/]+$/, route => { methods.push(route.request().method()); return route.fulfill({ json: TICKET }); });
  const { pane } = await lab(page);
  await pane.getByRole("tab", { name: "Ticket" }).click();
  await pane.getByRole("list", { name: "Saved plans" }).getByRole("button", { name: /NBIS/ }).click();
  const ticket = pane.getByTestId("desk-ticket");
  await expect(ticket).toContainText("NBIS $100 Call 11/13/26");
  await expect(ticket).toContainText("$640.00 (the premium)");
  await expect(ticket).toContainText("NBIS 103.20 at expiry");
  await expect(pane.getByTestId("ticket-quote")).toContainText("Bid 3.10 · Ask 3.30 · Spread $0.20");
  await pane.getByLabel("Quantity in contracts").fill("3");
  await pane.getByLabel("Limit price per share").fill("3.25");
  await expect(ticket).toContainText("$975.00 (the premium)");
  await expect(ticket).toContainText("You place it yourself in Robinhood");
  await pane.getByRole("radio", { name: /MCP/ }).click();
  await expect(pane.getByRole("button", { name: "Send to Robinhood for your approval" })).toBeDisabled();
  await expect(ticket).toContainText("Robinhood has not given your account the approvals setting");
  await pane.getByRole("button", { name: "Not now" }).click();
  await expect(pane.getByRole("list", { name: "Saved plans" })).toBeVisible();
  expect(new Set(methods)).toEqual(new Set(["GET"]));
});

test("with no saved plan the Ticket tab says so and offers the plan form", async ({ page }) => {
  await page.route("**/copilot/tickets", route => route.fulfill({ json: { plans: [] } }));
  const { pane } = await lab(page);
  await pane.getByRole("tab", { name: "Ticket" }).click();
  await expect(pane.getByText("No saved plan is armed and waiting for an entry.")).toBeVisible();
  await expect(pane.getByRole("button", { name: "Plan a trade" })).toBeVisible();
});
