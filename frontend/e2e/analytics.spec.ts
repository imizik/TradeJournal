import { expect, test } from "@playwright/test";

import { analyticsTradePage } from "../components/AnalyticsExplorer";

test("a retained trade opens on its new page when another close changes its position", () => {
  const trades = Array.from({ length: 25 }, (_, i) => ({ id: String(i) }));
  expect(analyticsTradePage(trades, "24", 0, 25)).toBe(0);
  expect(analyticsTradePage([{ id: "new" }, ...trades], "24", 0, 25)).toBe(1);
  expect(analyticsTradePage(trades, "gone", 1, 25)).toBe(0);
});

const API = `http://127.0.0.1:${Number(process.env.E2E_BACKEND_PORT || 8099)}`;

test("phone drill-down keeps the group, trade and return visible together", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/analytics");
  const breakdown = page.getByRole("table", { name: "Analytics breakdown" });
  const group = breakdown.getByRole("row").filter({ hasText: "NVDA" });
  await group.scrollIntoViewIfNeeded();
  await expect(group.getByText("Small sample")).toBeVisible();
  await expect(group).toContainText("1 trade · 1 entry day");
  await expect(group.getByText("+$1,300.00", { exact: true }).filter({ visible: true })).toBeInViewport({ ratio: 1 });
  await group.getByText("Group metrics").click();
  await expect(group.getByText("Profit factor")).toBeVisible();
  await group.getByRole("button", { name: "NVDA" }).click();
  await expect(page).toHaveURL(/group=NVDA/);
  const trades = page.getByRole("table", { name: "Analytics trades" });
  const row = trades.getByRole("row").filter({ hasText: "NVDA" });
  await expect(row.getByRole("link")).toBeInViewport({ ratio: 1 });
  await expect(row.getByText(/\+\$1,300\.00/)).toBeInViewport({ ratio: 1 });
  await expect(row.getByText("Roth IRA").filter({ visible: true })).toBeVisible();
  await row.getByText("Trade times").click();
  await expect(row.getByText(/10:15 AM ET/)).toBeVisible();
  for (const table of [breakdown, trades]) {
    expect(await table.evaluate(t => t.scrollWidth <= t.parentElement!.clientWidth)).toBe(true);
  }
  await page.screenshot({ path: test.info().outputPath("analytics-trade-phone.png") });
  await row.getByRole("link").click();
  await page.getByRole("link", { name: "Back to Ticker: NVDA" }).click();
  await expect(row).toHaveClass(/bg-primary\/10/);
});

test("analytics drills into groups and winning outliers", async ({ page }, testInfo) => {
  await page.goto("/analytics");
  await expect(page.getByRole("heading", { name: "Breakdown explorer" })).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath("analytics-desktop.png"), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: testInfo.outputPath("analytics-phone.png"), fullPage: true });
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.getByLabel("Sort by").selectOption("count");
  await page.getByLabel("Minimum trades").selectOption("10");
  await page.getByLabel("Minimum trades").selectOption("1");
  const breakdown = page.getByRole("table", { name: "Analytics breakdown" });
  await breakdown.getByRole("button", { name: "NVDA", exact: true }).click();
  await expect(page).toHaveURL(/group=NVDA/);
  await expect(page.getByRole("heading", { name: "Ticker: NVDA", exact: true })).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/\/analytics\?sort=count&minimum=1$/);
  await expect(page.getByRole("heading", { name: "Trades in this selection", exact: true })).toBeVisible();
  await expect(page.getByLabel("Sort by")).toHaveValue("count");
  await expect(page.getByLabel("Minimum trades")).toHaveValue("1");
  await page.goForward();
  await expect(page).toHaveURL(/group=NVDA/);
  await expect(page.getByRole("heading", { name: "Ticker: NVDA", exact: true })).toBeVisible();
  const trades = page.getByRole("table", { name: "Analytics trades" });
  await expect(trades.locator("tbody tr")).toHaveCount(1);
  await expect(trades.getByRole("link", { name: "NVDA", exact: true })).toBeVisible();
  await expect(trades.getByRole("link", { name: "TSLA", exact: true })).toHaveCount(0);
  await trades.getByRole("link", { name: "NVDA", exact: true }).click();
  await expect(page).toHaveURL(/\/trades\/[0-9a-f-]+\?/);
  await page.getByRole("link", { name: "Back to Ticker: NVDA", exact: true }).click();
  await expect(page).toHaveURL(/\/analytics\?.*#trades$/);
  await expect(page.getByRole("heading", { name: "Ticker: NVDA", exact: true })).toBeVisible();
  await expect(page.getByLabel("Sort by")).toHaveValue("count");
  await expect(page.getByLabel("Minimum trades")).toHaveValue("1");
  await expect(trades.getByRole("link", { name: "TSLA", exact: true })).toHaveCount(0);
  const inspected = new URL(page.url()).searchParams.get("trade");
  await expect(page.locator(`#analytics-trade-${inspected}`)).toHaveClass(/bg-primary\/10/);
  await page.getByRole("button", { name: "Show all selected trades" }).click();
  await expect(trades.getByRole("link", { name: "TSLA", exact: true })).toBeVisible();

  await page.getByRole("button", { name: "Inspect winners" }).first().click();
  await expect(page.getByRole("heading", { name: "Best 1 winning trades" })).toBeVisible();
  await expect(trades.locator("tbody tr")).toHaveCount(1);
  await expect(trades.getByRole("link", { name: "NVDA", exact: true })).toBeVisible();
});

