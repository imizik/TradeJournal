import { expect, test, type Page, type Request } from "@playwright/test";

// Dragging the desk chart's plan lines and alerts (docs/copilot-lab.md § The desk, ``lib/deskLineDrag.ts``): a stop
// dragged is its alert armed again there, a target dragged is the plan's target saved, an alert dragged is armed again;
// each says so with an Undo, and a stop dragged through the price is refused. The lab's and the alert routes are stubbed
// in the browser: nothing reaches the e2e backend, and no model runs.
const ON = {
  enabled: true, backend: "fake", evidence: "fixture", model: "fake-scripted", effort: "medium", fallbacks: false, key_configured: false,
  plan_configured: false, tools: [], capabilities: { copilot_alerts: true },
  limits: { max_rounds: 4, max_tool_calls: 8, tool_timeout_s: 10, turn_timeout_s: 120, turn_budget_usd: 0.25 },
};
const now = Math.floor(Date.now() / 1000);
const PLAN = "11111111-1111-4111-8111-111111111111";
const ALERT = { id: "alert-1", price: 95.9, text: "Crosses above 95.90", label: "From Charts", removable: true, condition: "crosses", interval: null, session: "regular" };
const LEVELS = [
  { role: "entry", price: 95.2, label: "Entry 95.20", id: "entry-1" },
  { role: "invalidation", price: 92.6, label: "Invalidation 92.60", id: "stop-1" },
  { role: "target", price: 96.6, label: "Target 96.60", id: "target:cap-1" },
];

/** Sixty 2m candles ending now around 94, with a long plan (entry, stop, target) and one alert of his. */
function chartRead() {
  const last = now - (now % 120);
  const bars = Array.from({ length: 60 }, (_, i) => {
    const open = 94 + Math.sin(i / 5);
    return { time: last - (59 - i) * 120, open, high: open + 0.4, low: open - 0.4, close: open + (i % 3 === 0 ? -0.2 : 0.2), volume: 1000, extended: false };
  });
  return {
    symbol: "NBIS", timeframe: "2m", step: 120, as_of: now, live: false, state: "ok", reason: null, bars, studies: {}, reference: [],
    reading: { last: bars[59].close, at: bars[59].time + 60, daily: false, prev_close: 93.1, vwap: null, vwap_at: null, rvol: null },
    levels: LEVELS, plan: { id: PLAN, direction: "long" }, alerts: [ALERT], marks: [], time_stop: null,
  };
}

const listed = (id: string, price: number) => ({
  id, symbol: "NBIS", price, created_on: "2026-11-29", condition: "crosses", interval: null, session: "regular", direction: price > 94 ? "up" : "down",
  source_kind: "level", source_id: "desk", label: "From Charts", plan_role: null, state: "active", armed_at: now, event: null,
});

async function desk(page: Page) {
  const posted: Request[] = [];
  await page.addInitScript(() => { (window as typeof window & { __tjDeskLineY?: Map<string, unknown> }).__tjDeskLineY = new Map(); });
  await page.route("**/copilot/status", (route) => route.fulfill({ json: ON }));
  await page.route("**/copilot/investigations?*", (route) => route.fulfill({ json: { investigations: [] } }));
  await page.route("**/copilot/chat", (route) => route.abort());
  await page.route(/\/copilot\/desk\/symbol(:|%3A)NBIS\//, (route) => new URL(route.request().url()).pathname.endsWith("/chart")
    ? route.fulfill({ json: chartRead() })
    : route.fulfill({ json: { state: "ok", symbol: "NBIS", count: 0, unavailable: [], recent_days: 7, rows: [] } }));
  await page.route("**/copilot/desk/read", (route) => route.fulfill({ json: { state: "hidden" } }));
  await page.route("**/copilot/desk/day-read", (route) => route.fulfill({ json: { state: "early" } }));
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (request.method() !== "GET" && !path.endsWith("/copilot/desk/read") && !path.endsWith("/copilot/desk/day-read")) posted.push(request);
  });
  await page.route("**/charts/alerts**", (route) => {
    const request = route.request();
    const id = new URL(request.url()).pathname.match(/alerts\/([^/]+)\/rearm$/)?.[1];
    if (id && request.method() === "POST") return route.fulfill({ json: { alerts: [listed(id, request.postDataJSON().price)], phone: true } });
    return route.fulfill({ json: { alerts: [listed("alert-1", 95.9)], phone: true } });
  });
  await page.route(`**/copilot/plans/${PLAN}/target`, (route) =>
    route.fulfill({ json: { investigation_id: PLAN, symbol: "NBIS", target: route.request().postDataJSON().target } }));
  await page.goto("/copilot-lab?symbol=NBIS");
  const pane = page.getByRole("region", { name: "Chart and tools" });
  const canvas = pane.getByTestId("desk-chart-canvas");
  await expect(canvas).toHaveAttribute("data-bars", "60");
  const y = (value: number) => page.evaluate((v) => (window as unknown as { __tjDeskLineY: Map<string, (v: number) => number | null> }).__tjDeskLineY.get("desk")!(v), value);
  /** Presses the line at ``from`` (a third of the way across) and drops it ``by`` pixels lower. */
  const drag = async (from: number, by: number) => {
    const box = (await canvas.boundingBox())!;
    const at = (await y(from))!;
    const x = box.x + box.width / 3;
    await page.mouse.move(x, box.y + at);
    await page.mouse.down();
    await page.mouse.move(x, box.y + at + by / 2, { steps: 4 });
    await page.mouse.move(x, box.y + at + by, { steps: 4 });
    await page.mouse.up();
  };
  return { pane, canvas, posted, drag, writes: () => posted.map((r) => `${r.method()} ${new URL(r.url()).pathname}`) };
}

