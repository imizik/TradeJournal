import { expect, test } from "@playwright/test";
import type { Account, Fill, Trade } from "../lib/api";
import { accountLabel, filterTradesByAccount } from "../lib/tradeFilters";
import { money, wallClockET } from "../lib/format";
import { newYorkSeconds } from "../lib/chartJournal";
import { recordedSize } from "../lib/dashboard";

const API = `http://127.0.0.1:${Number(process.env.E2E_BACKEND_PORT || 8099)}`;

test("only recorded lots establish the remainder, including an add after a trim", () => {
  const accounts: Account[] = ["1234", "5678"].map(last4 => ({ last4, name: "Individual", type: "individual", id: last4 }));
  expect(accounts.map(a => accountLabel(a, accounts))).toEqual(["Individual ••1234", "Individual ••5678"]);
  const trade = { account_id: "1234", status: "open", contracts: 1.5, avg_exit_premium: 12 } as Trade;
  const fills = ["buy", "sell", "buy"].map((side, i) => ({ side, contracts: [1.5, 1, .25][i], price: 12,
    account_id: trade.account_id, id: String(i), executed_at: `2026-07-02T10:0${i}:00` } as Fill));
  expect(recordedSize(trade, fills)).toEqual({ opened: 1.75, trimmed: 1, left: .75 });
  expect(recordedSize(trade, [])).toBeNull();
  expect(recordedSize(trade, [fills[0]])).toBeNull();
  expect(recordedSize(trade, [fills[0], { ...fills[1], account_id: "5678" }])).toBeNull();
});

test("journal timestamps use identical punctuation on server and phone", () => {
  expect(wallClockET("2026-06-22T10:15:00", { year: true })).toBe("Jun 22, 2026, 10:15 AM ET");
  expect(wallClockET("2026-06-22T04:05:09Z", { seconds: true })).toBe("Jun 22, 12:05:09 AM ET");
  expect(wallClockET("2026-06-22T16:05:09Z")).toBe("Jun 22, 12:05 PM ET");
  expect(wallClockET("invalid")).toBe("—");
});

test("summer and winter wall clocks agree with the chart and explicit instants", () => {
  for (const [day, hour] of [["2026-07-02", 14], ["2026-12-08", 15]] as const) {
    const local = `${day}T10:01:23`;
    const instant = `${day}T${hour}:01:23Z`;
    expect(wallClockET(local, { seconds: true })).toContain("10:01:23 AM ET");
    expect(wallClockET(instant, { seconds: true })).toBe(wallClockET(local, { seconds: true }));
    expect(newYorkSeconds(local)).toBe(Date.parse(instant) / 1000);
  }
});

for (const timezoneId of ["America/Los_Angeles", "UTC", "America/New_York"]) {
  test.describe(`Trade times from ${timezoneId}`, () => {
    test.use({ timezoneId });
    test("the same fill retains its ET time across a trade, edit, chart link and daily review", async ({ page, request }) => {
      const trades: Trade[] = await (await request.get(`${API}/trades?ticker=AAPL`)).json();
      const trade = trades.find(t => t.contracts === 1)!;
      const [fill]: Fill[] = await (await request.get(`${API}/trades/${trade.id}/fills`)).json();
      const day = fill.executed_at.slice(0, 10);
      const stamp = /10:00:00 AM ET/;
      await page.goto("/fills");
      const row = page.getByRole("row").filter({ has: page.getByLabel(`View fill ${fill.id}`) });
      await expect(row).toContainText(stamp);
      await page.goto(`/trades/${trade.id}`);
      await expect(page.getByRole("region", { name: "Trade Summary" })).toContainText(stamp);
      const fillLink = page.locator(`#fills a[href^="/fills/${fill.id}"]`);
      await expect(fillLink).toContainText(stamp);
      const chart = page.getByRole("link", { name: "Open on chart" });
      const from = newYorkSeconds(fill.executed_at);
      await expect(chart).toHaveAttribute("href", new RegExp(`from=${from}&`));
      await fillLink.click();
      await expect(page.getByLabel("Approx Time (ET)")).toHaveValue("10:00");
      await expect(chart).toHaveAttribute("href", new RegExp(`from=${from}&.*fill=${fill.id}`));
      await page.goto(`/daily/${day}`);
      const dayFill = page.locator("#trades li").filter({ has: page.locator(`a[href^="/fills/${fill.id}"]`) }).first();
      await dayFill.locator("summary").click();
      await expect(dayFill.locator(`a[href^="/fills/${fill.id}"]`)).toContainText(stamp);
      await expect(dayFill.locator(`a[href^="/fills/${fill.id}"]`)).toBeVisible();
    });
  });
}

