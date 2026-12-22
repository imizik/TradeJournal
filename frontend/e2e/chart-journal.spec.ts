import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import path from "node:path";
import { expect, test, type Page } from "@playwright/test";
import type { ChartBar, ChartData, Interval } from "../lib/charts";
import type { ChartPosition, OptionMark, TradeCardData } from "../lib/chartJournal";
import type { Capture, CaptureReview, CaptureSetup } from "../lib/captures";
import { fakeChartSettings } from "./fixtures/chartSettings";

// The journal on the chart (C3.1 trade card, C3.2 position lines, C3.3 historical
// mode). Candles are stubbed; the journal routes are stubbed where a test needs
// exact states (stale, missing), and read from the seeded backend in the last test.

test.beforeEach(async ({ context }, testInfo) => {
  await fakeChartSettings(context);
  // Saved plans live in the e2e database; tests that are not about them start with none.
  if (!testInfo.tags.includes("@captures")) await context.route("**/api/backend/charts/captures?**", (route) => route.fulfill({ json: { captures: [] } }));
});

const STEP: Record<Interval, number> = { "1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400, "1D": 86400, "1W": 604800 };
const FILL = "00000000-0000-4000-8000-000000000001";
const TRADE = "00000000-0000-4000-8000-0000000000aa";
// Tuesday 14 July 2026, 09:40 and 10:20 New York (EDT): months before the stubbed "today".
const ENTRY = Date.parse("2026-07-14T13:40:00Z") / 1000;
const EXIT = Date.parse("2026-07-14T14:20:00Z") / 1000;

function bar(time: number, step: number, close: number): ChartBar {
  return { time, end_time: time + step, source: "alpaca_sip", open: close - 0.3, high: close + 0.8, low: close - 0.7, close, volume: 10000,
    ema9: close, ema20: close, ema50: close, ema200: close, vwap: close, rsi: 50, extended: false };
}
/** `count` candles of `step` seconds ending at `end`. */
const bars = (end: number, step: number, count: number, base = 100) =>
  Array.from({ length: count }, (_, i) => bar(end - (count - i) * step, step, base + Math.sin(i / 7) * 2 + i * 0.01));

function workspace(url: string, now: number, extra: Partial<ChartData> = {}, marker = false): ChartData {
  const query = new URL(url).searchParams;
  const symbol = query.get("symbol") ?? "MRVL";
  const panels: ChartData["panels"] = {};
  for (const interval of (query.get("intervals") ?? "5m").split(",") as Interval[]) {
    const step = STEP[interval];
    const shown = bars(Math.floor(now / step) * step + step, step, 120);
    panels[interval] = { bars: shown, markers: marker ? [{ id: FILL, time: shown[100].time, label: "buy to open 1 call", buy: true }] : [] };
  }
  const symbols = [...new Set([symbol, ...(query.get("watchlist") ?? "").split(",")].filter(Boolean))];
  return { symbol, session: "extended", provider: "Tradier", delayed: false, refresh_seconds: 15, checked_at: now, fetched_at: { intraday: now }, panels,
    quotes: symbols.map((s) => ({ symbol: s, name: s, last: 105, change: 1, change_percentage: 1, volume: 1, previous_close: 104, trade_time: now - 2 })),
    issues: [], intraday_as_of: now - 60, history_note: "Synthetic", fills: [], fills_truncated: false, extras: {},
    adjustment: { basis: "split_adjusted", status: "ok", source: "alpaca_corporate_actions", as_of: now, splits: [], daily: {}, dividends: "unsupported", dividends_note: "", warnings: [] },
    ...extra };
}

const POSITIONS: ChartPosition[] = [
  { trade_id: "s1", account: "Roth", last4: "8267", instrument: "stock", contract: "MRVL stock", direction: "long", open: 20, avg_cost: 102.5, realized: 100,
    opened_at: ENTRY, exits: [EXIT], line: 102.5, underlying_at_entry: null, unit: "share", price_note: "" },
  { trade_id: "o1", account: "Roth", last4: "8267", instrument: "option", contract: "MRVL 1/15/27 110C", direction: "long", open: 1, avg_cost: 310, realized: 110,
    opened_at: ENTRY, exits: [], line: 98.75, underlying_at_entry: { price: 98.75, source: "alpaca_sip", single_venue: false }, unit: "contract", price_note: "" },
  // No observed underlying: no line, never the premium.
  { trade_id: "o2", account: "Roth", last4: "8267", instrument: "option", contract: "MRVL 1/15/27 90P", direction: "long", open: 1, avg_cost: 200, realized: 0,
    opened_at: ENTRY, exits: [], line: null, underlying_at_entry: null, unit: "contract", price_note: "" },
];

const CARD: TradeCardData = {
  fill: { id: FILL, ticker: "MRVL", side: "buy_to_open", qty: 1, price: 310, time: ENTRY, instrument: "option", contract: "MRVL 1/15/27 110C" },
  trade: { id: TRADE, ticker: "MRVL", instrument: "option", contract: "MRVL 1/15/27 110C", option_type: "call", strike: 110, expiration: "2027-01-15",
    account: { name: "Roth", last4: "8267" }, status: "open", direction: "long", expired_worthless: false, opened_at: ENTRY, closed_at: null, hold_minutes: null,
    contracts: 2, avg_entry: 310, avg_exit: 420, cost: 620, realized_pnl: null, pnl_pct: null, unit: "contract",
    price_note: "Option prices are the premium per contract (100 shares), in dollars. They are not underlying prices." },
  fills: [
    { id: FILL, role: "entry", side: "buy_to_open", qty: 2, price: 310, time: ENTRY, underlying: null },
    { id: "00000000-0000-4000-8000-000000000002", role: "exit", side: "sell_to_close", qty: 1, price: 420, time: EXIT, underlying: null },
  ],
  position: { open: 1, avg_cost: 310, realized: 110 },
  path: { state: "stale", note: "Computed from an older version of this trade or its inputs; the next path run recomputes it.", source: "alpaca_sip",
    underlying_mfe_pct: 1.2, underlying_mae_pct: 0.4, underlying_exit_efficiency: 61, option_mfe_pct: 40, option_mae_pct: 10, option_exit_efficiency: 55 },
  context: { state: "missing", note: "This entry has no market context yet. Enrich fills from Sync." },
};

const registerCharts = (page: Page) => page.addInitScript(() => { (window as typeof window & { __tjCharts?: Map<string, unknown> }).__tjCharts = new Map(); });
type Api = { timeScale(): { getVisibleRange(): { from: number; to: number } | null; timeToCoordinate(t: number): number | null };
  panes(): { getSeries(): { seriesType(): string; priceToCoordinate(p: number): number | null }[] }[] };
const visible = (page: Page) => page.evaluate(() => (window as unknown as { __tjCharts: Map<string, Api> }).__tjCharts.get("main")!.timeScale().getVisibleRange());

/** Hover down from a candle's low until the fill arrow under it answers with its summary. */
async function hoverFill(page: Page, time: number, low: number) {
  const at = await page.evaluate(([t, p]) => {
    const chart = (window as unknown as { __tjCharts: Map<string, Api> }).__tjCharts.get("main")!;
    const candles = chart.panes()[0].getSeries().find((series) => series.seriesType() === "Candlestick")!;
    return { x: chart.timeScale().timeToCoordinate(t), y: candles.priceToCoordinate(p) };
  }, [time, low]);
  const box = (await page.getByTestId("canvas-main").boundingBox())!;
  for (let pass = 0; pass < 3; pass++) for (let dy = 4; dy <= 40; dy += 3) { // a few passes: the chevron is drawn a frame after the candles
    await page.mouse.move(box.x + at.x!, box.y + at.y! + dy);
    await page.waitForTimeout(pass ? 20 : 0);
    if (await page.getByRole("tooltip", { name: "Fill summary" }).isVisible()) return { x: box.x + at.x!, y: box.y + at.y! + dy };
  }
  throw new Error("No fill arrow answered under the candle.");
}

test("a fill arrow's hover and card label units, stale and missing metrics, and an old option mark; positions draw honest lines", async ({ page }) => {
  await registerCharts(page);
  const now = Math.floor(Date.now() / 1000);
  let shown: ChartBar | undefined;
  await page.route("**/api/backend/charts/workspace?**", (route) => {
    const data = workspace(route.request().url(), now, { positions: POSITIONS }, true);
    shown = data.panels["5m"]!.bars[100];
    return route.fulfill({ json: data });
  });
  await page.route(`**/api/backend/charts/journal/fills/${FILL}`, (route) => route.fulfill({ json: CARD }));
  let marks = 0;
  await page.route(`**/api/backend/charts/journal/trades/${TRADE}/mark`, (route) => {
    marks++;
    const mark: OptionMark = { mark: 4.0, mark_per_contract: 400, basis: "mid", bid: 3.9, ask: 4.1, last: 4.05, provider: "tradier", quoted_at: now - 900, open_pnl: 90 };
    return route.fulfill({ json: mark });
  });
  await page.goto("/charts");
  const main = page.getByTestId("canvas-main");
  await expect(main).toHaveAttribute("data-markers", "1");
  // C3.2: the stock at its average cost, the call at the underlying when it was bought; the put has no observed underlying and no line.
  await expect(main).toHaveAttribute("data-positions", "stock:102.50,option:98.75");

  const point = await hoverFill(page, shown!.time, shown!.low);
  await expect(page.getByRole("tooltip", { name: "Fill summary" })).toContainText("buy to open 1 call");
  await page.mouse.click(point.x, point.y);
  const card = page.getByRole("dialog", { name: "Trade card" });
  await expect(card).toContainText("MRVL 1/15/27 110C");
  await expect(card).toContainText("not underlying prices");
  await expect(card).toContainText("$310.00/contract");
  await expect(card).toContainText("underlying not recorded");
  await expect(card.getByRole("region", { name: "Path (MFE / MAE)" })).toContainText("Stale");
  await expect(card.getByRole("region", { name: "Entry context" })).toContainText("Missing");
  await expect(card.getByRole("region", { name: "Entry context" })).toContainText("Enrich fills from Sync");
  expect(marks).toBe(0); // a mark is asked for, never fetched on open
  await card.getByRole("button", { name: "Get mark and open P&L" }).click();
  await expect(card).toContainText("$400.00/contract");
  await expect(card).toContainText("+$90.00");
  await expect(card).toContainText("Stale: quoted 15m ago");
  await expect(card.getByRole("link", { name: "Trade page" })).toHaveAttribute("href", `/trades/${TRADE}`);
  await page.screenshot({ path: test.info().outputPath("trade-card-desktop.png") });
  await card.getByRole("button", { name: "Close trade card" }).click();
  await expect(card).toHaveCount(0);

  // The Journal layer hides the arrows and the position lines together.
  await page.getByRole("button", { name: "Layers", exact: true }).first().click();
  await page.getByRole("button", { name: "Hide Journal", exact: true }).click();
  await expect(main).toHaveAttribute("data-positions", "");
});

for (const arrival of ["together", "main first", "main last"]) {
  test(`a trade opened from its page shows its months-old candles and arrows, its card, and goes back to live (${arrival})`, async ({ page }) => {
    await registerCharts(page);
    const now = Math.floor(Date.now() / 1000);
    const history: { symbol: string; interval: string; before: number }[] = [];
    const firstPages = new Set<string>();
    await page.route("**/api/backend/charts/workspace?**", (route) => {
      const data = workspace(route.request().url(), now);
      // A short live session needs an older page before the trader opens NVDA.
      // Keep this prior-symbol request deterministic rather than timing-dependent.
      if (data.symbol === "MRVL" && data.panels["5m"]) data.panels["5m"].bars = data.panels["5m"].bars.slice(-40);
      return route.fulfill({ json: data });
    });
    await page.route("**/api/backend/charts/history?**", async (route) => {
      const query = new URL(route.request().url()).searchParams;
      const symbol = query.get("symbol") ?? "";
      const interval = query.get("interval") as Interval;
      const before = Number(query.get("before"));
      history.push({ symbol, interval, before });
      // The panels load independently. Exercise either side of the focus race,
      // without relaxing the entry/exit, marker or back-to-live assertions.
      const frame = `${symbol}:${interval}`;
      if (!firstPages.has(frame)) {
        firstPages.add(frame);
        if (symbol === "NVDA" && arrival !== "together" && (interval === "5m") !== (arrival === "main first")) await new Promise((resolve) => setTimeout(resolve, 750));
      }
      const step = STEP[interval];
      const page_ = bars(Math.floor(before / step) * step, step, 1200, 90);
      const entry = page_.find((b) => b.time <= ENTRY && ENTRY < b.end_time);
      return route.fulfill({ json: { symbol: query.get("symbol"), interval, session: "extended", before, limit: 1200, bars: page_,
        markers: entry ? [{ id: FILL, time: entry.time, label: "buy to open 1 call", buy: true }] : [],
        older_cursor: page_[0].time, exhausted: false, continuation: null, warmup: "ready", source: interval === "1D" ? "tradier" : "alpaca_sip",
        price_basis: "split_adjusted", adjustment: { basis: "split_adjusted", status: "ok", source: "alpaca_corporate_actions", as_of: now, splits: [], daily: {}, dividends: "unsupported", dividends_note: "", warnings: [] },
        fills_truncated: false, issue: null } });
    });
    await page.route(`**/api/backend/charts/journal/trades/${TRADE}`, (route) => route.fulfill({ json: { ...CARD, fill: null } }));
    // The trader was on MRVL; Back to live returns there (UX-C).
    await page.goto("/charts?symbol=MRVL");
    await expect(page.getByRole("region", { name: /MRVL 5m chart/ })).toHaveCount(1);
    await expect.poll(() => history.some((h) => h.symbol === "MRVL" && h.interval === "5m")).toBe(true);
    await page.goto(`/charts?symbol=NVDA&from=${ENTRY}&to=${EXIT}&trade=${TRADE}`);
    const banner = page.getByRole("status", { name: "Past trade view" });
    await expect(banner).toContainText("Showing NVDA Jul 14, 2026, 9:40 AM–10:20 AM ET");
    await expect(page.getByRole("region", { name: /NVDA 5m chart/ })).toHaveCount(1);
    // The 5m page ends at the close of that day's extended session (20:00 New York), not today.
    await expect.poll(() => history.find((h) => h.symbol === "NVDA" && h.interval === "5m")?.before).toBe(Date.parse("2026-07-15T01:00:00Z") / 1000);
    // The main chart is centred on the trade, with its arrow on the entry candle.
    await expect.poll(async () => { const range = await visible(page); return !!range && range.from <= ENTRY && range.to >= EXIT; }).toBe(true);
    await expect(page.getByTestId("canvas-main")).toHaveAttribute("data-markers", "1");
    await expect(page.getByRole("dialog", { name: "Trade card" })).toContainText("MRVL 1/15/27 110C");
    await page.screenshot({ path: test.info().outputPath("past-trade-desktop.png") });

    await page.getByRole("dialog", { name: "Trade card" }).getByRole("button", { name: "Close trade card" }).click();
    await banner.getByRole("button", { name: "Back to live" }).click();
    await expect(banner).toHaveCount(0);
    await expect(page.getByRole("region", { name: /MRVL 5m chart/ })).toHaveCount(1);
    expect(new URL(page.url()).search).toBe("");
    await expect.poll(async () => (await visible(page))?.to ?? 0).toBeGreaterThan(now - 600);
  });
}

// A symbol with little stored history: the page holding the trade arrives in slow continuations
// (older candles and indicator warmup still loading). Each chart centres once its candles reach the
// trade, and a chart the trader has already moved stays where they put it.
async function slowPastPages(page: Page, now: number, { hold = 0, rounds = 4, short = false } = {}) {
  const calls: { interval: string; before: number; continuation: string | null }[] = [];
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/api/backend/charts/workspace?**", (route) => {
    const data = workspace(route.request().url(), now);
    // Before the open (or early in the day on coarser charts) today has few candles, so each chart
    // starts loading older sessions from today as the past trade opens.
    if (short && data.panels["5m"]) data.panels["5m"].bars = data.panels["5m"].bars.slice(-40);
    return route.fulfill({ json: data });
  });
  await page.route("**/api/backend/charts/history?**", async (route) => {
    const query = new URL(route.request().url()).searchParams;
    const interval = query.get("interval") as Interval;
    const before = Number(query.get("before"));
    const continuation = query.get("continuation");
    calls.push({ interval, before, continuation });
    if (hold && query.get("symbol") === "NVDA" && interval === "5m" && !continuation) await Promise.race([held, new Promise((resolve) => setTimeout(resolve, hold))]);
    const round = continuation ? Number(continuation.split(":")[1]) : 0;
    const step = STEP[interval];
    // The server walks back from the trade's day, a session at a time: the trade comes first, then older candles.
    const reach = Math.ceil((before - ENTRY) / step) + 60;
    const count = Math.min(1200, reach + Math.round(((1200 - reach) * round) / rounds));
    const more = round < rounds;
    const candles = bars(Math.floor(before / step) * step, step, Math.max(count, 1), 90);
    return route.fulfill({ json: { symbol: query.get("symbol"), interval, session: "extended", before, limit: 1200, bars: candles, markers: [],
      older_cursor: candles[0].time, exhausted: false, continuation: more ? `${interval}:${round + 1}` : null, warmup: more ? "pending" : "ready",
      source: interval === "1D" ? "tradier" : "alpaca_sip", price_basis: "split_adjusted",
      adjustment: { basis: "split_adjusted", status: "ok", source: "alpaca_corporate_actions", as_of: now, splits: [], daily: {}, dividends: "unsupported", dividends_note: "", warnings: [] },
      fills_truncated: false, issue: more ? { code: "pending", message: "History is still loading.", retry_at: Math.floor(Date.now() / 1000) + 1 } : null } });
  });
  await page.route(`**/api/backend/charts/journal/trades/${TRADE}`, (route) => route.fulfill({ json: { ...CARD, fill: null } }));
  return { calls, release: () => release() };
}

