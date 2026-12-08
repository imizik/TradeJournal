import { expect, test, type Page } from "@playwright/test";

// The desk Feed's Market › Crowd pick (docs/copilot-lab.md § Crowd tape): StockTwits, /biz/, Bluesky and Telegram posts newest first,
// only behind its own pick, with source picks and My tickers. Every route is stubbed; every post is invented.
const ON = {
  enabled: true, backend: "fake", evidence: "live", model: "fake-scripted", effort: "medium", fallbacks: false, key_configured: false,
  plan_configured: false, tools: [], capabilities: { copilot_alerts: true },
  limits: { max_rounds: 4, max_tool_calls: 8, tool_timeout_s: 10, turn_timeout_s: 120, turn_budget_usd: 0.25 },
};
// Friday November 13, 2026, 8:40 in New York: before the open.
const NOW = new Date("2026-11-13T13:40:00Z");
const epoch = (iso: string) => Date.parse(iso) / 1000;
const THREADS = {
  as_of: "2026-11-13T16:00:00Z", quotes_at: null, quote_issue: null, day: { phase: "regular", need_you: 0, streak: null },
  sections: { positions: "ok" }, plans: [], robinhood: { state: "off" }, threads: [],
};
const FUTURES = { source: "Yahoo, delayed ~10 min", rows: [
  { symbol: "ES", last: 6012.5, previous_close: 5990, change_pct: 0.38, at: epoch("2026-11-13T13:30:00Z") },
  { symbol: "NQ", last: 21050.25, previous_close: 21100.75, change_pct: -0.24, at: epoch("2026-11-13T13:31:00Z") }] };
const SESSION: Record<string, unknown> = {
  as_of: "2026-11-13T13:40:00Z", now: epoch("2026-11-13T13:40:00Z"), day: "2026-11-13", phase: "pre",
  open: epoch("2026-11-13T14:30:00Z"), close: epoch("2026-11-13T21:00:00Z"), events: [], time_stops: [], pings: null,
  prep: { at: epoch("2026-11-13T13:35:00Z"), line: "Gap up on chips.", lines: ["Gap up on chips.", "NBIS flat premarket."], fallback: true, path: null },
  indices: [{ symbol: "SPY", last: 650, change_pct: 0.31 }], quote_issue: null, realized_today: 0, sections: {}, futures: FUTURES,
};
type Row = { id: string; name: string; state: string; line: string; last_at: number | null; affects: string; fix: unknown };
const row = (id: string, name: string, state: string, line: string, fix: unknown = null): Row =>
  ({ id, name, state, line, last_at: epoch("2026-11-13T15:58:00Z"), affects: `${name} affects this.`, fix });
const LIVE: Row[] = [
  row("robinhood", "Robinhood", "live", "Live · read 10:59"),
  row("prices", "Prices", "live", "Live"),
  row("chatter", "Chatter", "live", "Live · read 10:54"),
  row("tradingview", "TradingView", "quiet", "No alerts today · last Thu 15:42"),
  row("gmail", "Fill emails", "live", "Live · last email 10:19"),
  row("radar", "Radar", "live", "Recording · pass 10:59"),
  row("budget", "Copilot budget", "live", "$2.40 left of $4.00 today"),
];
const health = (sources: Row[]) => ({
  as_of: "2026-11-13T16:00:00Z", now: epoch("2026-11-13T16:00:00Z"), phase: "regular",
  overall: sources.some(s => ["stale", "down", "low"].includes(s.state)) ? "bad" : sources.some(s => s.state === "unknown") ? "unknown" : "ok", sources,
});

const post = (id: string, source: string, crowd: string, at: string, text: string, extra: Record<string, unknown> = {}) => ({
  id, source, at: epoch(at), has_time: true, symbol: null, text, detail: null, publisher: source, url: `https://crowd.example/${id}`, href: null,
  investigation_id: null, radar_event_id: null, setup: null, plan: null, mine: false, upcoming: false, chatter: true, crowd, mood: null, symbols: [],
  ...extra });
const CROWD = { state: "on", sources: { Bluesky: "on", StockTwits: "on", "/biz/": "unavailable" },
  items: [
    post("stocktwits:1", "StockTwits", "stocktwits", "2026-11-13T13:39:00Z", "$NBIS loading more here", { symbol: "NBIS", symbols: ["NBIS"], mine: true, mood: "Bullish", detail: "Bullish · @bull1" }),
    post("bluesky:3k", "Bluesky", "bluesky", "2026-11-13T13:30:00Z", "futures green, puts r fuk", { detail: "@ape.bsky.social" }),
    post("biz:9", "/biz/", "biz", "2026-11-13T13:20:00Z", "NVDA to the moon tomorrow", { symbol: "NVDA", symbols: ["NVDA"] }),
    post("stocktwits:2", "StockTwits", "stocktwits", "2026-11-13T13:10:00Z", "$SPY rolling over", { symbol: "SPY", symbols: ["SPY"], mood: "Bearish", detail: "Bearish · @bear1" }),
  ] };
const NEWS = { id: "news:1", source: "News", at: epoch("2026-11-13T13:00:00Z"), has_time: true, symbol: null, text: "Futures edge higher before data",
  detail: null, publisher: "Benzinga", url: "https://news.example/n", href: null, investigation_id: null, radar_event_id: null, setup: null,
  plan: null, mine: false, upcoming: false };

