import { expect, test, type Page } from "@playwright/test";

// Right now (docs/copilot-lab.md § The desk, Right now): before a conversation has a word in it, the copilot's column
// lists each open position that needs a look, most urgent first, with one question to ask; the book row of a position
// with no plan carries how far over its cut line it trades; a Feed row keeps one first step in view and its other
// actions as quiet links. Every route is stubbed with invented numbers.
const ON = { enabled: true, backend: "fake", evidence: "live", model: "fake-scripted", effort: "medium", fallbacks: false, key_configured: false,
  plan_configured: false, tools: [], capabilities: { copilot_alerts: true },
  limits: { max_rounds: 4, max_tool_calls: 8, tool_timeout_s: 10, turn_timeout_s: 120, turn_budget_usd: 0.25 } };
const NOW = new Date("2026-11-13T16:00:00Z");
const epoch = (iso: string) => Date.parse(iso) / 1000;
const opt = (q: string, side: string, strike: number, expiry: string, qty: number, cost: number) => ({
  tick: { quote: q, scale: 100, cost, quantity: qty, sign: 1 },
  option: { side, strike, expiry, direction: "long", quantity: qty, multiplier: 100, cost, greeks: null } });
const T = (id: string, symbol: string, inst: string, value: [string, string], status: [string, string], book: object) => ({
  key: `trade:${id}`, group: "watch", symbol, title: `${symbol} ${inst}`, instrument: inst, trade_id: id,
  value: { text: value[0], tone: value[1] }, status: { text: status[0], tone: status[1] }, path: `/trades/${id}`, hidden: false,
  meter: null, investigation_id: null, radar_event_id: null, changed_at: null, book });
const NBIS = "11111111-1111-4111-8111-111111111111", ORCL = "22222222-2222-4222-8222-222222222222", MU = "33333333-3333-4333-8333-333333333333";
const THREADS = {
  as_of: "2026-11-13T16:00:00Z", quotes_at: null, quote_issue: null, day: { phase: "regular", need_you: 1, streak: null },
  sections: { positions: "ok" }, plans: [], robinhood: { state: "off" },
  threads: [
    T(ORCL, "ORCL", "11/14/26 250C", ["−$412.00", "loss"], ["Past cut line", "loss"],
      { usd: -412, pct: -38.1, expiry: "2026-11-14", days_held: 1, track: null, state: "no_plan", planned: false, stop_pct: null, quantity: 2, mark: 335, cut_line: 378, ...opt("ORCL261114C00250000", "call", 250, "2026-11-14", 2, 541) }),
    T(NBIS, "NBIS", "11/20/26 100C", ["+$140.00", "win"], ["On plan", "muted"],
      { usd: 140, pct: 20.6, expiry: "2026-11-20", days_held: 0, track: null, state: "on_plan", planned: true, stop_pct: 3.1, quantity: 2, mark: 410, cut_line: 238, plan_levels: { stop: 95.5, target: 108 }, ...opt("NBIS261120C00100000", "call", 100, "2026-11-20", 2, 340) }),
    T("44444444-4444-4444-8444-444444444444", "DRAM", "12/04/26 50C", ["−$292.00", "loss"], ["", "muted"],
      { usd: -292, pct: -99.3, expiry: "2026-12-04", days_held: 20, track: null, state: "no_plan", planned: false, stop_pct: null, quantity: 2, mark: 1, cut_line: null, ...opt("DRAM261204C00050000", "call", 50, "2026-12-04", 2, 147) }),
    T(MU, "MU", "11/21/26 240P", ["−$65.00", "loss"], ["Giving back", "warn"],
      { usd: -65, pct: -8.1, expiry: "2026-11-21", days_held: 2, track: null, state: "giving_back", planned: false, stop_pct: null, quantity: 1, mark: 735, cut_line: 560, ...opt("MU261121P00240000", "put", 240, "2026-11-21", 1, 800) }),
  ],
};
const SESSION = { as_of: "2026-11-13T16:00:00Z", now: epoch("2026-11-13T16:00:00Z"), day: "2026-11-13", phase: "regular",
  open: epoch("2026-11-13T14:30:00Z"), close: epoch("2026-11-13T21:00:00Z"), events: [], time_stops: [], pings: null, prep: null,
  indices: [], quote_issue: null, realized_today: -120, sections: {},
  to_answer: { alerts: { count: 1, rows: [{ id: "a1", trade_id: ORCL, symbol: "ORCL", contract: "ORCL 11/14/26 250C", kind: "giveback", at: epoch("2026-11-13T15:51:00Z"), today: true, feedback: null }] }, radar: null } };