test("a past trade's chart centres once its candles arrive, while older candles and warmup still load", async ({ page }) => {
  await registerCharts(page);
  const now = Math.floor(Date.now() / 1000);
  const { calls } = await slowPastPages(page, now, { rounds: 30, short: true });
  await page.goto(`/charts?symbol=NVDA&from=${ENTRY}&to=${EXIT}&trade=${TRADE}`);
  await expect(page.getByRole("status", { name: "Past trade view" })).toBeVisible();
  // Today's load had started; the trade's own page (ending that day, 20:00 New York) replaces it.
  await expect.poll(() => calls.some((c) => c.interval === "5m" && !c.continuation && c.before === Date.parse("2026-07-15T01:00:00Z") / 1000)).toBe(true);
  expect(calls.some((c) => c.interval === "5m" && !c.continuation && c.before > EXIT + 86400)).toBe(true);
  await expect.poll(async () => { const range = await visible(page); return !!range && range.from <= ENTRY && range.to >= EXIT; }).toBe(true);
  // Still loading: the jump did not wait for the last page.
  expect(calls.filter((c) => c.interval === "5m" && c.continuation === "5m:30")).toHaveLength(0);
  // Older candles keep arriving underneath without moving the view off the trade.
  await expect.poll(() => calls.filter((c) => c.interval === "5m" && c.continuation).length).toBeGreaterThanOrEqual(2);
  const range = (await visible(page))!;
  expect(range.from <= ENTRY && range.to >= EXIT).toBe(true);
});

