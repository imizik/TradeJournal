import { expect, test, type Page } from "@playwright/test";

// The desk Feed's Market › Macro pick (docs/copilot-lab.md § Macro news): the curated market and macro wire, one row
// per story with its outlets, only behind its own pick. Every route is stubbed; every headline is invented.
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

const MACRO = { state: "on", down: ["ft-markets"], as_of: epoch("2026-11-13T13:30:00Z"), items: [
  { id: "macro:s1", source: "Macro", at: epoch("2026-11-13T12:10:00Z"), has_time: true, symbol: null, text: "Fed officials signal a December cut as inflation cools", detail: "WSJ, Reuters +3 · Rates path into year end; yields and small caps move on it.",
  publisher: "WSJ", url: "https://news.example/s1", href: null, investigation_id: null, radar_event_id: null, setup: null, plan: null, mine: false,
  upcoming: false, chatter: true },
  { id: "macro:s2", source: "Macro", at: epoch("2026-11-13T11:40:00Z"), has_time: true, symbol: "NBIS", text: "Nebius signs a multiyear AI cloud deal", detail: "Bloomberg, CNBC · Your NBIS thesis: new contracted revenue.",
  publisher: "WSJ", url: "https://news.example/s2", href: null, investigation_id: null, radar_event_id: null, setup: null, plan: null, mine: false,
  upcoming: false, chatter: true },
  { id: "macro:s3", source: "Macro", at: epoch("2026-11-13T10:05:00Z"), has_time: true, symbol: null, text: "Oil slips as OPEC weighs higher output", detail: "CNBC, FT · Summary of the story.",
  publisher: "WSJ", url: "https://news.example/s3", href: null, investigation_id: null, radar_event_id: null, setup: null, plan: null, mine: false,
  upcoming: false, chatter: true }] };
const NEWS = { id: "news:1", source: "News", at: epoch("2026-11-13T13:00:00Z"), has_time: true, symbol: null, text: "Futures edge higher before data",
  detail: null, publisher: "Benzinga", url: "https://news.example/n", href: null, investigation_id: null, radar_event_id: null, setup: null,
  plan: null, mine: false, upcoming: false };

type Seen = string[];
const session = { body: SESSION };
const feed: { macro: unknown } = { macro: MACRO };
async function open(page: Page, first: unknown, { width = 1440, height = 900, status = 200, path = "/copilot-lab" } = {}) {
  const answer = { body: first, status };
  const reads: Record<string, () => { status: number; body: unknown }> = {
    "/copilot/desk/threads": () => ({ status: 200, body: THREADS }),
    "/copilot/desk/session": () => ({ status: 200, body: session.body }),
    "/copilot/desk/watching": () => ({ status: 200, body: { state: "ok", symbols: [], count: 0, max: 30, imported_at: null, robinhood: "off", levels: {}, setups: {} } }),
    "/copilot/desk/sparks": () => ({ status: 200, body: { as_of: "2026-11-13T16:00:00Z", spy_change_pct: 0.4, rows: {} } }),
    "/copilot/desk/feed": () => ({ status: 200, body: { as_of: "2026-11-13T13:40:00Z", now: epoch("2026-11-13T13:40:00Z"), day: "2026-11-13", total: 1, sources: {}, unavailable: [], items: [NEWS], macro: feed.macro } }),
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

test("Market › Macro shows one row per story with its outlets, apart from News & calendar", async ({ page }) => {
  feed.macro = MACRO;
  await open(page, health(LIVE));
  await page.getByRole("tab", { name: "Feed" }).click();
  const panel = page.getByTestId("desk-feed");
  await panel.getByRole("button", { name: "Market", exact: true }).click();
  await expect(panel.getByTestId("feed-item")).toHaveCount(1); // News & calendar: no macro rows
  await panel.getByRole("button", { name: "Macro", exact: true }).click();
  const rows = panel.getByTestId("feed-item");
  await expect(rows).toHaveCount(3);
  await expect(rows.first()).toContainText("Fed officials signal a December cut");
  await expect(rows.first()).toContainText("WSJ, Reuters +3 · Rates path into year end");
  await expect(rows.nth(1)).toContainText("NBIS");
  await expect(rows.first().getByRole("link", { name: /Read at WSJ/ })).toHaveAttribute("href", "https://news.example/s1");
  await expect(panel.getByRole("button", { name: "Plan it" })).toHaveCount(0);
  await expect(panel.getByTestId("feed-macro-note")).toContainText("1 feed could not be read.");
  if (process.env.MACRO_SHOT) await page.screenshot({ path: process.env.MACRO_SHOT });
});

test("no Macro pick while the wire has nothing", async ({ page }) => {
  feed.macro = { state: "not set up", down: [], items: [] };
  await open(page, health(LIVE));
  await page.getByRole("tab", { name: "Feed" }).click();
  const panel = page.getByTestId("desk-feed");
  await panel.getByRole("button", { name: "Market", exact: true }).click();
  await expect(panel.getByRole("button", { name: "Macro", exact: true })).toHaveCount(0);
});

for (const width of [1440, 390]) {
  test(`the digest ping's link (?feed=macro) opens the Feed on Market › Macro at ${width}px`, async ({ page }) => {
    feed.macro = MACRO;
    await open(page, health(LIVE), { width, path: "/copilot-lab?feed=macro" });
    const panel = page.getByTestId("desk-feed");
    await expect(panel.getByRole("button", { name: "Macro", exact: true })).toHaveAttribute("aria-pressed", "true");
    await expect(panel.getByTestId("feed-item")).toHaveCount(3);
    await expect(panel.getByTestId("feed-item").first()).toContainText("Fed officials signal a December cut");
  });
}