test("a dragged stop is its alert armed again there, with Undo; a target is saved; an alert is armed again", async ({ page }) => {
  const { pane, posted, drag, writes } = await desk(page);
  const status = pane.getByTestId("desk-chart-status");

  await drag(92.6, 30);
  await expect(status).toHaveText(/^Stop moved to \d+\.\d{2} · alert re-armed\.Undo$/);
  const moved = posted.at(-1)!.postDataJSON();
  expect(new URL(posted.at(-1)!.url()).pathname).toBe("/api/backend/charts/alerts/stop-1/rearm");
  expect(moved.price).toBeLessThan(92.6);
  expect(Math.abs(moved.reference - 94)).toBeLessThan(2);
  await pane.screenshot({ path: test.info().outputPath("desk-line-drag-stop.png") });
  await status.getByRole("button", { name: "Undo" }).click();
  await expect(status).toHaveText("Stop back at 92.60 · alert re-armed.");
  expect(posted.at(-1)!.postDataJSON().price).toBe(92.6);

  await drag(96.6, -30);
  await expect(status).toHaveText(/^Target moved to \d+\.\d{2}\.Undo$/);
  expect(new URL(posted.at(-1)!.url()).pathname).toBe(`/api/backend/copilot/plans/${PLAN}/target`);
  expect(posted.at(-1)!.postDataJSON().target).toBeGreaterThan(96.6);

  await drag(95.9, -20);
  await expect(status).toHaveText(/^Alert moved: Crosses above \d+\.\d{2} · re-armed\.Undo$/);
  expect(new URL(posted.at(-1)!.url()).pathname).toBe("/api/backend/charts/alerts/alert-1/rearm");
  expect(posted.at(-1)!.postDataJSON().price).toBeGreaterThan(95.9);
  expect(writes()).toEqual([
    "POST /api/backend/charts/alerts/stop-1/rearm", "POST /api/backend/charts/alerts/stop-1/rearm",
    "PUT /api/backend/copilot/plans/" + PLAN + "/target", "POST /api/backend/charts/alerts/alert-1/rearm",
  ]);
});

test("a long's stop dragged above the price is refused and nothing is saved; a press off the lines still pans", async ({ page }) => {
  const { pane, canvas, drag, writes } = await desk(page);
  const status = pane.getByTestId("desk-chart-status");
  const box = (await canvas.boundingBox())!;
  // From 92.60 to well above the ~94 price.
  await drag(92.6, -(box.height * 0.45));
  await expect(status).toContainText(/^A long's stop goes below the price \(\d+\.\d{2} now\), so \d+\.\d{2} was not saved\.$/);
  // A drag across empty candles is a pan, not a line move.
  await page.mouse.move(box.x + box.width * 0.5, box.y + 8);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.3, box.y + 8, { steps: 5 });
  await page.mouse.up();
  expect(writes()).toEqual([]);
});