for (const move of ["End", "a scroll"]) {
  test(`a past trade's chart the trader moves before its candles arrive stays where they put it (${move})`, async ({ page }) => {
    await registerCharts(page);
    const now = Math.floor(Date.now() / 1000);
    const { calls, release } = await slowPastPages(page, now, { hold: 15000, rounds: 1 });
    await page.goto(`/charts?symbol=NVDA&from=${ENTRY}&to=${EXIT}&trade=${TRADE}`);
    await expect(page.getByRole("status", { name: "Past trade view" })).toBeVisible();
    await expect(page.getByTestId("canvas-main")).toBeVisible();
    await expect.poll(() => calls.some((c) => c.interval === "5m" && !c.continuation)).toBe(true);
    if (move === "End") await page.keyboard.press("End");
    else {
      const box = (await page.getByTestId("canvas-main").boundingBox())!;
      await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
      await page.mouse.wheel(-120, 0);
    }
    release();
    // The page holding the trade arrives and finishes; this chart stays on today's candles.
    await expect.poll(() => calls.some((c) => c.interval === "5m" && c.continuation === "5m:1")).toBe(true);
    await page.waitForTimeout(800);
    const range = (await visible(page))!;
    expect(range.to).toBeGreaterThan(now - 7 * 86400);
    expect(range.from).toBeGreaterThan(EXIT);
  });
}

