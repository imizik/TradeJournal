import { expect, test } from "@playwright/test";

const route = "**/api/backend/market-context/level-replay";
const closes = [99.8, 100.1, 100.45, 100.25, 100.55, 100.9, 100.55, 100.35, 100.7, 100.5, 100.15, 99.9, 99.55, 99.7, 100];
const opening = closes.map((close, i) => {
  const open = closes[i - 1] ?? 99.3;
  return [open, i === 5 ? 101 : Math.max(open, close) + 0.08, i === 0 ? 99 : Math.min(open, close) - 0.12, close];
});
function snapshot(locked = false) {
  const current = {
    id: locked ? 2 : 1,
    prior: opening.slice(0, 13).map(b => b.map(p => p - 1)),
    spy: opening,
    bars: opening,
  };
  const d = {
    ...current,
    id: 1,
    day: "2024-06-03",
    prevDay: "2024-05-31",
    symbol: "MOCK",
    bars: [...opening, ...Array(47).fill([100, 101, 99, 100])],
  };
  const t = { id: 1, kind: "trade", side: -1, level: 101, note: "Upper fade", locked: "2026-01-01T12:00:00.000Z" };
  const a = { status: "No trigger", plan: { level: 101, side: -1, cross: 1 }, net: 0, stress: 0 };
  const b = { ...a, plan: { ...a.plan, side: 1 } };
  const parts = { pass: 0, level: 0, bias: 0 };
  const rows = locked ? [{ d, t, a, b, delta: 0, delta6: 0, parts }] : [];
  const summary = {
    ...parts,
    n: rows.length,
    weeks: rows.length,
    trades: 0,
    wins: 0,
    own: 0,
    diff: 0,
    base: 0,
    passes: 0,
    known: 0,
    unpriced: 0,
    baselineFills: 0,
    dd: 0,
  };
  return { current, rows, summary };
}

test("blind levels lock on the phone and resume on another screen", async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  let locked = false;
  const submissions: unknown[] = [];
  await page.route(route, async (r) => {
    if (r.request().method() === "POST") {
      submissions.push(r.request().postDataJSON());
      locked = true;
    }
    await r.fulfill({ json: snapshot(locked) });
  });
  await page.goto("/market-lens/replay");
  const lock = page.getByRole("button", { name: /Lock & reveal/ });
  await expect(lock).toBeDisabled();
  await expect(page.locator("svg[data-count='15']")).toBeVisible();
  await expect(page.getByText(/MOCK|2024-06-03/)).toHaveCount(0);
  await page.getByRole("button", { name: /Prior ·/ }).click();
  await page.locator("svg[data-count='13']").click({ position: { x: 85, y: 72 } });
  const input = page.getByLabel("Trigger price", { exact: true });
  await expect(input).not.toHaveValue("");
  await page.getByRole("button", { name: /Open ·/ }).click();
  await input.fill("100");
  await page.getByRole("button", { name: /Bearish/ }).click();
  await expect(lock).toBeDisabled();
  await page.getByRole("button", { name: /Open high/ }).click();
  await page.getByLabel("Reason", { exact: true }).fill("Upper fade");
  await expect(page.getByText(/Fade with a short/)).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: info.outputPath("replay-phone.png") });
  await lock.click();
  await expect(page.getByText(/MOCK · 2024-06-03/)).toBeVisible();
  expect(submissions).toEqual([{ id: 1, kind: "trade", side: -1, level: 101, note: "Upper fade" }]);
  await expect(page.locator("svg[data-count='62']")).toBeVisible();
  await page.getByRole("button", { name: /^Auto/ }).click();
  await expect(page.getByText(/Follow · Bullish/)).toBeVisible();
  await expect(input).toHaveCount(0);
  await page.setViewportSize({ width: 1360, height: 920 });
  await page.reload();
  await expect(page.getByText(/Morning 2 \/ 100/)).toBeVisible();
  await expect(input).toHaveValue("");
  await page.screenshot({ path: info.outputPath("replay-desktop.png"), fullPage: true });
  await page.getByRole("button", { name: /Scorecard 1/ }).click();
  await page.getByRole("button", { name: /MOCK/ }).click();
  await expect(page.getByText(/Upper fade/)).toBeVisible();
  expect(submissions).toHaveLength(1);
});

test("an uncertain write cannot reveal a chart or submit a stale draft twice", async ({ page }) => {
  let saved = false;
  await page.route(route, async (r) => {
    if (r.request().method() === "POST") {
      saved = true;
      return r.fulfill({ status: 409 });
    }
    return r.fulfill({ json: snapshot(saved) });
  });
  await page.goto("/market-lens/replay");
  await page.getByRole("button", { name: "Pass", exact: true }).click();
  await page.getByRole("button", { name: /Lock pass/ }).click();
  await expect(page.getByText(/Progress changed on another device/)).toBeVisible();
  await expect(page.getByRole("button", { name: /Refresh to continue/ })).toBeDisabled();
  await expect(page.getByText(/MOCK/)).toHaveCount(0);
  await page.getByRole("button", { name: "Refresh", exact: true }).click();
  await expect(page.getByText(/Morning 2 \/ 100/)).toBeVisible();
  await expect(page.getByRole("button", { name: /Lock & reveal/ })).toBeDisabled();
});
