import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { fakeChartSettings } from "./fixtures/chartSettings";

// The desk chart's workspace pass (docs/copilot-lab.md § The desk): a side chart of the same ticker on another timeframe
// beside the main one on a laptop (the header's Split menu), the layout (timeframe and side chart) kept per ticker, and his
// drawings calm off editing with a "Your drawings" toggle. The plan's lines show on both charts and stay draggable.
// The lab's routes are stubbed in the browser; chart settings are an in-memory copy of the real endpoint.
const ON = {
  enabled: true, backend: "fake", evidence: "fixture", model: "fake-scripted", effort: "medium", fallbacks: false, key_configured: false,
  plan_configured: false, tools: [], capabilities: { copilot_alerts: true },
  limits: { max_rounds: 4, max_tool_calls: 8, tool_timeout_s: 10, turn_timeout_s: 120, turn_budget_usd: 0.25 },
};
const now = Math.floor(Date.now() / 1000);
const STEPS = { "2m": 120, "15m": 900, "1D": 86400 } as const;
type Tf = keyof typeof STEPS;
const LEVELS = [
  { role: "entry", price: 95.2, label: "Entry 95.20", id: "entry-1" },
  { role: "invalidation", price: 92.6, label: "Invalidation 92.60", id: "stop-1" },
  { role: "target", price: 96.6, label: "Target 96.60", id: "target:cap-1" },
];

/** Sixty candles ending now around 94 on the asked timeframe, with a long plan. */
function chartRead(timeframe: Tf) {
  const step = STEPS[timeframe];
  const last = now - (now % step);
  const bars = Array.from({ length: 60 }, (_, i) => {
    const open = 94 + Math.sin(i / 5);
    return { time: last - (59 - i) * step, open, high: open + 0.4, low: open - 0.4, close: open + (i % 3 === 0 ? -0.2 : 0.2), volume: 1000, extended: false };
  });
  return {
    symbol: "NBIS", timeframe, step, as_of: now, live: false, state: "ok", reason: null, bars, studies: {}, reference: [],
    reading: { last: bars[59].close, at: bars[59].time + 60, daily: timeframe === "1D", prev_close: 93.1, vwap: null, vwap_at: null, rvol: null },
    levels: LEVELS, plan: { id: "11111111-1111-4111-8111-111111111111", direction: "long" }, alerts: [], marks: [], time_stop: null,
  };
}

/** A trend line of his across the 2m candles, and a level near the price. */
const SEEDED = (() => {
  const last = now - (now % 120);
  return {
    levels: { NBIS: [{ id: "charts-level", price: 94.8, label: "Breakout", drawn_on: "2026-11-12" }] },
    drawings: { NBIS: [{ id: "charts-trend", kind: "trend", points: [{ time: last - 49 * 120 + 60, price: 93.2 }, { time: last - 9 * 120 + 60, price: 95.2 }],
      color: "#67d5eb", width: 2, drawn_on: "2026-11-12" }] },
  };
})();

async function desk(page: Page, context: BrowserContext) {
  await fakeChartSettings(context, { revision: 2, data: SEEDED });
  await page.addInitScript(() => {
    (window as typeof window & { __tjDeskLineY?: Map<string, unknown> }).__tjDeskLineY = new Map();
  });
  await page.route("**/copilot/status", (route) => route.fulfill({ json: ON }));
  await page.route("**/copilot/investigations?*", (route) => route.fulfill({ json: { investigations: [] } }));
  await page.route("**/copilot/chat", (route) => route.abort());
  await page.route(/\/copilot\/desk\/symbol(:|%3A)NBIS\//, (route) => {
    const url = new URL(route.request().url());
    return url.pathname.endsWith("/chart")
      ? route.fulfill({ json: chartRead((url.searchParams.get("timeframe") ?? "2m") as Tf) })
      : route.fulfill({ json: { state: "ok", symbol: "NBIS", count: 0, unavailable: [], recent_days: 7, rows: [] } });
  });
  await page.route("**/copilot/desk/read", (route) => route.fulfill({ json: { state: "hidden" } }));
  await page.route("**/copilot/desk/day-read", (route) => route.fulfill({ json: { state: "early" } }));
  await page.route("**/charts/alerts**", (route) => route.fulfill({ json: { alerts: [], phone: true } }));
  await page.goto("/copilot-lab?symbol=NBIS");
  const pane = page.getByRole("region", { name: "Chart and tools" });
  await expect(pane.getByTestId("desk-chart-canvas")).toHaveAttribute("data-bars", "60");
  return pane;
}

const lineY = (page: Page, chart: "desk" | "desk-side", value: number) => page.evaluate(([key, v]) =>
  (window as unknown as { __tjDeskLineY: Map<string, (value: number) => number | null> }).__tjDeskLineY.get(key as string)?.(v as number) ?? null, [chart, value] as const);

