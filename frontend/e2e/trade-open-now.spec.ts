import { expect, test, type Page } from "@playwright/test";

// An open position's trade page (docs/copilot-lab.md § The desk): the desk's own figures for it, P&L now, today's move and
// the cut line, over the contract's chart; its journal figures alone when the desk has none. Every number is invented.
type SeedTrade = { id: string; ticker: string; status: string; instrument_type: string };

async function openOption(page: Page, book: object | null) {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route("**/copilot/status", route => route.fulfill({ json: {
    enabled: true, backend: "fake", evidence: "live", model: "fake-scripted", effort: "medium", fallbacks: false, key_configured: false,
    plan_configured: false, tools: [], capabilities: { copilot_alerts: true },
    limits: { max_rounds: 4, max_tool_calls: 8, tool_timeout_s: 10, turn_timeout_s: 120, turn_budget_usd: 0.25 } } }));
  const trades = await (await page.request.get("/api/backend/trades?status=open")).json() as SeedTrade[];
  const trade = trades.find(t => t.instrument_type === "option")!;
  const row = { key: `trade:${trade.id}`, group: "watch", symbol: trade.ticker, title: `${trade.ticker} 230C`, instrument: `${trade.ticker} 230C`,
    status: { text: "Open", tone: "muted" }, investigation_id: null, trade_id: trade.id, radar_event_id: null, meter: null, changed_at: null, book };
  await page.route("**/copilot/desk/threads", route => route.fulfill({ json: { as_of: "2026-11-13T16:00:00Z", quotes_at: null, quote_issue: null,
    day: { phase: "closed", need_you: 0, streak: null }, sections: { positions: "ok" }, plans: [], robinhood: { state: "off" }, threads: book ? [row] : [] } }));
  await page.goto(`/trades/${trade.id}`);
  return trade;
}

test("an open position shows its P&L now, today's move, the cut line and the way to sell it", async ({ page }) => {
  await openOption(page, { usd: -346, pct: -47.9, expiry: "2027-01-15", days_held: 1, track: null, state: "no_plan", stop_pct: null, live: "matched",
    mark: 94, quantity: 4, day_change: -120, cut_line: 126, robinhood_url: "https://robinhood.com/options/chains/XYZ", tick: null });
  const now = page.getByTestId("trade-now");
  await expect(now).toContainText("−$346");
  await expect(now).toContainText("today −$120");
  await expect(now).toContainText("Now $0.94 · past your cut $1.26");
  await expect(page.getByTestId("trade-robinhood")).toHaveAttribute("href", "https://robinhood.com/options/chains/XYZ");
  expect((await page.getByTestId("trade-robinhood").boundingBox())!.height).toBeGreaterThanOrEqual(44);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});

test("with no desk row the page says there is no live price and keeps the journal's figures", async ({ page }) => {
  await openOption(page, null);
  await expect(page.getByText("No live price", { exact: true })).toBeVisible();
  await expect(page.getByTestId("trade-size")).toContainText("left");
  await expect(page.getByTestId("trade-now")).toHaveCount(0);
});

test("a trimmed position off the live feed keeps its cut line, its trims and the broker warning", async ({ page }) => {
  await page.route("**/api/backend/trades/*", async route => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...await response.json(), realized_pnl: 85 } });
  });
  await openOption(page, { usd: null, pct: null, expiry: "2027-01-15", days_held: 1, track: null, state: "no_plan", stop_pct: null, live: "not_on_robinhood",
    mark: null, quantity: 4, day_change: null, cut_line: 126, robinhood_url: null, tick: null });
  await expect(page.getByTestId("trade-now")).toContainText("Cut $1.26");
  await expect(page.getByTestId("trade-now")).toContainText("Not on Robinhood");
  const summary = page.getByRole("region", { name: "Trade Summary" });
  await expect(summary).toContainText(/Already realized from trims \+?\$85/);
  await expect(summary).toContainText("Journal fills may lag the broker.");
});