const item = (o: Record<string, unknown>) => ({ has_time: true, symbol: null, detail: null, publisher: null, url: null, href: null, investigation_id: null, radar_event_id: null, setup: null, plan: null, mine: false, upcoming: false, ...o });
const FEED = { as_of: "2026-11-13T16:00:00Z", now: epoch("2026-11-13T16:00:00Z"), day: "2026-11-13", total: 5, sources: {}, unavailable: [], items: [
  item({ id: "tv:nvda", source: "TradingView", at: epoch("2026-11-13T15:46:00Z"), symbol: "NVDA", text: "ORB break long · 5m at 199.12", mine: true }),
  item({ id: "radar:mu", source: "Radar", at: epoch("2026-11-13T15:10:00Z"), symbol: "MU", text: "MU up 4.1% while SMH is up 0.6%", href: "/radar?event=1" }),
  item({ id: "radar:crwv", source: "Radar", at: epoch("2026-11-13T14:58:00Z"), symbol: "CRWV", text: "CRWV volume 3.2× usual in the first 30 minutes", href: "/radar?event=2" }),
  item({ id: "news:fed", source: "News", at: epoch("2026-11-13T15:00:00Z"), text: "Yields climb before the Fed minutes", publisher: "Reuters", url: "https://example.com/yields" }),
  item({ id: "news:orcl", source: "News", at: epoch("2026-11-13T14:40:00Z"), symbol: "ORCL", text: "Oracle slips as cloud capex worries return", publisher: "Bloomberg" }) ] };
