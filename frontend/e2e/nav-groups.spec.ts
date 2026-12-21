import { expect, test } from "@playwright/test";

// The sidebar: four primary links led by Dashboard and Proof (Today is retired), two folded groups (the journal's other
// pages, and every rarely used page under More pages), remembered per device. The assistant's view is in browser-access.auth.ts.
const GROUPS = ["Journal", "More pages"];
const PRIMARY = ["Dashboard", "Proof", "Charts", "Trades"];

test("the sidebar shows four links and two collapsed groups; the current page's group opens by itself; choices are remembered", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");
  const sidebar = page.getByRole("navigation").filter({ has: page.getByRole("button", { name: "Journal", exact: true }) });
  await expect(sidebar.getByRole("list").first().getByRole("link")).toHaveText(PRIMARY);
  for (const name of GROUPS) await expect(sidebar.getByRole("button", { name, exact: true })).toHaveAttribute("aria-expanded", "false");
  await expect(sidebar.getByRole("link", { name: "Fills", exact: true })).toHaveCount(0);
  // Assistant access and Deploys sit beside Sync, not in the list.
  await expect(sidebar.getByRole("link", { name: "Deploys", exact: true })).toBeVisible();
  await expect(sidebar.getByTitle("Sync & enrichment status")).toBeVisible();

  // A click opens a group and the device remembers it.
  await sidebar.getByRole("button", { name: "More pages", exact: true }).click();
  await expect(sidebar.getByRole("button", { name: "More pages", exact: true })).toHaveAttribute("aria-expanded", "true");
  await expect(sidebar.getByRole("link", { name: "Radar", exact: true })).toBeVisible();
  await page.reload();
  await expect(sidebar.getByRole("link", { name: "Radar", exact: true })).toBeVisible();
  await sidebar.getByRole("button", { name: "More pages", exact: true }).click();
  await expect(sidebar.getByRole("link", { name: "Radar", exact: true })).toHaveCount(0);
  await page.reload();
  await expect(sidebar.getByRole("button", { name: "Journal", exact: true })).toBeVisible();
  await expect(sidebar.getByRole("link", { name: "Radar", exact: true })).toHaveCount(0);

  // The current page's group opens by itself, closes on a click, and is not remembered once you leave.
  await page.goto("/fills");
  await expect(sidebar.getByRole("button", { name: "Journal", exact: true })).toHaveAttribute("aria-expanded", "true");
  await expect(sidebar.getByRole("link", { name: "Fills", exact: true })).toHaveAttribute("aria-current", "page");
  await sidebar.getByRole("button", { name: "Journal", exact: true }).click();
  await expect(sidebar.getByRole("link", { name: "Fills", exact: true })).toHaveCount(0);
  await sidebar.getByRole("button", { name: "Journal", exact: true }).click();
  await sidebar.getByRole("button", { name: "Journal", exact: true }).click(); // leave it closed
  await sidebar.getByRole("link", { name: "Dashboard", exact: true }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(sidebar.getByRole("button", { name: "Journal", exact: true })).toHaveAttribute("aria-expanded", "false");
  await page.goBack(); // back on the page, its group opens by itself again
  await expect(page).toHaveURL(/\/fills$/);
  await expect(sidebar.getByRole("button", { name: "Journal", exact: true })).toHaveAttribute("aria-expanded", "true");
  await sidebar.getByRole("link", { name: "Dashboard", exact: true }).click();
  await expect(page).toHaveURL(/\/$/);
  await sidebar.getByRole("button", { name: "More pages", exact: true }).click();
  for (const name of ["Signals", "Jo", "Experiments", "Advisor review", "Strategy Lab", "Level 2 lab", "Research Studio", "AI Buildout"]) await expect(sidebar.getByRole("link", { name, exact: true })).toHaveCount(0);  // left the menu; their addresses still open
  await sidebar.getByRole("link", { name: "Company Research", exact: true }).click();
  await expect(page).toHaveURL(/\/research\/companies/);
  await expect(sidebar.getByRole("link", { name: "Dashboard", exact: true })).not.toHaveAttribute("aria-current", "page");
  await expect(page.getByRole("button", { name: "Journal", exact: true })).toHaveAttribute("aria-expanded", "false");
  await page.screenshot({ path: test.info().outputPath("nav-groups-desktop.png") });
});

test("a collapsed journal sidebar survives navigation independently of the chart rail", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/trades");
  const contents = page.getByRole("form", { name: "Search trades" });
  const before = (await contents.boundingBox())!.width;
  await page.getByRole("button", { name: "Collapse navigation" }).click();
  const expand = page.getByRole("button", { name: "Expand navigation" });
  await expect(expand).toBeVisible();
  expect((await contents.boundingBox())!.width).toBeGreaterThan(before);
  await page.getByRole("button", { name: "More", exact: true }).click();
  const menu = page.getByRole("dialog", { name: "Menu" });
  await menu.getByRole("button", { name: "Journal", exact: true }).click();
  await menu.getByRole("link", { name: "Analytics", exact: true }).click();
  await expect(page).toHaveURL(/\/analytics$/);
  await expect(menu).toBeHidden();
  await page.reload();
  await expect(expand).toBeVisible();
  await expand.click();
  await expect(page.getByRole("link", { name: "Analytics", exact: true })).toHaveAttribute("aria-current", "page");
  expect(await page.evaluate(() => localStorage.getItem("tradejournal.charts.nav.v1"))).toBeNull();
});

test("the phone's More menu has the same links and groups; the tab bar leads with Dashboard and Proof", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto("/");
  await expect(page.getByRole("navigation", { name: "Main tabs" }).getByRole("link")).toHaveText(PRIMARY);
  await page.getByRole("button", { name: /^Open menu/ }).click();
  const menu = page.getByRole("dialog", { name: "Menu" });
  await expect(menu.getByRole("list").first().getByRole("link")).toHaveText(PRIMARY);
  for (const name of GROUPS) await expect(menu.getByRole("button", { name, exact: true })).toHaveAttribute("aria-expanded", "false");
  await page.screenshot({ path: test.info().outputPath("nav-menu-phone.png") });
  await menu.getByRole("button", { name: "More pages", exact: true }).click();
  await menu.getByRole("link", { name: "Daily Practice", exact: true }).click();
  await expect(page).toHaveURL(/\/practice$/);
  await expect(menu).toHaveCount(0);
  await page.getByRole("button", { name: /^Open menu/ }).click();
  await expect(menu.getByRole("button", { name: "More pages", exact: true })).toHaveAttribute("aria-expanded", "true");
  await expect(menu.getByRole("link", { name: "Deploys", exact: true })).toBeVisible();
});