test.describe("phone", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true });
  test("the trade card is a bottom sheet at 390px", async ({ page }) => {
    const now = Math.floor(Date.now() / 1000);
    await page.route("**/api/backend/charts/workspace?**", (route) => route.fulfill({ json: workspace(route.request().url(), now) }));
    await page.route("**/api/backend/charts/history?**", (route) => route.fulfill({ status: 503, json: { detail: { message: "History unavailable" } } }));
    await page.route(`**/api/backend/charts/journal/trades/${TRADE}`, (route) => route.fulfill({ json: { ...CARD, fill: null } }));
    await page.goto(`/charts?symbol=MRVL&from=${ENTRY}&to=${EXIT}&trade=${TRADE}`);
    const sheet = page.getByRole("dialog", { name: "Trade card" });
    await expect(sheet).toContainText("Still open");
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    // History that cannot load says so; the banner still offers the way back.
    await page.keyboard.press("Escape");
    await expect(sheet).toHaveCount(0);
    await expect(page.getByRole("status", { name: "Past trade view" }).getByRole("button", { name: "Back to live" })).toBeVisible();
  });
});

test("a seeded trade's page links to the chart, and the real journal route fills its card", async ({ page }) => {
  await page.goto("/trades");
  await page.locator('tbody a[href^="/trades/"]').first().click();
  const link = page.getByRole("link", { name: "Open on chart" });
  await expect(link).toBeVisible();
  const href = new URL((await link.getAttribute("href"))!, "http://x");
  const id = href.searchParams.get("trade")!;
  expect(page.url()).toContain(id);
  expect(Number(href.searchParams.get("from"))).toBeGreaterThan(1_600_000_000);
  const card = await (await page.request.get(`/api/backend/charts/journal/trades/${id}`)).json() as TradeCardData;
  expect(card.trade?.id).toBe(id);
  expect(card.trade?.ticker).toBe(href.searchParams.get("symbol"));
  expect(["current", "stale", "missing"]).toContain(card.path?.state);

  const now = Math.floor(Date.now() / 1000);
  await page.route("**/api/backend/charts/workspace?**", (route) => route.fulfill({ json: workspace(route.request().url(), now) }));
  await page.route("**/api/backend/charts/history?**", (route) => route.fulfill({ status: 503, json: { detail: { message: "History unavailable" } } }));
  await link.click();
  await expect(page.getByRole("dialog", { name: "Trade card" })).toContainText(card.trade!.contract);
});

// ---- C3.6: a plan linked to the trade it was for, and capture coverage, on the e2e backend ----