const READS: Record<string, unknown> = {
  "/copilot/desk/threads": THREADS, "/copilot/desk/session": SESSION,
  "/copilot/desk/watching": { state: "ok", symbols: ["NVDA", "CRWV", "TSLA"], count: 3, max: 30, imported_at: null, robinhood: "off", levels: {}, setups: {} },
  "/copilot/desk/sparks": { as_of: "2026-11-13T16:00:00Z", spy_change_pct: 0.4, rows: {} },
  "/copilot/desk/moving": { state: "ok", mode: "live", session: "2026-11-13", as_of: "2026-11-13T16:00:00Z", reason: null, groups: [], movers: [] },
  "/copilot/desk/feed": FEED, "/copilot/investigations": { investigations: [] }, "/copilot/tickets": { plans: [] },
  "/copilot/unusual": { state: "ok", rows: [], tickers: [], unread: [], no_history: [], stale: [], rule: "" },
  "/copilot/scanner": { state: "off", rows: [] },
  "/copilot/desk/day-call": { enabled: false, day: "2026-11-13", calls: [], score: null, stopped: null,
    record: { days: 0, scored: 0, right: 0, hit_rate: null, opening_calls: 0, opening_right: 0 } },
  "/copilot/exposure": { state: "ok", at_risk_usd: 2112, positions: 3, usual_day_usd: 2100, sample_days: 60, as_of: "2026-11-13T16:00:00Z", line: "At risk now: $2,112 in 3 options · usual day $2,100" },
};
function chart(symbol: string) {
  const last = epoch("2026-11-13T16:00:00Z");
  const bars = Array.from({ length: 90 }, (_, i) => { const open = 100 + Math.sin(i / 7) * 2 + i * 0.03; return { time: last - (89 - i) * 120, open, high: open + 0.5, low: open - 0.45, close: open + (i % 3 ? 0.2 : -0.2), volume: 1000 + i * 10, extended: false }; });
  return { symbol, timeframe: "2m", step: 120, as_of: last, live: false, state: "ok", reason: null, bars, studies: {}, reference: [],
    reading: { last: 102, at: last, daily: false, prev_close: 100.5, vwap: null, vwap_at: null, rvol: null }, levels: [], alerts: [], marks: [], time_stop: null, events: { earnings: null, macro: [], note: null } };
}
async function open(page: Page, width: number, height: number, threads: object = THREADS, priced = true, extra: Record<string, unknown> = {}) {
  const reads: Record<string, unknown> = { ...READS, "/copilot/desk/threads": threads, ...extra };
  await page.setViewportSize({ width, height });
  await page.clock.install({ time: NOW });
  await page.route("**/api/backend/**", r => r.fulfill({ status: 404, json: { detail: "Not in this test." } }));
  await page.route("**/copilot/status", r => r.fulfill({ json: ON }));
  await page.route("**/copilot/chat", r => r.abort());
  for (const [p, body] of Object.entries(reads)) await page.route(u => u.pathname.endsWith(p), r => r.fulfill({ json: body }));
  await page.route("**/charts/symbol/*/you*", r => r.fulfill({ json: { symbol: "ORCL", closed_trades: 9, win_rate: 0.33, realized_pnl: -1240 } }));
  await page.route("**/copilot/desk/*/chart*", r => { const id = decodeURIComponent(new URL(r.request().url()).pathname.split("/").at(-2) ?? ""); return r.fulfill({ json: chart(id.includes(":") ? id.split(":").pop()! : "QQQ") }); });
  await page.route("**/copilot/desk/ticks?*", r => { if (!priced) return r.fulfill({ status: 503, json: { detail: "off" } }); const at = epoch("2026-11-13T15:59:30Z"); const L: Record<string, [number, number]> = {
    ORCL261114C00250000: [3.35, 249.1], NBIS261120C00100000: [4.1, 101.8], MU261121P00240000: [7.35, 236.2], ORCL: [249.1, 252.9], NBIS: [101.8, 99.6], MU: [236.2, 234.0], NVDA: [199.3, 197.9], CRWV: [96.4, 92.1], TSLA: [402.5, 405.0] };
    return r.fulfill({ json: { open: true, checked: at, rows: Object.fromEntries(Object.entries(L).map(([k, [last, prev]]) => [k, { last, prev_close: k.length > 6 ? null : prev, change_pct: k.length > 6 ? null : (last - prev) / prev * 100, at }])) } }); });
  await page.route("**/copilot/desk/minute?*", r => r.fulfill({ json: { reads: new URL(r.request().url()).searchParams.getAll("read").map(t => { const b = reads[t.split("?")[0]]; return b ? { status: 200, body: b } : { status: 404, body: { detail: "x" } }; }) } }));
  await page.goto("/copilot-lab");
  await expect(page.getByTestId("desk-book")).toBeVisible();
}

// Since Dec 8, 2026 these lines are the bell's "Needs you now" (DeskBell.tsx): only the guards' lines, no box in the
// copilot's column. The panel is in the page while closed, so its words can be read; a click opens the bell first.
const rightNow = (page: Page) => page.getByTestId("bell-panel").getByTestId("right-now");
const openBell = (page: Page) => page.getByTestId("desk-bell").click();

test("the bell's Needs you now holds only the guards' lines: past a cut line, not what is merely giving back", async ({ page }) => {
  await open(page, 1440, 900);
  await expect(page.getByRole("region", { name: "Conversation" }).getByTestId("right-now")).toHaveCount(0); // no Right now box
  await expect(page.getByTestId("desk-bell")).toHaveAttribute("data-amber", "true");
  const items = rightNow(page).getByTestId("right-now-item");
  await expect(items).toHaveCount(1); // NBIS is on plan; MU is giving back, which its row's tag says
  await expect(items.nth(0)).toContainText("ORCL 11/14/26 250C");
  await expect(items.nth(0).getByTestId("right-now-what")).toHaveText("past cut $3.78 · now $3.35 · expires tomorrow");
  await expect(items.nth(0).getByTestId("right-now-ask")).toHaveCount(0);
});

