import { expect, test, type Page } from "@playwright/test";

// The pre-market futures line (docs/copilot-lab.md § The desk): before the open, ES and NQ from Yahoo's delayed quotes
// above the morning brief, each against the prior close, with the oldest quote's time and the source; also in the status
// line's market words. Nothing when the session read has none. Every route is stubbed; every number is invented.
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

type Seen = string[];
const session = { body: SESSION };
async function open(page: Page, first: unknown, { width = 1440, height = 900, status = 200 } = {}) {
  const answer = { body: first, status };
  const reads: Record<string, () => { status: number; body: unknown }> = {
    "/copilot/desk/threads": () => ({ status: 200, body: THREADS }),
    "/copilot/desk/session": () => ({ status: 200, body: session.body }),
    "/copilot/desk/watching": () => ({ status: 200, body: { state: "ok", symbols: [], count: 0, max: 30, imported_at: null, robinhood: "off", levels: {}, setups: {} } }),
    "/copilot/desk/sparks": () => ({ status: 200, body: { as_of: "2026-11-13T16:00:00Z", spy_change_pct: 0.4, rows: {} } }),
    "/copilot/desk/feed": () => ({ status: 200, body: { as_of: "2026-11-13T16:00:00Z", now: epoch("2026-11-13T16:00:00Z"), day: "2026-11-13", total: 0, sources: {}, unavailable: [], items: [] } }),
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
  await page.goto("/copilot-lab");
  await expect(page.getByTestId("desk-book")).toBeVisible();
  return { seen, answer };
}

test("before the open the desk shows ES and NQ above the morning brief", async ({ page }) => {
  session.body = SESSION;
  await open(page, health(LIVE));
  const line = page.getByTestId("futures-line");
  await expect(line).toBeVisible();
  await expect(line).toContainText("ES +0.38%");
  await expect(line).toContainText("NQ −0.24%");
  await expect(line).toContainText("8:30 ET · Yahoo, delayed ~10 min"); // the older quote's time
  await expect(line.getByTitle("ES 6,012.50 · prior close 5,990.00")).toBeVisible();
  await expect(page.getByTestId("desk-status-line")).toHaveAttribute("title", /Pre-market 8:40 ET · SPY \+0\.31% · ES \+0\.38% NQ −0\.24%/);
  if (process.env.FUTURES_SHOT) await page.screenshot({ path: process.env.FUTURES_SHOT });
});

test("no futures line when the session read has none", async ({ page }) => {
  session.body = { ...SESSION, futures: null };
  await open(page, health(LIVE));
  await expect(page.getByTestId("morning-brief")).toBeVisible();
  await expect(page.getByTestId("futures-line")).toHaveCount(0);
});