/** A New York wall clock, as the journal stores fill times. */
const newYorkWall = (at: Date) => new Intl.DateTimeFormat("sv-SE", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" }).format(at).replace(" ", "T");

/**
 * A fill written straight into the scratch e2e database (or removed again), then trades rebuilt, as an import would.
 * This helper keeps direct database mutations scoped to the scratch e2e
 * database. Browser server processes also receive a disposable manual-fill
 * backup path, so API behavior can be tested without using developer state.
 * The `seed:` key is the seeder's own, so the next run clears it.
 */
function journalScript(lines: string[], args: Record<string, string>) {
  const backend = path.resolve(__dirname, "../../backend");
  const venv = path.join(backend, ".venv", "bin", "python");
  const url = `sqlite:///${path.join(backend, "data", "e2e_seed.db")}`;
  const script = [
    "import json, sys, uuid", "from datetime import datetime", "from sqlalchemy import delete", "from sqlmodel import Session, create_engine",
    "from app.models import Fill, TradeFill", "from app.routers.fills import _rebuild_trades",
    "a = json.loads(sys.argv[1])", "engine = create_engine(a['url'])",
    "with Session(engine) as s:", ...lines.map((line) => `    ${line}`),
    "    s.commit()", "    _rebuild_trades(s, 'e2e')", "    s.commit()",
  ].join("\n");
  execFileSync(existsSync(venv) ? venv : "python3", ["-c", script, JSON.stringify({ url, ...args })], { cwd: backend, env: { ...process.env, DATABASE_URL: url } });
}
const addFill = ({ account, ticker, at, key }: { account: string; ticker: string; at: string; key: string }) => journalScript([
  "s.add(Fill(id=uuid.uuid4(), account_id=uuid.UUID(a['account']), ticker=a['ticker'], instrument_type='stock', side='buy', contracts=10, price=50, executed_at=datetime.fromisoformat(a['at']), raw_email_id=a['key']))",
], { account, ticker, at, key });
const removeFill = (key: string) => journalScript([
  "ids = [f.id for f in s.exec(Fill.__table__.select().where(Fill.raw_email_id == a['key'])).all()]",
  "s.exec(delete(TradeFill).where(TradeFill.fill_id.in_(ids)))", "s.exec(delete(Fill).where(Fill.id.in_(ids)))",
], { key });

test("a saved plan, then a fill: the suggested link is confirmed by hand and the trade shows the plan and its coverage", { tag: "@captures" }, async ({ page, request }) => {
  const CAPTURES = "/api/backend/charts/captures";
  // A symbol of its own each run: plans from earlier runs stay in this database.
  const symbol = `LK${Date.now().toString(36).toUpperCase().slice(-5)}`;
  const setup: CaptureSetup = await (await request.put(`${CAPTURES}/setup`, { data: { default_account_id: (await (await request.get(`${CAPTURES}/setup`)).json()).accounts[0].id } })).json();
  const account = setup.default_account_id!;
  const key = `seed:e2e-link-${Date.now()}`;
  // Counting starts before the plan, so the trade is in it.
  await request.put(`${CAPTURES}/tracking`, { data: { on: true, accounts: [account] } });
  try {
    const now = Math.floor(Date.now() / 1000);
    await page.route("**/api/backend/charts/workspace?**", (route) => route.fulfill({ json: workspace(route.request().url(), now) }));
    await page.goto("/charts");
    await page.getByLabel("Chart symbol").fill(symbol);
    await page.getByLabel("Chart symbol").press("Enter");
    await expect(page.getByRole("region", { name: new RegExp(`${symbol} 5m chart`) })).toHaveCount(1);
    await page.getByRole("button", { name: "Plan trade" }).click();
    const sheet = page.getByRole("dialog", { name: "Plan trade" });
    await sheet.getByRole("button", { name: "Buy stock" }).click();
    await sheet.getByRole("button", { name: /Discretionary/ }).click();
    await sheet.getByLabel("Plan note").fill("Long the reclaim of yesterday's high");
    await sheet.getByRole("button", { name: "Save plan" }).click();
    await expect(sheet).toHaveCount(0);
    await expect(page.getByRole("region", { name: "Saved plan" })).toContainText(`${symbol} · Buy stock`);

    // The fill arrives later: an entry two minutes after the plan.
    addFill({ account, ticker: symbol, at: newYorkWall(new Date(Date.now() + 120_000)), key });
    await page.reload();
    const strip = page.getByRole("region", { name: "Saved plan" });
    // Plans from earlier runs of this database may wait too; this one is among them.
    await expect(strip).toContainText(/needs? linking/);
    await strip.getByRole("button", { name: "Needs linking" }).click();
    const panel = page.getByRole("dialog", { name: "Needs linking" });
    await expect(panel.getByRole("region", { name: "Plan coverage" })).toContainText("0 of 1 recorded trades");
    await expect(panel.getByRole("region", { name: "Plan coverage" })).toContainText("1 needs linking");
    const plan = panel.getByRole("article", { name: new RegExp(`${symbol} · Buy stock`) });
    await expect(plan).toContainText(`${symbol} stock`);
    await expect(plan).toContainText("Before entry");
    // Nothing is linked until the user says so.
    let mine = (await (await request.get(`${CAPTURES}?limit=100`)).json()).captures.find((row: Capture) => row.underlying === symbol) as Capture;
    expect(mine.link).toBeNull();
    await plan.getByRole("button", { name: "Link" }).first().click();
    await expect(panel.getByRole("region", { name: "Plan coverage" })).toContainText("1 of 1 recorded trades");
    await expect(panel.getByRole("region", { name: "Plan coverage" })).toContainText("(1 discretionary)");
    await expect(plan).toHaveCount(0); // linked, so no longer waiting
    mine = (await (await request.get(`${CAPTURES}?limit=100`)).json()).captures.find((row: Capture) => row.underlying === symbol) as Capture;
    expect(mine.link && !mine.link.unresolved && mine.link.timing).toBe("pre_entry");
    await page.screenshot({ path: test.info().outputPath("needs-linking.png") });
    await panel.getByRole("button", { name: "Close needs linking" }).click();
    await expect(strip).toContainText("Before entry");

    // The trade page reads the plan as it was saved, with its timing.
    await page.goto(`/trades/${mine.link!.trade_id}`);
    const saved = page.getByRole("region", { name: "Pre-trade plan" });
    await expect(saved).toContainText("Long the reclaim of yesterday's high");
    await expect(saved).toContainText("Discretionary: no explicit plan was recorded.");
    await expect(saved).toContainText("Before entry");
    const review: CaptureReview = await (await request.get(`${CAPTURES}/review`)).json();
    expect(review.summary?.confirmed).toBe(1);
  } finally {
    // Leave the shared e2e database as the seed made it: no extra trade, and no link left to go unresolved.
    const rows: Capture[] = (await (await request.get(`${CAPTURES}?limit=100`)).json()).captures;
    for (const row of rows.filter((other) => other.underlying === symbol && other.link)) await request.post(`${CAPTURES}/${row.id}/unlink`);
    removeFill(key);
    await request.put(`${CAPTURES}/tracking`, { data: { on: false } });
  }
});

// Holding context reuses stored chart positions and one selected trade card.
// No mark lookup, journal mutation, or new alert is needed.
test("holding context selects a contract, preserves partial-exit units and refreshes closed or failed records", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const now = Math.floor(Date.now() / 1000);
  await page.route("**/api/backend/charts/workspace?**", (route) => route.fulfill({ json: workspace(route.request().url(), now, { positions: POSITIONS }) }));
  let response = { ...CARD, trade: { ...CARD.trade!, id: "o1" } };
  let fail = false;
  const reads: string[] = [];
  await page.route("**/api/backend/charts/journal/trades/*", (route) => {
    reads.push(route.request().method());
    return fail ? route.fulfill({ status: 503, json: { detail: "unavailable" } }) : route.fulfill({ json: response });
  });
  let marks = 0;
  await page.route("**/api/backend/charts/journal/trades/*/mark", (route) => { marks++; return route.fulfill({ status: 503 }); });
  // The selected trade's one record (trader_context): the same "Since you entered" block the Copilot desk shows.
  await page.route("**/api/backend/charts/journal/positions/MRVL/context", (route) => route.fulfill({ json: { state: "ok",
    as_of: new Date(now * 1000).toISOString(), symbol: "MRVL", units: "", positions: [{ trade_id: "o1", symbol: "MRVL", contract: "MRVL 1/15/27 95C",
      thesis: { source: "plan_sheet", label: "Breakout", text: "Holds the 92 shelf into the custom-silicon update", text_is_guess: false,
        direction: "long", horizon: "swing", invalidation: null, time_stop: null, revisions: [] },
      alerts: [], decisions: [{ at: null, text: "Holding: plan intact" }],
      since_entry: { as_of: new Date(now * 1000).toISOString(), lines: [
        { key: "underlying", state: "ok", text: "MRVL 94.10 · +2.30% since entry (91.99) · the plan names no invalidation", as_of: new Date(now * 1000).toISOString(), source: "quote (≤60 s cache); entry: fill context (alpaca_sip)" },
        { key: "group", state: "unavailable", text: "unavailable: Only entries from today's regular session are supported; overnight positions are unavailable", as_of: null, source: "Radar since-entry" },
      ] } }] } }));
  await page.goto("/charts?symbol=MRVL");
  const info = page.getByRole("region", { name: "Symbol info", exact: true });
  await info.getByRole("tab", { name: "Overview", exact: true }).click();
  const holding = info.getByRole("region", { name: "Holding context", exact: true });
  await holding.getByRole("button", { name: /Holding context/ }).click();
  expect(reads).toEqual([]);
  await expect(holding).toContainText("2 recorded option trades");
  await expect(holding.getByTestId("holding-details")).toHaveCount(0);
  await holding.getByRole("combobox").selectOption("o1");
  await expect(holding).toContainText("Remaining premium paid$310.00"); // one left, not original two or x100 again
  await expect(holding).toContainText("Realized on recorded exits$110.00");
  await expect(holding).toContainText("not live broker holdings");
  await expect(holding).toContainText("Holding horizon: unspecified");
  const since = holding.getByRole("region", { name: "Since you entered" });
  await expect(since).toContainText("Charts plan: Holds the 92 shelf into the custom-silicon update");
  await expect(since).toContainText("MRVL 94.10 · +2.30% since entry (91.99)");
  await expect(since.locator("li[data-state=unavailable]")).toContainText("overnight positions are unavailable");
  await expect(since).toContainText("Your decisions: Holding: plan intact");
  await expect(holding).toContainText("Expiration: 2027-01-15");
  await expect(holding.getByRole("link", { name: "Trade details", exact: true })).toHaveAttribute("href", "/trades/o1");
  await holding.getByText("Saved plan & reference", { exact: true }).click();
  await expect(holding).toContainText("Linked plans unavailable");
  await holding.getByRole("button", { name: /Holding context/ }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: test.info().outputPath("holding-context-desktop.png") });
  fail = true;
  await holding.getByRole("button", { name: "Refresh recorded details" }).click();
  await expect(holding.getByRole("alert")).toContainText("Holding details unavailable");
  await expect(holding).not.toContainText("$310.00");
  fail = false;
  response = { ...response, trade: { ...response.trade, status: "closed" }, position: null };
  await holding.getByRole("button", { name: "Refresh recorded details" }).click();
  await expect(holding).toContainText("No remaining open position is recorded");
  expect(marks).toBe(0);
  expect(reads.every((method) => method === "GET")).toBe(true);
  expect(errors).toEqual([]);
});