test("phone positions show the account and the quantity left in the journal", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/dashboard");
  const active = page.getByRole("region", { name: "Active Options" });
  const position = active.getByRole("row").filter({ hasText: "Roth IRA" });
  await expect(position.getByText("230C", { exact: false })).toBeVisible();
  await expect(position.getByText("6 left")).toBeVisible();
  await expect(active.getByText("Individual")).toBeVisible();
  expect(await active.evaluate(el => el.querySelector("table")!.scrollWidth <= el.clientWidth)).toBe(true);
  await page.goto("/trades?status=open&ticker=AAPL");
  const table = page.getByRole("table");
  const roth = table.getByRole("row").filter({ hasText: "Roth IRA" });
  await expect(roth.getByText("Roth IRA", { exact: true }).filter({ visible: true })).toBeVisible();
  await expect(roth.getByText("6 left", { exact: true })).toBeInViewport({ ratio: 1 });
  await expect(roth).toContainText("+$400");
  await expect(table.getByRole("row").filter({ hasText: "Individual" }).getByText("1 left", { exact: true }).filter({ visible: true })).toBeVisible();
  await page.screenshot({ path: test.info().outputPath("positions-phone.png") });
  await roth.getByRole("link").click();
  await expect(page.getByTestId("trade-account")).toHaveText("Roth IRA");
  await expect(page.getByTestId("trade-size")).toContainText("6 contracts left");
  await expect(page.getByTestId("trade-size")).toContainText("10 opened · 4 trimmed");
  const trade = page.getByRole("region", { name: "Trade Summary" });
  await expect(trade.getByText("$200.00", { exact: true })).toBeVisible();
  await expect(trade.getByText("$300.00", { exact: true })).toBeVisible();
  await expect(trade.getByText("$2,000.00", { exact: true })).toBeVisible();
  await page.screenshot({ path: test.info().outputPath("trade-size-phone.png") });
  await trade.getByRole("link", { name: "Fill timeline" }).click();
  await expect(page.locator("#fills").getByRole("heading", { name: "Fill Timeline" })).toBeInViewport();
  await page.goto("/trades?ticker=RNXT");
  await page.getByRole("link", { name: "RNXT", exact: true }).click();
  await expect(page.getByTestId("trade-size")).toContainText("450 shares left");
  await expect(page.getByText("Entry cost", { exact: true })).toBeVisible();
  await expect(page.getByText("Expired Worthless")).toHaveCount(0);
  await page.route("**/trades/*/fills", route => route.fulfill({ json: [] }));
  await page.reload();
  await expect(page.getByTestId("trade-size")).toContainText("Remaining size unavailable");
});