test("phone filters keep the applied scope readable and the chart in reach", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/analytics");
  const filters = page.getByRole("button", { name: "Filters", exact: true });
  await expect(filters).toHaveAttribute("aria-expanded", "false");
  await expect(page.getByRole("img", { name: "Cumulative closed-trade P&L by trading day" })).toBeInViewport({ ratio: 1 });
  await filters.click();
  await page.getByLabel("Instrument", { exact: true }).selectOption("stock");
  await page.getByRole("button", { name: "Apply filters" }).click();
  await expect(page).toHaveURL(/instrument_type=stock/);
  await expect(page.getByText("All accounts · Stocks · All dates")).toBeVisible();
  await filters.click();
  await expect(page.getByLabel("Instrument", { exact: true })).toHaveValue("stock");
  await page.getByRole("link", { name: "Reset", exact: true }).click();
  await expect(page.getByText("All accounts · All instruments · All dates")).toBeVisible();
});

test("date, exact account, and instrument filters affect the same population", async ({ page, request }) => {
  const response = await request.get(`${API}/stats/analytics`);
  expect(response.ok()).toBeTruthy();
  const all = await response.json();
  const nvda = all.trades.find((trade: { ticker: string }) => trade.ticker === "NVDA");
  const day = nvda.closed_at.slice(0, 10);
  await page.goto("/analytics");
  await page.getByLabel("Closed from", { exact: true }).fill(day);
  await page.getByLabel("Closed through", { exact: true }).fill(day);
  await page.getByLabel("Account", { exact: true }).selectOption(nvda.account_id);
  await page.getByLabel("Instrument", { exact: true }).selectOption("option");
  await page.getByRole("button", { name: "Apply filters" }).click();
  await expect(page).toHaveURL(new RegExp(`start=${day}.*end=${day}.*account_id=${nvda.account_id}.*instrument_type=option`));
  const expected = await (await request.get(`${API}/stats/analytics?start=${day}&end=${day}&account_id=${nvda.account_id}&instrument_type=option`)).json();
  await expect(page.getByLabel("Data coverage")).toContainText(`${expected.summary.pnl_count} of ${expected.summary.count}`);
  const links = page.getByRole("table", { name: "Analytics trades" }).locator("tbody a");
  await expect(links).toHaveCount(expected.trades.length);
  for (const trade of expected.trades) {
    const link = page.locator(`table[aria-label="Analytics trades"] a[href^="/trades/${trade.id}?"]`);
    await expect(link).toBeVisible();
    await expect(link).toHaveAttribute("href", new RegExp(`^/trades/${trade.id}\\?returnTo=`));
  }
  await page.getByRole("link", { name: "Reset", exact: true }).click();
  await expect(page).toHaveURL(/\/analytics$/);
  await expect(page.getByLabel("Data coverage")).toContainText(`${all.summary.pnl_count} of ${all.summary.count}`);
});

test("group selection, sample filters, and empty results stay honest", async ({ page }) => {
  await page.goto("/analytics");
  await page.getByLabel("Group by", { exact: true }).selectOption("repeat_entry");
  const breakdown = page.getByRole("table", { name: "Analytics breakdown" });
  await expect(breakdown.getByRole("button", { name: "First entry time", exact: true })).toBeVisible();
  await page.getByLabel("Minimum trades", { exact: true }).selectOption("20");
  await expect(breakdown).toContainText("No groups match this selection and minimum sample.");
  await expect(page.getByLabel("Data coverage")).toContainText("3 of 3");
  await page.getByLabel("Minimum trades", { exact: true }).selectOption("1");
  await page.getByLabel("Group by", { exact: true }).selectOption("tag");
  await expect(breakdown.getByRole("button", { name: "Untagged", exact: true })).toBeVisible();
  await page.goto("/analytics?group=ARCHIVED&page=9");
  await expect(page.getByRole("heading", { name: "Ticker: ARCHIVED" })).toBeVisible();
  await expect(page.getByRole("table", { name: "Analytics trades" })).toContainText("No closed trades in this selection.");
  await page.goto("/analytics?page=9");
  await expect(page.getByRole("table", { name: "Analytics trades" }).getByRole("link")).toHaveCount(3);
  await page.goto("/analytics?start=2099-01-01");
  await expect(page.getByLabel("Data coverage")).toContainText("0 of 0");
  await expect(page.getByRole("table", { name: "Analytics trades" })).toContainText("No closed trades in this selection.");
  await expect(page.getByText("No priced closed trades in this selection.", { exact: true })).toBeVisible();
});

test("invalid filter combinations have a recoverable error", async ({ page }) => {
  await page.goto("/analytics?start=2026-09-02&end=2026-09-01");
  await expect(page.getByRole("alert").filter({ hasText: "Check your filters" })).toBeVisible();
  await page.getByRole("link", { name: "Reset", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Breakdown explorer" })).toBeVisible();
});

test("a date range is one tap and keeps the other filters", async ({ page }) => {
  await page.goto("/analytics?instrument_type=option&end=2020-01-01");
  const ranges = page.getByRole("navigation", { name: "Date range" });
  await expect(ranges.locator('[aria-current="true"]')).toHaveCount(0);
  await ranges.getByRole("link", { name: "This year" }).click();
  await expect(page).toHaveURL(/\/analytics\?instrument_type=option&start=\d{4}-01-01$/);
  await expect(ranges.locator('[aria-current="true"]')).toHaveText("This year");
  await ranges.getByRole("link", { name: "All", exact: true }).click();
  await expect(page).toHaveURL(/\/analytics\?instrument_type=option$/);
});
