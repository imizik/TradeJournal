import { expect, test, type Page, type Request } from "@playwright/test";

// A paper trade from the chart in three taps (docs/copilot-lab.md § Paper): the chart head's Paper opens the Chain with
// a tapped contract going straight to its paper confirm (on the laptop's Chart seat it moves to the Desk seat, where the
// Chain is), and nothing fills until Fill on paper. His open paper positions sit in the book under the real ones (and on
// the Chart seat's strip), with the cut line of a short-dated option. Every lab route is stubbed; invented numbers.
const ON = {
  enabled: true, backend: "fake", evidence: "live", model: "fake-scripted", effort: "medium", fallbacks: false, key_configured: false,
  plan_configured: false, tools: [], capabilities: { copilot_alerts: true },
  limits: { max_rounds: 4, max_tool_calls: 8, tool_timeout_s: 10, turn_timeout_s: 120, turn_budget_usd: 0.25 },
};
const NOW = new Date("2026-11-13T16:00:00Z"); // 11:00 New York
const at = (iso: string) => Date.parse(iso) / 1000;
const OCC = "NBIS261116C00100000";
const HELD = { key: "trade:33333333-3333-4333-8333-333333333333", group: "watch", symbol: "NBIS", title: "NBIS 11/20/26 105C", instrument: "11/20/26 105C",
  value: { text: "+$220.00", tone: "gain" }, status: { text: "On plan", tone: "muted" }, meter: null, investigation_id: null, trade_id: "33333333-3333-4333-8333-333333333333",
  radar_event_id: null, path: null, changed_at: null,
  book: { usd: 220, pct: 35.5, expiry: "2026-11-20", days_held: 1, track: null, state: "on_plan", planned: true, quantity: 2, mark: 420, live: "matched" } };
const DESK = {
  as_of: NOW.toISOString(), quotes_at: null, quote_issue: null, day: { phase: "regular", need_you: 0, streak: null }, sections: { positions: "ok" }, plans: [],
  threads: [HELD],
};
// A Monday call bought Friday at 3.40: its cut line is 2.38 (the server works it out), and the live tick (2.10) is under it.
const OPEN = {
  id: "11111111-1111-4111-8111-111111111111", symbol: "NBIS", instrument: "option", option_type: "call", expiry: "2026-11-16",
  label: "NBIS $100 Call 11/16/26", bias: "long", credit: false, width: null, multiplier: 100, quantity: 2, remaining: 2, per_share: -3.4,
  cash: -680, basis: -680, stock: 98.05, note: null, stop: null, target: null, opened_at: at("2026-11-13T14:40:00Z"),
  status: "open", closed_at: null, realized: 0, legs: [{ quote: OCC, action: "buy", strike: 100 }], awaiting_close: false,
  mark: { per_share: 2.1, value: 420, pnl: -260, pct: -38.2, at: at("2026-11-13T15:59:00Z") }, auto: false, touched: {}, exiting: false, held: 0,
  cut: 2.38, exit_price: 1.7, exit_after_hour: true,
};
const BOOK = {
  run: { id: "r1", number: 1, starting_cash: 10000, started_at: at("2026-11-10T15:00:00Z") },
  account: { cash: 9320, collateral: 0, reserved: 0, buying_power: 9320, equity: 9740, pnl: -260, unpriced: 0 },
  positions: [OPEN], closed: [], orders: [], score: { paper: { trades: 0, pnl: 0, win_rate: null, avg_win: null, avg_loss: null, largest_loss: null, curve: [], open_pnl: -260 },
    real: { trades: 0, pnl: 0, win_rate: null, avg_win: null, avg_loss: null, largest_loss: null, curve: [] } },
  earlier: [], market_open: true,
};
const now = Math.floor(NOW.getTime() / 1000);
function cell(strike: number, side: "call" | "put") {
  const mark = Math.round((Math.max(side === "call" ? 98 - strike : strike - 98, 0) + 2.5) * 100) / 100;
  return { symbol: `NBIS261113${side === "call" ? "C" : "P"}${String(strike * 1000).padStart(8, "0")}`, bid: mark - 0.1, ask: mark + 0.1, mark, last: null,
    spread: 0.2, spread_pct: 8, wide: false, spread_note: null, volume: 120, open_interest: 900, delta: 0.5, iv: 64, quoted_at: now - 20, state: "ok",
    multiplier: 100, held: null, planned: false };
}
const CHAIN = {
  symbol: "NBIS", state: "ok", session: "open", poll_seconds: 15, simulated: false, root: "NBIS", centred_on: "price",
  expiries: [{ date: "2026-11-13", days: 0, kind: "0dte", held: false }, { date: "2026-11-20", days: 7, kind: "weekly", held: true }],
  earnings: null, expiration: "2026-11-13", spot: 98.05, spot_at: now - 5, spot_issue: null, atm_strike: 97.5, fetched_at: now - 3, age_s: 3, stale: false,
  message: null, levels: [],
  rows: [95, 97.5, 100, 102.5].map(strike => ({ strike, atm: strike === 97.5, levels: [], call: cell(strike, "call"), put: cell(strike, "put") })),
};
const PREVIEW = { label: "NBIS $100 Call 11/13/26", quantity: 1, per_share: -2.6, cash: -260, quoted_at: now - 2, stock: 98.05,
  legs: { NBIS261113C00100000: { action: "buy", bid: 2.4, ask: 2.6, price: 2.6 } }, buying_power: 9320, need_each: 260, ticket: { cap: 1000, held: 0 } };

