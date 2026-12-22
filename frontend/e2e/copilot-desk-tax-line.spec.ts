import { expect, test, type Page } from "@playwright/test";

// The book's tax line (docs/copilot-lab.md § The desk): the year realized and what to set aside, the accounts behind a
// tap, and his rate saved from the detail. The tax route is stubbed with invented numbers.
const year = (rate: number) => ({ year: 2026, realized: 25012, taxable: 12000, set_aside: 120 * rate,
  accounts: [{ label: "Individual", usd: 12000, taxed: true }, { label: "Roth IRA", usd: 13012, taxed: false }] });

async function open(page: Page, width: number, years: (rate: number) => unknown[]) {
  const saved: number[] = [];
  let rate = 30;
  await page.setViewportSize({ width, height: 900 });
  await page.route("**/copilot/status", route => route.fulfill({ json: {
    enabled: true, backend: "fake", evidence: "live", model: "fake-scripted", effort: "medium", fallbacks: false, key_configured: false,
    plan_configured: false, tools: [], capabilities: { copilot_alerts: true },
    limits: { max_rounds: 4, max_tool_calls: 8, tool_timeout_s: 10, turn_timeout_s: 120, turn_budget_usd: 0.25 } } }));
  await page.route("**/copilot/desk/tax", route => {
    if (route.request().method() === "PUT") { rate = route.request().postDataJSON().rate; saved.push(rate); }
    return route.fulfill({ json: { rate, years: years(rate) } });
  });
  await page.goto("/copilot-lab");
  if (width < 768) await page.getByTestId("desk-view-book").click();
  return saved;
}

for (const width of [1440, 390]) {
  test(`the year, what to set aside, and his rate at ${width}px`, async ({ page }) => {
    const saved = await open(page, width, rate => [year(rate)]);
    const line = page.getByTestId("desk-book").getByTestId("tax-line");
    await expect(line).toHaveText("2026 tax· set aside ~$3,600 ▾");
    await line.getByRole("button").click();
    await expect(line).toContainText("2026 realized +$25,012");
    await expect(line.getByRole("listitem")).toHaveText(["Individual+$12,000", "Roth IRA · not taxed+$13,012"]);
    const rate = line.getByLabel("Set-aside rate, percent");
    await rate.fill("24");
    await rate.press("Enter");
    await rate.blur(); // leaving the field while it saves does not save twice
    await expect(line.getByRole("button")).toContainText("set aside ~$2,880");
    await rate.fill("140"); // not a rate: put back, never saved
    await rate.blur();
    await expect(rate).toHaveValue("24");
    expect(saved).toEqual([24]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    if (process.env.SHOT) await line.scrollIntoViewIfNeeded().then(() => page.screenshot({ path: `${process.env.SHOT}-${width}.png` }));
  });
}

test("IRA trades alone set nothing aside, and a year with nothing realized shows no line", async ({ page }) => {
  await open(page, 1440, () => [{ year: 2026, realized: 500, taxable: 0, set_aside: 0, accounts: [{ label: "Roth IRA", usd: 500, taxed: false }] }]);
  await expect(page.getByTestId("tax-line")).toHaveText("2026 tax· IRA, not taxed ▾");
  await page.unroute("**/copilot/desk/tax");
  await page.route("**/copilot/desk/tax", route => route.fulfill({ json: { rate: 30, years: [] } }));
  await page.reload();
  await expect(page.getByTestId("desk-book")).toBeVisible();
  await expect(page.getByTestId("tax-line")).toHaveCount(0);
});
