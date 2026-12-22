import { test, expect } from "@playwright/test";

test("lock a pair on mobile, revisit the result and retain rejected winners and passes", async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const saved = Date.parse("2026-12-14T10:00:05-05:00") / 1000;
  const rows: Record<string, unknown>[] = [];
  await page.route("**/api/backend/copilot/stock-choices**", async route => {
    if (route.request().method() === "GET") return route.fulfill({ json: rows });
    if (route.request().url().endsWith("/review")) {
      Object.assign(rows[0], { state: "scored", result: { state: "scored",
        a: { entry: 100, exit: 99, pct: -1.06, shares: 94, dollars: -99.64 },
        b: { entry: 100, exit: 101, pct: .94, shares: 94, dollars: 88.36 } } });
      return route.fulfill({ json: rows[0] });
    }
    const body = route.request().postDataJSON();
    rows.unshift({ ...body, saved, entry: saved + 115, finish: saved + 1915, ready: saved + 2935,
      quotes: { NVDA: { last: 100 }, AMD: { last: 100 }, MU: { last: 100 } }, state: "waiting", result: null });
    return route.fulfill({ json: rows[0] });
  });
  await page.goto("/market-lens/choices?symbol=NVDA");
  const a = page.getByLabel("Stock A", { exact: true });
  const b = page.getByLabel("Stock B", { exact: true });
  await expect(a).toHaveValue("NVDA");
  await b.fill("nvda");
  await expect(page.getByText("Choose two different stocks.")).toBeVisible();
  await b.fill("amd");
  await page.getByRole("button", { name: "NVDA", exact: true }).click();
  const lock = page.getByRole("button", { name: "Lock NVDA" });
  await expect(lock).toBeDisabled();
  await page.getByRole("button", { name: "Yes", exact: true }).click();
  await expect(page.locator("#record")).toHaveCount(1);
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: info.outputPath("stock-mobile.png"), fullPage: true });
  await lock.click();
  await expect(page.getByTestId("stock-receipt")).toContainText("Picked NVDA");
  expect(rows[0]).toMatchObject({ choice: "a", assisted: true, b: { symbol: "AMD" }, minutes: 30 });
  await expect(a).toHaveValue("");
  rows[0].state = "due";
  await page.reload();
  await page.getByRole("button", { name: "Check results" }).click();
  await expect(page.getByTestId("stock-receipt")).toContainText("NVDA trailed by 2.00 percentage points");
  await expect(page.getByText(/Pick led in 0 of 1/)).toBeVisible();
  await b.fill("MU");
  await page.getByRole("group", { name: "Direction B" }).getByText("Short").click();
  await page.getByRole("button", { name: "No", exact: true }).click();
  await page.getByRole("button", { name: "Pass", exact: true }).click();
  await page.getByRole("button", { name: "Lock pass" }).click();
  await expect(page.getByText("Passed · cash")).toBeVisible();
  expect(rows[0]).toMatchObject({ choice: "pass", assisted: false, b: { symbol: "MU", side: "short" } });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.screenshot({ path: info.outputPath("stock-desktop.png"), fullPage: true });
});