type Seen = string[];
const session = { body: SESSION };
const feed: { crowd: unknown } = { crowd: CROWD };
async function open(page: Page, first: unknown, { width = 1440, height = 900, status = 200, path = "/copilot-lab" } = {}) {
  const answer = { body: first, status };
  const reads: Record<string, () => { status: number; body: unknown }> = {
    "/copilot/desk/threads": () => ({ status: 200, body: THREADS }),
    "/copilot/desk/session": () => ({ status: 200, body: session.body }),
    "/copilot/desk/watching": () => ({ status: 200, body: { state: "ok", symbols: [], count: 0, max: 30, imported_at: null, robinhood: "off", levels: {}, setups: {} } }),
    "/copilot/desk/sparks": () => ({ status: 200, body: { as_of: "2026-11-13T16:00:00Z", spy_change_pct: 0.4, rows: {} } }),
    "/copilot/desk/feed": () => ({ status: 200, body: { as_of: "2026-11-13T13:40:00Z", now: epoch("2026-11-13T13:40:00Z"), day: "2026-11-13", total: 1, sources: {}, unavailable: [], items: [NEWS], crowd: feed.crowd } }),
    "/copilot/investigations": () => ({ status: 200, body: { investigations: [] } }),
    "/copilot/tickets": () => ({ status: 200, body: { plans: [] } }),
    "/copilot/exposure": () => ({ status: 200, body: { line: null } }),
    "/copilot/desk/health": () => ({ status: answer.status, body: answer.body }),
  };
  const seen: Seen = [];
  await page.setViewportSize({ width, height });
  await page.clock.install({ time: NOW });
  page.on("request", request => {
    const url = new URL(request.url());
    if (url.pathname.startsWith("/api/backend/")) seen.push(url.pathname.replace(/^\/api\/backend/, ""));
  });
  await page.route("**/api/backend/**", route => route.fulfill({ status: 404, json: { detail: "Not in this test." } }));
  await page.route("**/copilot/status", route => route.fulfill({ json: ON }));
  for (const [path, read] of Object.entries(reads)) {
    await page.route(url => url.pathname.endsWith(path), route => { const r = read(); return route.fulfill({ status: r.status, json: r.body }); });
  }
  await page.route("**/copilot/desk/minute?*", route => {
    const answers = new URL(route.request().url()).searchParams.getAll("read").map(target => {
      const read = reads[target.split("?")[0]];
      return read ? read() : { status: 404, body: { detail: "Not in this test." } };
    });
    return route.fulfill({ json: { reads: answers } });
  });
  await page.goto(path);
  if (width >= 768) await expect(page.getByTestId("desk-book")).toBeVisible();
  return { seen, answer };
}

test("Market › Crowd shows the tape newest first, apart from News & calendar, with source picks and My tickers", async ({ page }) => {
  feed.crowd = CROWD;
  await open(page, health(LIVE));
  await page.getByRole("tab", { name: "Feed" }).click();
  const panel = page.getByTestId("desk-feed");
  await panel.getByRole("button", { name: "Market", exact: true }).click();
  await expect(panel.getByTestId("feed-item")).toHaveCount(1); // News & calendar: no crowd rows
  await expect(panel.getByTestId("crowd-item")).toHaveCount(0);
  await panel.getByRole("button", { name: "Crowd", exact: true }).click();
  const rows = panel.getByTestId("crowd-item");
  await expect(rows).toHaveCount(4);
  await expect(rows.first()).toContainText("$NBIS loading more here");
  await expect(rows.first().getByTestId("crowd-mood")).toHaveText("Bullish");
  await expect(rows.first()).toHaveAttribute("data-mine", "true");
  await expect(panel.getByRole("button", { name: "Plan it" })).toHaveCount(0);
  await expect(panel.getByTestId("feed-crowd-note")).toContainText("/biz/ could not be read");
  if (process.env.CROWD_SHOT) await page.screenshot({ path: process.env.CROWD_SHOT });
  const picks = panel.getByRole("group", { name: "Crowd source" });
  await picks.getByRole("button", { name: /^StockTwits/ }).click();
  await expect(rows).toHaveCount(2);
  await picks.getByRole("button", { name: /^All/ }).click();
  await panel.getByTestId("crowd-mine").click();
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText("NBIS");
  // Mine and All never carry the crowd
  await panel.getByRole("button", { name: "Mine", exact: true }).click();
  await expect(panel.getByTestId("crowd-item")).toHaveCount(0);
  await panel.getByRole("button", { name: "All", exact: true }).click();
  await expect(panel.getByText("$NBIS loading more here")).toHaveCount(0);
});

test("no Crowd pick while the tape has nothing", async ({ page }) => {
  feed.crowd = { state: "not set up", sources: {}, items: [] };
  await open(page, health(LIVE));
  await page.getByRole("tab", { name: "Feed" }).click();
  const panel = page.getByTestId("desk-feed");
  await panel.getByRole("button", { name: "Market", exact: true }).click();
  await expect(panel.getByRole("button", { name: "Crowd", exact: true })).toHaveCount(0);
});

test("the tape fits a phone", async ({ page }) => {
  feed.crowd = CROWD;
  await open(page, health(LIVE), { width: 390, height: 844 });
  await page.getByTestId("desk-top-more").click();
  await page.getByTestId("desk-top-feed").click();
  const panel = page.getByTestId("desk-feed");
  await panel.getByRole("button", { name: "Market", exact: true }).click();
  await panel.getByRole("button", { name: "Crowd", exact: true }).click();
  await expect(panel.getByTestId("crowd-item")).toHaveCount(4);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
  if (process.env.CROWD_PHONE_SHOT) await page.screenshot({ path: process.env.CROWD_PHONE_SHOT });
});
