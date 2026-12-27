import { expect, test } from "@playwright/test";
const route = "**/api/backend/market-context/level-replay/step**";
const candle = [100, 101, 99, 100.5];
function frame(minute: number, id = 1) {
  return {
    id,
    minute,
    prior: Array(13).fill(candle),
    bars: Array(minute).fill(candle),
    spy: Array(minute).fill(candle),
    extended: { high: 102, low: 98, from: "16:00", to: "09:30" },
  };
}
test("step replay waits without leaking future candles and locks on phone", async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  let minute = 15;
  const posts: unknown[] = [];
  await page.route(route, async (r) => {
    if (r.request().method() === "POST") {
      const body = r.request().postDataJSON();
      posts.push(body);
      if (r.request().url().endsWith("/wait")) {
        minute += body.by;
        return r.fulfill({ json: { current: frame(minute), rows: [] } });
      }
      const d = {
        ...frame(minute),
        symbol: "MOCK",
        day: "2024-06-03",
        prevDay: "2024-05-31",
        bars: Array(107).fill(candle),
      };
      return r.fulfill({
        json: {
          current: frame(15, 2),
          rows: [
            {
              d,
              t: { ...body, locked: "2026-01-01T12:00:00Z" },
              a: { status: "Pass", net: 0 },
              b: { status: "No trigger", net: 0 },
            },
          ],
        },
      });
    }
    return r.fulfill({ json: { current: frame(minute), rows: [] } });
  });
  await page.goto("/market-lens/replay/step");
  await expect(page.locator("svg[aria-label^='Today']")).toBeVisible();
  await expect(page.getByText(/MOCK/)).toHaveCount(0);
  await page.getByRole("button", { name: "Wait +5m" }).click();
  await expect(page.getByText(/09:50 ET/).first()).toBeVisible();
  await page.getByRole("button", { name: "5m", exact: true }).click();
  await page.getByRole("button", { name: "Prior session" }).click();
  await expect(page.locator("svg[aria-label^='Prior session']")).toBeVisible();
  await page.getByRole("button", { name: "Today", exact: true }).click();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: info.outputPath("step-phone.png") });
  await page.setViewportSize({ width: 1360, height: 920 });
  await page.screenshot({
    path: info.outputPath("step-desktop.png"),
    fullPage: true,
  });
  await page.getByRole("button", { name: "Pass", exact: true }).click();
  await page.getByRole("button", { name: "Lock and reveal" }).click();
  await expect(page.getByText("Locked result")).toBeVisible();
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await expect(page.getByText(/Morning 2/)).toBeVisible();
  expect(posts).toEqual([
    { id: 1, minute: 15, by: 5 },
    { id: 1, minute: 20, kind: "pass", side: null, level: null, note: "" },
  ]);
});
test("stale step stays blind until refresh", async ({ page }) => {
  await page.route(route, async (r) =>
    r.request().method() === "POST"
      ? r.fulfill({ status: 409 })
      : r.fulfill({ json: { current: frame(15), rows: [] } }),
  );
  await page.goto("/market-lens/replay/step");
  await page.getByRole("button", { name: "Wait +1m" }).click();
  await expect(
    page.getByText(/Progress changed on another device/),
  ).toContainText("Progress changed");
  await expect(page.getByText(/MOCK/)).toHaveCount(0);
  await page.getByRole("button", { name: "Refresh", exact: true }).click();
  await expect(page.getByText(/09:45 ET/).first()).toBeVisible();
});

test("five-minute partial bars and a sub-cent high use only the visible decision", async ({
  page,
}) => {
  let minute = 15;
  let lock: unknown;
  await page.route(route, async (r) => {
    if (r.request().method() === "POST") {
      const body = r.request().postDataJSON();
      if (r.request().url().endsWith("/wait")) minute += body.by;
      else {
        lock = body;
        return r.fulfill({ status: 409 });
      }
    }
    const current = frame(minute);
    if (minute === 16) current.bars[15] = [100.5, 102.1234, 100, 102.1234];
    return r.fulfill({ json: { current, rows: [] } });
  });
  await page.goto("/market-lens/replay/step");
  await page.getByRole("button", { name: "5m", exact: true }).click();
  await page.getByRole("button", { name: "Wait +1m" }).click();
  const chart = page.locator('svg[aria-label*="partial candle"]');
  await expect(chart.locator("rect")).toHaveCount(4);
  await page.getByRole("button", { name: "Today high" }).click();
  await expect(page.getByLabel("Trigger price", { exact: true })).toHaveValue(
    "102.1234",
  );
  await expect(page.getByText(/strictly above 102.1234/)).toBeVisible();
  await page.getByRole("button", { name: "Bearish" }).click();
  await page.getByRole("button", { name: "Lock and reveal" }).click();
  await expect(
    page
      .getByRole("alert")
      .filter({ hasText: "Progress changed on another device" }),
  ).toBeVisible();
  expect(lock).toMatchObject({
    minute: 16,
    kind: "trade",
    level: 102.1234,
    side: -1,
  });
  await expect(
    page.getByRole("button", { name: "Lock and reveal" }),
  ).toBeDisabled();
});