test("holding context on phone distinguishes short credit and missing cost, and does not carry a selection to another symbol", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const now = Math.floor(Date.now() / 1000);
  await page.route("**/api/backend/charts/workspace?**", (route) => route.fulfill({ json: workspace(route.request().url(), now, { positions: POSITIONS.map((p) => p.trade_id === "o2" ? { ...p, direction: "short" } : p) }) }));
  await page.route("**/api/backend/charts/journal/trades/*", (route) => route.fulfill({ json: {
    ...CARD, trade: { ...CARD.trade!, id: "o2", direction: "short", contract: "MRVL 1/15/27 90P", option_type: "put", strike: 90 },
    position: { open: 1, avg_cost: null, realized: 0 }, plans: [],
  } }));
  await page.goto("/charts?symbol=MRVL");
  await page.getByRole("button", { name: "Watchlist", exact: true }).click();
  const info = page.getByRole("region", { name: "Symbol info", exact: true });
  await info.getByRole("button", { name: "MRVL symbol info" }).click();
  await info.getByRole("tab", { name: "Overview", exact: true }).click();
  const holding = info.getByRole("region", { name: "Holding context", exact: true });
  await holding.getByRole("button", { name: /Holding context/ }).click();
  await holding.getByRole("combobox").selectOption("o2");
  await expect(holding).toContainText("Remaining entry premium receivedUnavailable");
  await expect(holding).not.toContainText("Remaining premium paid");
  await holding.getByText("Saved plan & reference", { exact: true }).click();
  await expect(holding).toContainText("No linked plan");
  await holding.getByRole("link", { name: "Trade details", exact: true }).scrollIntoViewIfNeeded();
  await expect(holding.getByRole("link", { name: "Trade details", exact: true })).toBeInViewport();
  expect(await holding.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
  await holding.getByRole("button", { name: /Holding context/ }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: test.info().outputPath("holding-context-phone.png") });
  await page.getByRole("button", { name: "Close watchlist" }).click();
  await page.getByRole("textbox", { name: "Chart symbol" }).fill("NVDA");
  await page.getByRole("textbox", { name: "Chart symbol" }).press("Enter");
  await page.getByRole("button", { name: "Watchlist", exact: true }).click();
  await expect(info).toContainText("NVDA symbol info");
  await expect(info.getByTestId("holding-details")).toHaveCount(0);
});

