import { expect, type Page } from "@playwright/test";

/** Opens the bell (the top bar's, every width) and returns its panel: Needs you now, then every ping sent. */
export async function openBell(page: Page) {
  const panel = page.getByTestId("bell-panel");
  if (!(await panel.isVisible())) await page.getByTestId("desk-bell").click();
  await expect(panel).toBeVisible();
  return panel;
}

/** Opens the thread list's drawer from the top bar's Threads button once the desk has rendered (every width; a phone
 * keeps it in the top row's More). */
export async function openDeskThreads(page: Page) {
  const more = page.getByTestId("desk-top-more");
  await expect(more.or(page.getByRole("button", { name: /^Threads(?:,|$)/ })).first(), "The rendered desk should expose its Threads button").toBeVisible();
  if (await more.isVisible()) {
    if (await page.getByRole("navigation", { name: "Thread list" }).isVisible()) return;
    await more.click();
    await page.getByRole("menuitem", { name: "Threads and previous days" }).click();
    await expect(page.getByRole("navigation", { name: "Thread list" })).toBeVisible();
    return;
  }
  const button = page.getByRole("button", { name: /^Threads(?:,|$)/ });
  await expect(button, "The rendered desk should expose its Threads button").toBeVisible();
  if (await button.getAttribute("aria-pressed") !== "true") await button.click();
  await expect(page.getByRole("navigation", { name: "Thread list" })).toBeVisible();
}

/** The page's own (often faked) clock in epoch seconds, for a mocked route's reply. A reload can land mid-request and take
 * the page's script context with it; the new page's clock answers then, so a poll in flight never fails the test. */
export async function pageSeconds(page: Page): Promise<number> {
  for (;;) {
    try {
      return await page.evaluate(() => Date.now() / 1000);
    } catch (error) {
      if (!/Execution context was destroyed/.test(String(error))) throw error;
    }
  }
}