test("past the cut line there is no question for Claude: Robinhood, Cut it or Holding +15m", async ({ page }) => {
  const threads = { ...THREADS, threads: THREADS.threads.map(t => t.symbol === "ORCL"
    ? { ...t, book: { ...t.book, robinhood_url: "https://robinhood.com/options/abc" } } : t) };
  await open(page, 1440, 900, threads);
  await openBell(page);
  const orcl = rightNow(page).getByTestId("right-now-item").nth(0);
  await expect(orcl.getByTestId("right-now-ask")).toHaveCount(0);
  await expect(orcl.getByText("Cut or hold?")).toHaveCount(0);
  await expect(orcl.getByTestId("right-now-close")).toHaveCount(0); // he sells in Robinhood, not from a copied ticket
  await expect(orcl.getByTestId("right-now-robinhood")).toHaveAttribute("href", "https://robinhood.com/options/abc");
  let saved = "", fail = true;
  await page.route("**/day-journal/*/entries", r => { saved = r.request().postData() ?? ""; return fail ? r.fulfill({ status: 503, json: { detail: "down" } }) : r.fulfill({ json: { id: "e1" } }); });
  await orcl.getByTestId("right-now-hold").click();
  await expect(orcl.getByTestId("right-now-not-saved")).toBeVisible();  // a failed save keeps the buttons, to try again
  fail = false;
  await orcl.getByTestId("right-now-hold").click();
  await expect(orcl.getByTestId("right-now-said")).toHaveText(/^Holding\. Check again at \d{1,2}:\d{2} (AM|PM)\.$/);
  expect(JSON.parse(saved)).toMatchObject({ kind: "decision", symbol: "ORCL" });
  expect(JSON.parse(saved).text).toMatch(/^Holding\. Past cut line \$3\.78 at \$3\.35 on the desk; holding, check again at /);
  await expect(orcl.getByTestId("right-now-cut")).toHaveCount(0);
});

test("over the size cap on the next expiry leads the bell: how many to sell, Robinhood beside it, no question", async ({ page }) => {
  const AMD = "55555555-5555-4555-8555-555555555555";
  const big = T(AMD, "AMD", "11/16/26 200C", ["−$80.00", "loss"], ["", "muted"],
    { usd: -80, pct: -5, expiry: "2026-11-16", days_held: 0, track: null, state: "no_plan", planned: false, stop_pct: null, quantity: 4, mark: 380,
      cut_line: null, robinhood_url: "https://robinhood.com/options/amd", ...opt("AMD261116C00200000", "call", 200, "2026-11-16", 4, 400) });
  await open(page, 1440, 900, { ...THREADS, threads: [...THREADS.threads, big] });
  const first = rightNow(page).getByTestId("right-now-item").nth(0);
  await expect(first).toContainText("AMD 11/16/26 200C");
  await expect(first.getByTestId("right-now-what")).toHaveText("$1,600 on tomorrow's expiry, cap $1,000: sell 2 of 4 to get under");
  await expect(first.getByTestId("right-now-ask")).toHaveCount(0);
  await expect(first.getByTestId("right-now-cut")).toHaveCount(0);
  await expect(first.getByTestId("right-now-robinhood")).toHaveAttribute("href", "https://robinhood.com/options/amd");  // The book row says it too (on a phone it is the first thing he sees).
  await expect(page.getByTestId("desk-book").getByTestId("book-guard-line")).toHaveText("Over $1,000 cap · sell 2 of 4");
});

