import { expect, test } from "@playwright/test";

const API = `http://127.0.0.1:${Number(process.env.E2E_BACKEND_PORT || 8099)}`;
type Sent = { title: string; body: string; path: string };

// The Sunday leak bill end to end: the real send (e2e/fixtures/leak_bill_week.py seeds the backend test's week and
// runs LeakBill for Sunday Nov 22, 2026 with a capturing sender), then the tap's own path on a phone.
test.afterEach(async ({ request }) => {
  expect((await request.post(`${API}/__test/leak-bill-week?clear=true`)).ok()).toBe(true);
});

for (const [width, height] of [[375, 812], [390, 844]] as const) {
  test(`the Sunday leak bill opens on its own week with the same number, contributors and exclusions at ${width} px`, async ({ page, request }) => {
    const seeded = await request.post(`${API}/__test/leak-bill-week`);
    expect(seeded.ok()).toBe(true);
    const { outcome, sent } = await seeded.json() as { outcome: string; sent: Sent };
    expect(outcome).toBe("sent");
    expect(sent.title).toBe("LEAK BILL · $320");
    expect(sent.path).toBe("/proof?week=2026-11-16");
    await test.info().attach("sunday-leak-push.json", { body: JSON.stringify(sent, null, 2), contentType: "application/json" });

    await page.setViewportSize({ width, height });
    await page.goto(sent.path);
    const card = page.getByRole("region", { name: "Sunday leak bill" });
    await expect(card).toBeVisible();
    // The same week and headline the notification names, in the first viewport.
    await expect(card.getByTestId("leak-bill-week-of")).toHaveText("Sunday leak bill · week of Nov 16 to Nov 22, 2026");
    await expect(card.getByTestId("leak-bill-week-number")).toHaveText("$320");
    await expect(card).toContainText(sent.body.split("\n")[0]);
    expect((await card.getByTestId("leak-bill-week-number").boundingBox())!.y + 40).toBeLessThan(height);
    await page.screenshot({ path: test.info().outputPath(`leak-bill-week-first-${width}.png`) });
    await page.screenshot({ path: test.info().outputPath(`leak-bill-week-full-${width}.png`), fullPage: true });
    // How the number is made: actual against priced by the rules, and the week's result, as the push words them.
    const math = card.getByTestId("leak-bill-week-math");
    await expect(math).toContainText("2 of 5 option trades broke a rule and ended -$580.");
    await expect(math).toContainText("Priced as if each break had followed the rule: -$260.");
    await expect(math).toContainText("The difference is the $320.");
    await expect(math).toContainText("Your week: -$760 on 5 option trades.");
    // The measured contributors, per rule and per trade, adding up to the headline.
    const deep = card.getByTestId("leak-bill-rule-deep_red");
    await expect(deep).toContainText("Held short-dated down 30%+ past an hour · 2 trades");
    await expect(deep).toContainText("cost $220");
    await expect(deep).toContainText("MU 11/18/26 100C (ended -$280)cost $140");
    await expect(deep).toContainText("NBIS 11/18/26 100C (ended -$300)cost $80");
    const add = card.getByTestId("leak-bill-rule-add");
    await expect(add).toContainText("Added below cost · 1 trade");
    await expect(add).toContainText("NBIS 11/18/26 100C (ended -$300)cost $100");
    await expect(card.getByTestId("leak-bill-rule-past_1pm")).toHaveCount(0);
    await expect(card).toContainText("Priced at that minute's last trade, not a quote.");
    // What was left out, by name.
    await expect(card.getByTestId("leak-bill-week-excluded")).toContainText("SNDK 11/18/26 100C: held short-dated past an hour, no minute prices.");
    // The separately reported cut line: its dollars, and how they relate to the headline.
    const cut = card.getByTestId("leak-bill-week-cut");
    await expect(cut).toContainText("Holding past the cut line cost $70, separate from the $320 and not added to it.");
    await expect(cut).toContainText("No priced cut-line trade broke a leak rule above");
    expect(sent.body).toContain("Holding past it cost $70, separate from the $320 and not added to it.");
    // Nothing changed since Sunday, and the ping's own text is one tap away.
    await expect(card.getByTestId("leak-bill-week-changed")).toHaveCount(0);
    await card.getByText("The ping as sent").click();
    await expect(card.getByTestId("leak-bill-week-lines").locator("p")).toHaveText(sent.body.split("\n"));
    // The rest of /proof is still there below it.
    await expect(page.getByTestId("proof-leak")).toBeVisible();
  });
}

test("a bad or missing week leaves /proof as it was", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto("/proof?week=soon");
  await expect(page.getByTestId("proof-leak")).toBeVisible();
  await expect(page.getByRole("region", { name: "Sunday leak bill" })).toHaveCount(0);
});