test("holding context keeps linked plan timing and saved source, and ignores a late response for a previous contract", async ({ page }) => {
  const now = Math.floor(Date.now() / 1000);
  await page.route("**/api/backend/charts/workspace?**", (route) => route.fulfill({ json: workspace(route.request().url(), now, { positions: POSITIONS.map((p) => p.trade_id === "o2" ? { ...p, account: "Brokerage", last4: "1234", contract: "MRVL 1/15/27 110C" } : p) }) }));
  const plan: Capture = {
    id: "plan-holding", client_id: "plan-holding", received_at: ENTRY + 60, client_captured_at: ENTRY + 60,
    account_id: "acct", account_label: "Roth", underlying: "MRVL", side: "buy_calls", instrument: "option", mode: "template",
    template_id: "rebound", template_revision: 1, setup_label: "Rebound", wording: "AI names recovering together", note: null,
    strike: 110, expiration: "2027-01-15", quantity: 2, context_state: "captured",
    context: { state: "captured", symbol: "MRVL", panel: "main", interval: "5m", session: "regular", visible_range: null,
      last_candle: { time: ENTRY, close: 98 }, price: { value: 98, source: "alpaca_sip", at: ENTRY, stale: true },
      basis: null, levels: [], drawings: [], auto_levels: [], captured_at: ENTRY + 60 },
    image: { state: "saved", note: null, bytes: 120 }, audio: null, transcript: null, not_taken_at: null, notes: [],
    link: { id: "link", method: "manual", linked_at: ENTRY + 120, unlinked_at: null, trade_id: "o2", contract: "MRVL call", entry_time: ENTRY,
      entry_time_reliable: true, status: "open", timing: "retrospective" },
  };
  let release!: () => void;
  const pending = new Promise<void>((resolve) => { release = resolve; });
  let firstStarted = false;
  let firstFinished = false;
  await page.route("**/api/backend/charts/journal/trades/o1", async (route) => {
    firstStarted = true;
    await pending;
    await route.fulfill({ json: { ...CARD, trade: { ...CARD.trade!, id: "o1" } } });
    firstFinished = true;
  });
  await page.route("**/api/backend/charts/journal/trades/o2", (route) => route.fulfill({ json: {
    ...CARD, trade: { ...CARD.trade!, id: "o2", account: { name: "Brokerage", last4: "1234" } },
    position: { open: 3, avg_cost: 0, realized: -20 }, plans: [plan],
  } }));
  await page.goto("/charts?symbol=MRVL");
  const info = page.getByRole("region", { name: "Symbol info", exact: true });
  await info.getByRole("tab", { name: "Overview", exact: true }).click();
  const holding = info.getByRole("region", { name: "Holding context", exact: true });
  await holding.getByRole("button", { name: /Holding context/ }).click();
  await holding.getByRole("combobox").selectOption("o1");
  await expect.poll(() => firstStarted).toBe(true);
  await holding.getByRole("combobox").selectOption("o2");
  await expect(holding).toContainText("Brokerage · 1234");
  await expect(holding).toContainText("Remaining premium paid$0.00");
  release();
  await expect.poll(() => firstFinished).toBe(true);
  await expect(holding).toContainText("Brokerage · 1234");
  await expect(holding).not.toContainText("$310.00");
  await holding.getByText("Saved plan & reference", { exact: true }).click();
  await expect(holding).toContainText("After entry (retrospective)");
  await expect(holding).toContainText("AI names recovering together");
  await expect(holding).toContainText("stale when saved");
  await expect(holding.getByRole("link", { name: "Chart when saved" })).toHaveAttribute("href", /plan-holding\/image$/);
  await holding.getByRole("button", { name: "Compare stock, group & market" }).click();
  await expect(info.getByRole("group", { name: "Peers", exact: true })).toBeInViewport();
});