test("the phone day list fits the contract, account, realized and unrealized results", async ({ page, request }) => {
  const trades: Trade[] = await (await request.get(`${API}/trades?ticker=AAPL`)).json();
  const trade = trades.find(t => t.contracts === 10)!;
  const day = `/daily/${trade.opened_at.slice(0, 10)}`;
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(day);
  await page.locator('a[href="#trades"]').click();
  const list = page.getByRole("region", { name: "Trades" });
  const row = list.locator("ul").first().locator("> li").filter({ hasText: "Roth IRA" });
  await expect(row.getByRole("link", { name: "AAPL" })).toBeInViewport({ ratio: 1 });
  await expect(row.getByText("+$600.00", { exact: true })).toBeVisible();
  await expect(row.getByText("Unrealized now")).toBeVisible();
  await expect(row.getByText("+$400.00", { exact: true })).toBeVisible();
  await expect(row).toContainText("Roth IRA · open · 6 left · 10 opened · 4 trimmed");
  // Each trade shows once, with its fills folded inside it.
  await expect(row.getByText(/9:45:00 AM ET/)).toBeHidden();
  await row.getByText(/^\S*\d+ fills$/).click();
  await expect(row.getByText(/9:45:00 AM ET/)).toBeVisible();
  expect(await list.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  await page.screenshot({ path: test.info().outputPath("day-trades-phone.png") });
  await row.getByRole("link", { name: "AAPL" }).click();
  await expect(page.getByRole("link", { name: "Back to Daily Review" })).toHaveAttribute("href", day);
});

test("the trades list opens on what is held, then each day's closes with that day's total", async ({ page, request }) => {
  const trades: Trade[] = await (await request.get(`${API}/trades`)).json();
  const closed = trades.filter(t => t.status !== "open" && t.closed_at);
  const day = closed.map(t => t.closed_at!.slice(0, 10)).sort().at(-1)!;
  const total = closed.filter(t => t.closed_at!.startsWith(day)).reduce((sum, t) => sum + t.realized_pnl!, 0);
  await page.goto("/trades");
  const heads = page.locator('th[scope="rowgroup"]');
  await expect(heads.first()).toContainText("Open now");
  await expect(heads.nth(1).getByRole("link")).toHaveAttribute("href", `/daily/${day}`);
  await expect(heads.nth(1).locator("xpath=following-sibling::td")).toHaveText(`Realized ${money(total, { signed: true, cents: false })}`);
  // A sort is a flat list, largest first; a third press brings the days back.
  const sort = page.getByRole("button", { name: /^Realized P&L/ });
  await sort.click();
  await expect(heads).toHaveCount(0);
  await expect(page.getByRole("columnheader", { name: /Realized/ })).toHaveAttribute("aria-sort", "descending");
  await sort.click();
  await expect(page.getByRole("columnheader", { name: /Realized/ })).toHaveAttribute("aria-sort", "ascending");
  await sort.click();
  await expect(heads.first()).toContainText("Open now");
});

test("same-type accounts stay isolated by ID while legacy type links include both", () => {
  const accountMap = { first: { type: "individual" }, second: { type: "individual" } };
  const trades = [{ account_id: "first", ticker: "AAPL" }, { account_id: "second", ticker: "MSFT" }];
  expect(filterTradesByAccount(trades, accountMap, "first").map((trade) => trade.ticker)).toEqual(["AAPL"]);
  expect(filterTradesByAccount(trades, accountMap, undefined, "individual").map((trade) => trade.ticker)).toEqual(["AAPL", "MSFT"]);
});

for (const width of [390, 1440]) {
  test(`trade filters survive status changes and a detail round trip at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/trades?ticker=AAPL");
    const openFilter = page.getByRole("link", { name: /^open$/i });
    expect((await openFilter.boundingBox())?.height).toBeGreaterThanOrEqual(36);
    const pnlHeader = page.getByRole("columnheader", { name: /P&L/ }).first();
    const pnlSort = pnlHeader.getByRole("button", { name: /P&L/ });
    await pnlSort.focus();
    await page.keyboard.press("Enter");
    await expect(pnlHeader).toHaveAttribute("aria-sort", "descending");
    await page.keyboard.press("Enter");
    await expect(pnlHeader).toHaveAttribute("aria-sort", "ascending");
    await expect(page.getByLabel("Ticker", { exact: true })).toHaveValue("AAPL");
    await page.getByLabel("Ticker", { exact: true }).fill("RNXT");
    await expect(page).toHaveURL(/ticker=RNXT/);
    await expect(page.getByRole("table").getByRole("link", { name: "AAPL", exact: true })).toHaveCount(0);
    await page.goto("/trades?ticker=AAPL");
    await page.getByRole("link", { name: /^open$/i }).click();
    await expect(page).toHaveURL(/ticker=AAPL/);
    await expect(page.getByRole("table").getByRole("link", { name: "RNXT", exact: true })).toHaveCount(0);
    const individual = page.getByRole("link", { name: "Individual", exact: true });
    await expect(individual).toHaveAttribute("href", /account_id=/);
    const accountId = new URL((await individual.getAttribute("href"))!, "http://localhost").searchParams.get("account_id");
    await individual.click();
    await page.getByRole("link", { name: /^option$/i }).click();
    const filtered = new URL(page.url());
    expect(Object.fromEntries(filtered.searchParams)).toEqual({ status: "open", type: "option", account_id: accountId ?? "", ticker: "AAPL" });
    const returnTo = filtered.pathname + filtered.search;
    const row = page.getByRole("table").getByRole("link", { name: "AAPL", exact: true });
    await expect(row).toHaveCount(1);
    await row.click();
    const back = page.getByRole("link", { name: "Back", exact: true });
    await expect(back).toHaveAttribute("href", returnTo);
    await back.click();
    await expect(page).toHaveURL(filtered.href);
    await expect(page.getByRole("table").getByRole("link")).toHaveCount(1);
    await page.screenshot({ path: test.info().outputPath(`trades-filter-return-${width === 390 ? "phone" : "desktop"}.png`) });

    // Unfiltered entry keeps the familiar Back to Trades destination.
    await page.goto("/trades");
    await page.getByRole("table").getByRole("link", { name: "AAPL", exact: true }).first().click();
    await expect(page.getByRole("link", { name: "Back to Trades", exact: true })).toHaveAttribute("href", "/trades");

    await page.goto("/trades?account=individual");
    await expect(page.getByRole("table").getByRole("link", { name: "AAPL", exact: true })).toBeVisible();
  });
}

test("the trade page names no account until the accounts load, and says so when they cannot", async ({ page }) => {
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route(url => url.pathname.endsWith("/accounts"), async route => { await held; await route.fallback(); });
  await page.goto("/trades/00000000-0000-0000-0000-5eedf111000a");
  await expect(page.getByRole("heading", { level: 1, name: /RCAT/ })).toBeVisible();
  await expect(page.getByTestId("trade-account")).toHaveCount(0);
  await expect(page.getByText("Unknown account")).toHaveCount(0);
  release();
  await expect(page.getByTestId("trade-account")).toHaveText("Roth IRA");
  await page.unroute(url => url.pathname.endsWith("/accounts"));
  await page.route(url => url.pathname.endsWith("/accounts"), route => route.fulfill({ status: 503 }));
  await page.reload();
  await expect(page.getByTestId("trade-account")).toHaveText("Account unavailable");
  await expect(page.getByText("Unknown account")).toHaveCount(0);
});