test("a side chart of another timeframe opens beside the chart on a laptop, swaps with the main timeframe, and is kept for the ticker", async ({ page, context }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const pane = await desk(page, context);
  const main = pane.getByTestId("desk-chart-canvas");
  await expect(pane.getByTestId("desk-side-canvas")).toHaveCount(0);  // nothing extra until he asks

  await pane.getByTestId("desk-split-open").click();
  await pane.getByTestId("desk-split-15m").click();
  const side = pane.getByTestId("desk-side-canvas");
  await expect(side).toHaveAttribute("data-timeframe", "15m");
  await expect(side).toHaveAttribute("data-bars", "60");
  await expect(main).toHaveAttribute("data-timeframe", "2m");
  await expect(pane.getByTestId("desk-side-timeframe")).toHaveText("15m");
  await expect(pane.getByTestId("desk-split-open")).toContainText("15m");
  // Side by side, the main chart wider; the plan's stop is drawn on both.
  const [a, b] = [(await main.boundingBox())!, (await side.boundingBox())!];
  expect(b.x).toBeGreaterThan(a.x + a.width - 1);
  expect(a.width).toBeGreaterThan(b.width);
  await expect.poll(() => lineY(page, "desk", 92.6)).not.toBeNull();
  await expect.poll(() => lineY(page, "desk-side", 92.6)).not.toBeNull();
  await page.waitForTimeout(300);
  await pane.screenshot({ path: test.info().outputPath("desk-split-1440.png") });

  // An alert set on the main chart makes the side chart read again, so both show what was saved.
  const sideReads = () => page.evaluate(() => performance.getEntriesByType("resource").filter(e => e.name.includes("/chart?timeframe=15m")).length);
  const before = await sideReads();
  const box = (await main.boundingBox())!;
  await page.mouse.click(box.x + box.width * 0.4, box.y + box.height * 0.3, { button: "right" });
  await pane.getByRole("menuitem", { name: "Alert when price crosses here" }).click();
  await expect.poll(sideReads).toBeGreaterThan(before);
  await page.keyboard.press("Escape");

  // Picking the side's timeframe for the main chart swaps them.
  await pane.getByRole("group", { name: "Timeframe" }).getByRole("button", { name: "15m" }).click();
  await expect(main).toHaveAttribute("data-timeframe", "15m");
  await expect(side).toHaveAttribute("data-timeframe", "2m");

  // The ticker opens as he left it, even after another session's timeframe.
  await page.evaluate(() => window.sessionStorage.setItem("desk.chart.timeframe.v1", "1D"));
  await page.reload();
  await expect(pane.getByTestId("desk-chart-canvas")).toHaveAttribute("data-timeframe", "15m");
  await expect(pane.getByTestId("desk-side-canvas")).toHaveAttribute("data-timeframe", "2m");

  // Closed, and kept closed.
  await pane.getByTestId("desk-split-open").click();
  await pane.getByTestId("desk-split-close").click();
  await expect(pane.getByTestId("desk-side-canvas")).toHaveCount(0);
  expect(await page.evaluate(() => JSON.parse(window.localStorage.getItem("desk.chart.layouts.v1") ?? "{}").NBIS)).toEqual({ timeframe: "15m", side: null });

  // A narrower window has no room: no Split, no side chart.
  await pane.getByTestId("desk-split-open").click();
  await pane.getByTestId("desk-split-1D").click();
  await expect(pane.getByTestId("desk-side-canvas")).toHaveAttribute("data-timeframe", "1D");
  await page.setViewportSize({ width: 1280, height: 1000 });
  await expect(pane.getByTestId("desk-side-canvas")).toHaveCount(0);
  await expect(pane.getByTestId("desk-split-open")).toHaveCount(0);
});

test("his drawings stay on the chart, calm until the pencil, and Your drawings hides them on both charts", async ({ page, context }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const pane = await desk(page, context);
  const main = pane.getByTestId("desk-chart-canvas");
  await expect(main).toHaveAttribute("data-drawings-shown", "2");
  await pane.getByTestId("desk-split-open").click();
  await pane.getByTestId("desk-split-15m").click();
  const side = pane.getByTestId("desk-side-canvas");
  await expect(side).toHaveAttribute("data-bars", "60");
  await expect(side).toHaveAttribute("data-drawings-shown", "2");

  await pane.getByTestId("desk-studies-open").click();
  await expect(pane.getByTestId("desk-study-drawings")).toContainText("Your drawings 2");
  await pane.getByTestId("desk-study-drawings").click();
  await expect(main).toHaveAttribute("data-drawings-shown", "0");
  await expect(side).toHaveAttribute("data-drawings-shown", "0");
  await expect(main).toHaveAttribute("data-drawings", "2");  // hidden, not deleted

  // The pencil shows every one to edit, whatever the toggle.
  await page.keyboard.press("Escape");
  await pane.getByRole("button", { name: "Draw on the chart" }).click();
  await expect(main).toHaveAttribute("data-drawings-shown", "2");
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
  test("no Split and no side chart", async ({ page, context }) => {
    const pane = await desk(page, context);
    await page.evaluate(() => window.localStorage.setItem("desk.chart.layouts.v1", JSON.stringify({ NBIS: { timeframe: "2m", side: "15m" } })));
    await page.reload();
    await expect(pane.getByTestId("desk-chart-canvas")).toHaveAttribute("data-bars", "60");
    await expect(pane.getByTestId("desk-split-open")).toHaveCount(0);
    await expect(pane.getByTestId("desk-side-canvas")).toHaveCount(0);
  });
});