for (const phone of [false, true]) test(`since-entry holding context ${phone ? 'phone' : 'desktop'} refreshes safely and stays scoped to selected contract`, async ({ page }) => {
  if (phone) await page.setViewportSize({ width: 390, height: 844 });
  const now = Math.floor(Date.now() / 1000);
  await page.route("**/api/backend/charts/workspace?**", (route) => route.fulfill({ json: workspace(route.request().url(), now, { positions: POSITIONS }) }));
  await page.route("**/api/backend/charts/journal/trades/*", (route) => route.fulfill({ json: { ...CARD, trade: { ...CARD.trade!, id: route.request().url().split('/').pop() }, plans: [] } }));
  let fail = false, closed = false;
  const reads: string[] = [];
  await page.route("**/api/backend/radar/groups/compare?**", (route) => {
    const id = new URL(route.request().url()).searchParams.get('trade_id');
    if (!id) return route.fulfill({ json: { symbol: 'MRVL', state: 'off', rows: [], groups: [], reason: 'No peer feed' } });
    reads.push(id);
    if (fail) return route.fulfill({ status: 503 });
    return route.fulfill({ json: {
      symbol: 'MRVL', state: closed ? 'insufficient' : 'partial', reason: closed ? 'Since-entry context requires a recorded open option trade.' : 'One peer is missing.',
      group: { name: 'Semiconductors', members: ['MRVL', 'NVDA', 'AMD'] }, groups: [], live: true,
      source: 'Recorded quotes', universe_version: 'radar-universe-v2', recorded_versions: ['radar-universe-v1'],
      entry: { trade_id: id, recorded_at: '2026-10-22T14:00:00Z', baseline_at: closed ? null : '2026-10-22T14:01:00Z', baseline_delay_seconds: 60 },
      window: closed ? null : { start: '2026-10-22T14:01:00Z', end: '2026-10-22T14:10:00Z' },
      coverage: closed ? null : { peers_up: 0, peers_down: 1, peers_available: 1, peers_total: 2, recorded_minutes: 9, expected_minutes: 10 },
      rows: closed ? [] : ['MRVL', 'QQQ', 'SPY', 'NVDA', 'AMD'].map((symbol, i) => ({ symbol, role: i === 0 ? 'selected' : i < 3 ? 'benchmark' : 'peer', change_pct: i === 4 ? null : -2.34, reason: i === 4 ? 'No eligible baseline' : null, start: null, end: null })),
    } });
  });
  await page.goto('/charts?symbol=MRVL');
  if (phone) {
    await page.getByRole('button', { name: 'Watchlist', exact: true }).click();
    await page.getByRole('button', { name: 'MRVL symbol info' }).click();
  }
  const info = page.getByRole('region', { name: 'Symbol info', exact: true });
  await info.getByRole('tab', { name: 'Overview', exact: true }).click();
  const holding = info.getByRole('region', { name: 'Holding context', exact: true });
  await holding.getByRole('button', { name: /Holding context/ }).click();
  await holding.getByRole('combobox').selectOption('o1');
  const entry = holding.getByRole('region', { name: 'Since first recorded entry', exact: true });
  await expect(entry).toBeVisible();
  expect(reads).toEqual([]);
  await entry.getByRole('button', { name: 'Since first recorded entry' }).click();
  await expect(entry).toContainText('−2.34%');
  await expect(entry).toContainText('1/2 peers available');
  await expect(entry).toContainText('60s after recorded entry');
  await entry.getByText('Peer changes & observation times').click();
  await expect(entry).toContainText('No eligible baseline');
  expect(await entry.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  await entry.getByRole('button', { name: 'Since first recorded entry' }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: test.info().outputPath(`since-entry-${phone ? 'phone' : 'desktop'}.png`) });
  fail = true;
  await entry.getByRole('button', { name: 'Refresh since-entry context' }).click();
  await expect(entry.getByRole('alert')).toContainText('Previous values hidden');
  await expect(entry).not.toContainText('−2.34%');
  fail = false; closed = true;
  await entry.getByRole('button', { name: 'Refresh since-entry context' }).click();
  await expect(entry).toContainText('requires a recorded open option');
  await expect(entry).not.toContainText('−2.34%');
  await holding.getByRole('combobox').selectOption('o2');
  await expect(entry.getByRole('button', { name: 'Since first recorded entry' })).toHaveAttribute('aria-expanded', 'false');
  expect(reads.every(id => id === 'o1')).toBe(true);
  await entry.getByRole('button', { name: 'Since first recorded entry' }).click();
  await expect.poll(() => reads.at(-1)).toBe('o2');
});

for (const phone of [false, true]) test(`context shortcuts preserve holding selection ${phone ? "phone" : "desktop"}`, async ({ page }) => {
  if (phone) await page.setViewportSize({ width: 390, height: 844 });
  await page.addInitScript(() => localStorage.setItem("tradejournal.charts.symbol-info.tab.v1", "News"));
  const now = Math.floor(Date.now() / 1000);
  await page.route("**/api/backend/charts/workspace?**", route => route.fulfill({ json: workspace(route.request().url(), now, { positions: POSITIONS }) }));
  const reads: string[] = [];
  await page.route("**/api/backend/charts/journal/trades/*", route => {
    reads.push(route.request().url());
    return route.fulfill({ json: { ...CARD, trade: { ...CARD.trade!, id: "o1" }, plans: [] } });
  });
  await page.goto("/charts?symbol=MRVL");
  const shortcuts = page.getByRole("group", { name: "Chart context shortcuts" });
  const jump = shortcuts.getByRole("button", { name: "Holding context", exact: true });
  if (phone) await page.getByRole("button", { name: "More chart controls" }).click();
  await expect(jump).toBeInViewport();
  if (!phone) await page.getByRole("button", { name: "Watchlist", exact: true }).click();
  await jump.click();
  const holding = page.getByRole("region", { name: "Holding context", exact: true });
  await expect(holding.getByRole("button", { name: /Holding context/ })).toBeFocused();
  await expect(holding.getByRole("combobox")).toHaveValue("");
  expect(reads).toEqual([]);
  await holding.getByRole("combobox").selectOption("o1");
  await expect(holding).toContainText("Remaining premium paid$310.00");
  await page.screenshot({ path: test.info().outputPath(`context-shortcuts-${phone ? "phone" : "desktop"}.png`) });
  if (!phone) {
    await shortcuts.getByRole("button", { name: "Peers", exact: true }).click();
    await expect(page.getByRole("group", { name: "Peers", exact: true })).toBeInViewport();
    await jump.click();
    await expect(holding.getByRole("combobox")).toHaveValue("o1");
    expect(reads).toHaveLength(1);
  }
  if (phone) {
    await holding.getByRole("button", { name: "Compare stock, group & market" }).click();
    await expect(page.getByRole("group", { name: "Peers", exact: true })).toBeInViewport();
    await page.getByRole("button", { name: "Close watchlist" }).click();
    await page.getByRole("button", { name: "More chart controls" }).click();
  }
  await expect(shortcuts).toBeInViewport();
  await page.screenshot({ path: test.info().outputPath(`context-shortcuts-toolbar-${phone ? "phone" : "desktop"}.png`) });
});