async function open(page: Page, width: number) {
  const posts: Request[] = [];
  await page.setViewportSize({ width, height: 900 });
  await page.clock.install({ time: NOW });
  await page.route("**/copilot/status", route => route.fulfill({ json: ON }));
  await page.route("**/copilot/desk/threads", route => route.fulfill({ json: DESK }));
  await page.route("**/copilot/investigations?*", route => route.fulfill({ json: { investigations: [] } }));
  await page.route("**/copilot/desk/ticks?*", route => route.fulfill({ json: { state: "ok", as_of: NOW.toISOString(),
    rows: { [OCC]: { last: 2.1, change_pct: null, prev_close: null, at: now } }, poll_seconds: 5 } }));
  await page.route(url => url.pathname.endsWith("/copilot/paper"), route => route.fulfill({ json: BOOK }));
  await page.route(/\/copilot\/chain\?/, route => route.fulfill({ json: CHAIN }));
  await page.route("**/copilot/paper/orders", route => {
    const body = route.request().postDataJSON();
    if (!body.preview) posts.push(route.request());
    return route.fulfill({ json: body.preview ? { preview: PREVIEW } : { filled: { ...PREVIEW, position_id: "x", rules: [] } } });
  });
  await page.goto("/copilot-lab");
  return { posts };
}

for (const width of [1440, 390]) {
  test(`Paper on the chart, a contract, an exit, then Fill: a paper trade at ${width}px`, async ({ page }) => {
    const { posts } = await open(page, width);
    if (width < 768) await page.getByTestId("desk-view-ticker").click();
    await page.getByTestId("chart-paper").click();
    const chain = page.getByTestId("desk-chain");
    await expect(chain.getByTestId("chain-paper-hint")).toHaveText("Paper: tap a contract to buy it on paper. Not real money.");
    await chain.getByRole("button", { name: "100 call" }).click();
    const confirm = page.getByTestId("paper-confirm");
    await expect(confirm.getByTestId("paper-preview")).toContainText("Buy 1 × NBIS $100 Call 11/13/26 at 2.60 (the ask");
    expect(posts).toHaveLength(0); // the quote alone fills nothing
    // The exit comes first: until it is set, and while the size is over his cap, there is no fill.
    const fill = confirm.getByTestId("paper-fill");
    await expect(fill).toBeDisabled();
    await confirm.getByLabel("Paper exit (option price)").fill("2.70");
    await expect(confirm.getByTestId("paper-exit-words")).toHaveText("That is not under the 2.60 you'd pay.");
    await expect(fill).toBeDisabled();
    await confirm.getByTestId("paper-exit-30").click();
    await expect(confirm.getByLabel("Paper exit (option price)")).toHaveValue("1.82");
    await expect(confirm.getByTestId("paper-exit-words")).toContainText("Sells all of it by itself at the bid once the option is worth 1.82 or less, about −$78.00.");
    await confirm.getByLabel("Paper quantity").fill("5");
    await expect(confirm.getByTestId("paper-cap")).toContainText("Over your $1,000.00 cap on one contract. The most you can buy is 3.");
    await expect(fill).toBeDisabled();
    await page.screenshot({ path: test.info().outputPath(`paper-ticket-over-cap-${width}.png`) });
    await confirm.getByTestId("paper-cap-use").click();
    await expect(confirm.getByLabel("Paper quantity")).toHaveValue("3");
    await confirm.getByLabel("Paper quantity").fill("1");
    await expect(confirm.getByTestId("paper-cap")).toHaveCount(0);
    await confirm.getByTestId("paper-exit-hour").check();
    await page.screenshot({ path: test.info().outputPath(`paper-quick-${width}.png`) });
    await fill.click();
    await expect.poll(() => posts.length).toBe(1);
    expect(posts[0].postDataJSON()).toMatchObject({ action: "open", instrument: "option", symbol: "NBIS", option_type: "call", expiry: "2026-11-13", strike: 100, quantity: 1,
      stop: null, exit_price: 1.82, exit_after_hour: true });
  });
}

for (const width of [1440, 390]) {
  test(`his open paper option sits in the book with its cut line at ${width}px`, async ({ page }) => {
    await open(page, width);
    if (width < 768) await page.getByTestId("desk-view-book").click();
    const row = page.getByTestId("book-paper-row");
    await expect(row).toContainText("NBIS");
    await expect(row).toContainText("$100 Call 11/16/26 ×2");
    await expect(row.getByTestId("book-paper-exit")).toHaveText("Sells by itself at 1.70 or less, after the first hour");
    await expect(row.getByTestId("book-paper-cut")).toHaveText("Under your cut line 2.38 · now 2.10");
    await expect(row.getByTestId("book-paper-pnl")).toContainText("−$260.00");
    await page.screenshot({ path: test.info().outputPath(`paper-book-${width}.png`) });
  });
}

test.describe("the Chart seat", () => {
  test.use({ storageState: { cookies: [], origins: [] } });
  test("the strip shows the paper chip, and Paper moves to the Desk seat's Chain", async ({ page }) => {
    await open(page, 1440);
    const chip = page.getByTestId("strip-paper-chip");
    await expect(chip).toContainText("Under cut line 2.38");
    await page.screenshot({ path: test.info().outputPath("paper-strip-1440.png") });
    await page.getByTestId("chart-paper").click();
    await expect(page.getByTestId("seat-desk")).toHaveAttribute("aria-selected", "true");
    await expect(page.getByTestId("chain-paper-hint")).toBeVisible();
  });
});