test("a line opens its position on the desk", async ({ page }) => {
  await open(page, 1440, 900);
  await openBell(page);
  await rightNow(page).getByRole("button", { name: "Open ORCL 11/14/26 250C" }).click();
  await expect(page.getByTestId("bell-panel")).toBeHidden();
  await expect(page.getByTestId("desk-chart").getByText("ORCL", { exact: true }).first()).toBeVisible();
  await expect(page.getByTestId("desk-dock").getByRole("tab", { name: "Position" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("desk-position")).toContainText("Cut $3.78");
});

test("the book row of a position with no plan says how far over its cut line it trades; a planned one keeps its stop", async ({ page }) => {
  await open(page, 1440, 900);
  const book = page.getByTestId("desk-book");
  await expect(book.getByTestId("book-over-cut")).toHaveCount(1);
  await expect(book.getByTestId("book-over-cut")).toHaveText("31% above cut");
  await expect(book.getByTestId("cut-bar")).toHaveCount(2); // ORCL and MU: from his cut line to his first buy, a dot for now; a planned one keeps its stop
  await expect(book.getByRole("button", { name: "NBIS 11/20/26 100C" })).toContainText("3.1% to stop");
});

test("a Feed row keeps one first step in view and the rest as quiet links on hover", async ({ page }) => {
  await open(page, 1440, 900);
  await page.getByRole("tablist", { name: "Side" }).getByRole("tab").nth(1).click();
  await page.getByTestId("desk-feed").getByRole("button", { name: "All", exact: true }).click();
  await expect(page.getByTestId("desk-feed-pane").getByTestId("right-now")).toHaveCount(0);
  const rows = page.getByTestId("feed-item");
  const radar = rows.filter({ hasText: "CRWV volume" });
  await expect(radar.getByRole("button", { name: "Show on chart" })).toBeVisible();
  const more = radar.getByTestId("feed-more");
  await expect(more).toHaveCSS("opacity", "0");
  await radar.hover();
  await expect(more).toHaveCSS("opacity", "1");
  await expect(more.getByRole("button", { name: "Ask the copilot" })).toBeVisible();
  // A story with no ticker leads with its source.
  const news = rows.filter({ hasText: "Yields climb" });
  await expect(news.getByRole("link", { name: "Read at Reuters" })).toHaveClass(/border/);
});

test("nothing needing a look is one quiet line", async ({ page }) => {
  await open(page, 1440, 900, { ...THREADS, threads: THREADS.threads.filter(t => t.symbol === "NBIS") });
  await expect(page.getByTestId("desk-bell-count")).toHaveCount(0);
  await expect(page.getByTestId("bell-calm")).toHaveText("Nothing needs you.");
});

test("a cut line with no price yet is never called clear", async ({ page }) => {
  const quiet = THREADS.threads.filter(t => t.symbol !== "ORCL").map(t => t.symbol === "MU" ? { ...t, book: { ...t.book, state: "no_plan" } } : t);
  await open(page, 1440, 900, { ...THREADS, threads: quiet }, false);
  // MU has a cut line and no plan, but no price: it cannot be checked. NBIS is planned.
  await expect(page.getByTestId("bell-panel").getByTestId("right-now-unchecked")).toHaveText("No price yet for 1 position with a cut line: not checked against it.");
  await expect(page.getByTestId("bell-calm")).toHaveCount(0);
});

// The day call (docs/copilot-lab.md § The day call): Claude's paper risk-on/off read sits above Right now.
const CALL = (call: string, time_et: string, o: Record<string, unknown> = {}) => ({ call, confidence: 0.6, read: `${call} read`, changed: null,
  flips: [], at: epoch("2026-11-13T15:00:00Z"), time_et, trigger: null, spy_price: 600, cost_usd: 0.03, ...o });
const DAY_CALL = { enabled: true, day: "2026-11-13", stopped: null, score: null,
  record: { days: 4, scored: 11, right: 7, hit_rate: 0.636, opening_calls: 4, opening_right: 3 },
  calls: [CALL("risk_on", "09:45"), CALL("risk_off", "10:31", { changed: "SPY lost VWAP and the open; IWM rolled over.",
    flips: [{ metric: "spy_vs_vwap_pct", op: "above", value: 0.2, why: "reclaims VWAP" }, { metric: "vix", op: "below", value: 16.5, why: "fear fades" }] })] };

test("the day call leads the empty column: the call, what it flipped from, what would flip it, and its paper record", async ({ page }) => {
  await open(page, 1440, 900, THREADS, true, { "/copilot/desk/day-call": DAY_CALL });
  const column = page.getByRole("region", { name: "Conversation" });
  const call = column.getByTestId("day-call");
  await expect(call.getByTestId("day-call-call")).toHaveText("Risk off");
  await expect(call).toContainText("since 10:31, was risk on");
  await expect(call.getByTestId("day-call-read")).toHaveText("SPY lost VWAP and the open; IWM rolled over.");
  await expect(call.getByTestId("day-call-flips")).toHaveText("Flips if SPY vs VWAP above +0.20% · VIX below 16.50");
  await expect(call.getByTestId("day-call-record")).toHaveText("Paper call · 2 calls today · 7 of 11 right over 4 days");
  await expect(column.getByTestId("right-now-item")).toHaveCount(0); // what needs him is the bell's
});

test("the day call shows with no open positions, and an off or empty day call shows nothing", async ({ page }) => {
  const flat = { ...THREADS, threads: [] };
  await open(page, 1440, 900, flat, true, { "/copilot/desk/day-call": { ...DAY_CALL, calls: [CALL("mixed", "09:45")],
    record: { days: 0, scored: 0, right: 0, hit_rate: null, opening_calls: 0, opening_right: 0 } } });
  const column = page.getByRole("region", { name: "Conversation" });
  await expect(column.getByTestId("day-call-call")).toHaveText("Mixed");
  await expect(column.getByTestId("day-call-record")).toHaveText("Paper call · no scored days yet");
  await expect(column.getByTestId("right-now")).toHaveCount(0);
});

test("with the day call off the column is as before", async ({ page }) => {
  await open(page, 1440, 900);
  await expect(page.getByTestId("day-call")).toHaveCount(0);
});

test("past the cut line: no banner; the bell is amber and its line gives way to nothing else on that position", async ({ page }) => {
  await open(page, 1440, 900);
  await expect(page.getByTestId("desk-bell")).toHaveAttribute("data-amber", "true");
  // The give-back alert on the same position gives way to the cut line: one line for ORCL, none in the waiting list.
  await expect(page.getByTestId("bell-panel").getByTestId("bell-needs")).not.toContainText("give-back");
  await expect(rightNow(page).getByTestId("right-now-item")).toHaveText([/ORCL 11\/14\/26 250C/]);
  await expect(rightNow(page).getByTestId("right-now-close")).toHaveCount(0);
});

test("options down 90% or more wait behind one grey line", async ({ page }) => {
  await open(page, 1440, 900);
  const book = page.getByTestId("desk-book");
  await expect(book.getByRole("button", { name: /^DRAM / })).toHaveCount(0);
  await expect(book.getByTestId("book-dead")).toContainText(/1 nearly worthless.*−\$292/);
  await book.getByTestId("book-dead").click();
  await expect(book.getByRole("button", { name: /^DRAM / })).toBeVisible();
});

test("one leg of a spread past its cut line: its line in the bell, never a ticket that closes the long leg alone", async ({ page }) => {
  const orcl = THREADS.threads.find(t => t.symbol === "ORCL")!;
  const short = T("55555555-5555-4555-8555-555555555555", "ORCL", "11/14/26 260C", ["+$80.00", "win"], ["", "muted"],
    { usd: 80, pct: 40, expiry: "2026-11-14", days_held: 1, track: null, state: "no_plan", planned: false, stop_pct: null, quantity: 2, mark: 120, cut_line: null,
      tick: { quote: "ORCL261114C00260000", scale: 100, cost: 200, quantity: 2, sign: -1 },
      option: { side: "call", strike: 260, expiry: "2026-11-14", direction: "short", quantity: 2, multiplier: 100, cost: 200, greeks: null } });
  await open(page, 1440, 900, { ...THREADS, threads: [orcl, short] });
  await openBell(page);
  const panel = page.getByTestId("bell-panel");
  await expect(rightNow(page).getByTestId("right-now-item")).toContainText(["ORCL 11/14/26 250C"]);
  await expect(panel.getByRole("button", { name: "Close ticket" })).toHaveCount(0);
  await expect(rightNow(page).getByTestId("right-now-close")).toHaveCount(0);
});

test("a phone with the Robinhood feed off has no value block repeating the book: its open P&L sits in the book's heading", async ({ page }) => {
  await open(page, 390, 844);
  await expect(page.getByTestId("desk-book")).toBeVisible();
  await expect(page.getByTestId("desk-value")).toHaveCount(0);
  await expect(page.getByTestId("book-head").getByTestId("book-open-pnl")).toHaveText(/^[+−]\$[\d,]+(\.\d\d)?$/);
  await page.setViewportSize({ width: 1440, height: 900 });
  await expect(page.getByTestId("book-open-pnl")).toBeHidden(); // the laptop's heading keeps it on hover
});
