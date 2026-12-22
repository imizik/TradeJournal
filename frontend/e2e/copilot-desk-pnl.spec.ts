import { expect, test, type Page } from "@playwright/test";

// Closed P&L by day, week, month and year on the desk (docs/copilot-lab.md § The desk): the figures, the account's
// Webull-free drawer they open, and nothing at all when the read fails. Every number is invented.
const TRADE = (id: string, account_id: string, closed_at: string, realized_pnl: number, pnl_pct: number) => ({ id, account_id, ticker: "XYZ",
  instrument_type: "option", option_type: "call", strike: 100, expiration: "2026-11-20", contracts: 2, avg_entry_premium: 100, avg_exit_premium: 110,
  total_premium_paid: 200, realized_pnl, pnl_pct, hold_duration_mins: 30, entry_time_bucket: null, expired_worthless: false, opened_at: closed_at,
  closed_at, status: "closed", ai_review: null });

async function open(page: Page, width: number, fail = false) {
  await page.clock.setFixedTime(new Date("2026-11-12T16:00:00Z")); // a Thursday
  await page.setViewportSize({ width, height: 900 });
  await page.route("**/copilot/status", route => route.fulfill({ json: {
    enabled: true, backend: "fake", evidence: "live", model: "fake-scripted", effort: "medium", fallbacks: false, key_configured: false,
    plan_configured: false, tools: [], capabilities: { copilot_alerts: true },
    limits: { max_rounds: 4, max_tool_calls: 8, tool_timeout_s: 10, turn_timeout_s: 120, turn_budget_usd: 0.25 } } }));
  await page.route("**/copilot/desk/pnl", route => fail ? route.fulfill({ status: 500, json: {} }) : route.fulfill({ json: { today: "2026-11-12", days: [
    ["2025-12-31", "••1111", 9000, 1, 1], ["2026-02-03", "••1111", -400, 3, 0], ["2026-11-02", "••2222", 50, 1, 1], ["2026-11-09", "••1111", 120, 2, 1]] } }));
  await page.route(url => url.pathname.endsWith("/trades"), route => route.fulfill({ json: [
    TRADE("t1", "a1", "2026-11-10T10:00:00", 120, 0.18), TRADE("t2", "a1", "2026-02-03T10:00:00", -45, -0.2), TRADE("t3", "w1", "2026-11-10T11:00:00", 7000, 3)] }));
  await page.route(url => url.pathname.endsWith("/accounts"), route => route.fulfill({ json: [
    { id: "a1", name: "Invented", type: "roth", broker: null }, { id: "w1", name: "Other", type: "webull_pending", broker: "webull" }] }));
  await page.goto("/copilot-lab");
  if (width < 768) await page.getByTestId("desk-view-book").click();
}

for (const width of [1440, 390]) {
  test(`closed today, week, month and year, and the trades behind one at ${width}px`, async ({ page }) => {
    await open(page, width);
    const shown = (period: string) => page.getByTestId(`pnl-${period}`).filter({ visible: true });
    await expect(shown("day")).toHaveText("Closed today$0");
    await expect(shown("week")).toHaveText("Week+$120");
    await expect(shown("month")).toHaveText("Month+$170");
    await expect(shown("year")).toHaveText("Year−$230"); // last year's close is not in it
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    await shown("month").click();
    const journal = page.getByTestId("desk-journal");
    await expect(journal.getByRole("tab", { name: /^Month/ })).toHaveAttribute("aria-selected", "true");
    await expect(journal.getByRole("tab", { name: /^Month/ })).toContainText("+$120"); // Webull left out, as on the desk
    await expect(journal.getByRole("region", { name: "Closed trades", exact: true }).getByRole("link")).toHaveCount(1);
    await expect(journal.getByRole("region", { name: "Closed trades", exact: true })).toContainText("+18%");
    await journal.getByRole("tab", { name: /^Year/ }).click();
    await expect(journal.getByText("2 closed · 1 green")).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  });
}

test("a failed read shows no figures, never zeros", async ({ page }) => {
  await open(page, 1440, true);
  await expect(page.getByTestId("desk-book")).toBeVisible();
  await expect(page.getByTestId("pnl-periods")).toHaveCount(0);
});
