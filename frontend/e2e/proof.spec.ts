import { expect, test as base } from "@playwright/test";
import type { ProvingGround, ProvingGroundRow } from "../components/copilot/DeskProving";

const API = `http://127.0.0.1:${Number(process.env.E2E_BACKEND_PORT || 8099)}`;
const PROVING_GROUND = "**/copilot/desk/proving-ground";

const test = base.extend<{ browserErrors: void }>({
  browserErrors: [async ({ page }, use) => {
    const errors: string[] = [];
    page.on("pageerror", error => errors.push(error.message));
    page.on("console", message => {
      if (message.type() !== "error") return;
      const url = message.location().url;
      const text = message.text();
      // Only the proving-ground read is checked here; the 500 is the error-state test's own stub. Other routes'
      // fixture 404/503s predate this card, and the older tests only ever checked page errors.
      if (url.endsWith("/copilot/desk/proving-ground") && !text.includes("status of 500")) errors.push(`${text} @ ${url}`);
    });
    await use();
    expect(errors).toEqual([]);
  }, { auto: true }],
});

function paperSource(source: string, name: string, progress: Partial<ProvingGroundRow> = {}): ProvingGroundRow {
  return { source, name, closed: 0, counted: 0, green: 0, pnl: 0, pnl_2x: 0, avg: null, open: 0, unresolved: 0, exits: {},
    days: 0, reviewed_days: 0, score: null, graduated: false, status: "PAPER · 0 of 20 days, 0 of 40 trades", ...progress };
}

const PROVING_EMPTY: ProvingGround = {
  enabled: false, graduate_trades: 40, graduate_days: 20, graduate_score: 3.2, review_days: 10,
  bracket: { take_profit: 0.2, stop: 0.15, hold_minutes: 60, flat_minutes: 5 },
  board: [paperSource("radar_setup", "Radar setup"), paperSource("jo_morning", "Jo's morning picks"),
    paperSource("open_window", "9:45 MU/NBIS rule"), paperSource("radar_flag_news", "Radar flags with a headline"),
    paperSource("radar_flag_far", "Radar flags, 3-6 week contract")],
  recent: [],
};

test.beforeEach(async ({ request }) => {
  expect((await request.post(`${API}/__test/exit-habits-seed`)).ok()).toBe(true);
  expect((await request.post(`${API}/__test/radar-seed`)).ok()).toBe(true);
  expect((await request.post(`${API}/__test/outcomes-seed`)).ok()).toBe(true);
});

for (const [size, width, height] of [["desktop", 1440, 1000], ["phone", 390, 844]] as const) {
  test(`proof page states every verdict with its rule and sample on ${size}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await page.goto("/proof");
    // The separate expiry and give-back series still shows this week's loss.
    await expect(page.getByTestId("proof-leak-number")).toHaveText("$0");
    await expect(page.getByTestId("proof-leak-weeks").locator("div")).toHaveCount(12);
    await page.getByTestId("proof-leak").screenshot({ path: test.info().outputPath(`proof-leak-${size}.png`) });
    const remainder = page.locator("details").filter({ hasText: "Exit habits and other evidence" });
    await expect(page.getByRole("region", { name: "Which pings you acted on" })).toBeVisible();
    await expect(page.getByText("Did I act on my cut pings, and what did holding cost?", { exact: true })).toBeVisible();
    await expect(remainder).not.toHaveAttribute("open", "");
    await expect(page.getByTestId("proof-alerts-verdict")).toBeHidden();
    await expect(remainder.locator("details")).toHaveCount(0);
    await page.screenshot({ path: test.info().outputPath(`proof-primary-${size}.png`) });
    await remainder.locator("summary").click();
    await expect(remainder).toHaveAttribute("open", "");
    // Alerts: every seeded trade predates the alerts, so nothing is claimed.
    const alerts = page.getByTestId("proof-alerts-verdict");
    await expect(alerts).toContainText("Not enough data");
    await expect(alerts).toContainText("0 of 30 trades closed since the alerts went live.");
    await expect(alerts).toContainText("Sample: 0 of the last 30 trades since 2026-10-21 vs 2 before");
    await expect(alerts).toContainText("2 standard errors");
    const card = page.getByRole("region", { name: "Exit habits and alert follow-up" });
    await expect(card).toContainText("What you did after 3 alerts");
    // Before and after: the frozen baseline beside the seeded alerts once settled (AAPL's trim counts though the rest is open).
    const beforeAfter = card.getByTestId("proof-alert-before-after");
    await expect(beforeAfter.getByTestId("before-after-giveback")).toContainText("22% · 55 of 247");
    await expect(beforeAfter.getByTestId("before-after-giveback")).toContainText("100% · 1 of 1");
    await expect(beforeAfter.getByTestId("before-after-hold_hour")).toContainText("11% · 54 of 485");
    await expect(beforeAfter.getByTestId("before-after-hold_hour")).toContainText("0% · 0 of 1");
    await expect(beforeAfter.getByTestId("before-after-expiry_first")).toContainText("13% · 7 of 53");
    await expect(beforeAfter).toContainText("Since Oct 21");
    await expect(beforeAfter).toContainText("does not show that the alerts caused it");
    await expect(card).toContainText("does not establish that alerts caused a change");
    await expect(card).toContainText("not a guaranteed exit price");
    await expect(page.getByTestId("proof-alert-feedback")).toContainText("of 3 alerts have feedback.");
    await expect(page.getByTestId("proof-alert-feedback")).toContainText("Unanswered");
    await expect(page.getByTestId("proof-alert-feedback")).toContainText("Unanswered does not mean unseen or unhelpful.");
    // The habits against baseline, counts only, and each alert's follow-up (moved here from the Dashboard card).
    await expect(card).toContainText("0 since phone alerts went live on Oct 21, against 2 before");
    await expect(card).toContainText("Too few trades yet to read a change");
    await expect(card).not.toContainText(/improv|grade|score/i);
    const expired = card.getByTestId("habit-expired_worthless");
    await expect(expired).toContainText("Since Oct 21 (0 of 30 so far)");
    await expect(expired).toContainText("no trades");
    await expect(expired).toContainText("1 of 2 · 50% · -$300");
    await expect(card.getByTestId("habit-green_to_red")).toContainText("2 trades, no data"); // no path metrics in the seed
    const rows = card.getByTestId("exit-habits-alert");
    await expect(rows).toHaveCount(3);
    const nvda = rows.filter({ hasText: "NVDA" });
    await expect(nvda).toContainText("Gave back its gain");
    await expect(nvda).toContainText("Closed within 15 min");
    await expect(nvda).toContainText("Your result was $250 above the recorded midpoint value at the alert."); // 5 sold at $700 vs a $650 mark
    const tsla = rows.filter({ hasText: "TSLA" });
    await expect(tsla).toContainText("Held an hour");
    await expect(tsla).toContainText("Let it expire");
    await expect(tsla).toContainText("Your result was $240 below the recorded midpoint value at the alert.");
    const aapl = rows.filter({ hasText: "AAPL" });
    await expect(aapl).toContainText("Trimmed within 15 min");
    await expect(aapl).toContainText("Still open, so there is no result yet.");
    await expect(nvda.getByRole("link")).toHaveAttribute("href", /^\/trades\/[0-9a-f-]{36}\?alert=[0-9a-f-]{36}$/); // the alert itself, not just its trade
    // Radar: one sample event, unrated.
    const radar = page.getByTestId("proof-radar-verdict");
    await expect(radar).toContainText("Not enough data");
    await expect(radar).toContainText("0 of 20 rated events needed.");
    await expect(radar).toContainText("Rule: Helping: at least 20 rated events with 40%+ rated useful");
    const radarCard = page.getByRole("region", { name: "Does Radar find what you'd miss, early enough?" });
    await expect(radarCard).toContainText("1 event over 1 session of radar-rules-sample: 1 stock, 0 group");
    await expect(radarCard.getByText("Not rated").locator("..")).toContainText("1");
    // The real route is available without turning on Copilot Lab.
    await expect(page.getByTestId("proof-proving-board").getByRole("listitem")).toHaveCount(5);
    // Planning: a secondary read; every seeded trade predates the plan card, so nothing is claimed.
    const planningCard = page.getByRole("region", { name: "Do planned trades do better?" });
    await expect(planningCard).toContainText("A secondary read, not a third proof.");
    const planning = page.getByTestId("proof-planning-verdict");
    await expect(planning).toContainText("Not enough data");
    await expect(planning).toContainText("0 planned and 0 unplanned of 20 each needed.");
    await expect(planning).toContainText("Sample: 0 planned vs 0 unplanned closed long options since 2026-10-25; 0 with a late plan, not counted");
    await expect(planning).toContainText("by 2 standard errors (clustered by entry day)");
    await expect(page.getByTestId("proof-planning-caveat")).toContainText("Selection-biased");
    await expect(page.getByTestId("proof-planning-caveat")).toContainText("not that planning causes it");
    await expect(planningCard.getByTestId("plan-group-planned")).toContainText("0 trades");
    await expect(planningCard.getByTestId("plan-group-late")).toContainText("shown, not counted");
    // Outcomes: counts and price paths per kind, no verdict.
    const outcomesCard = page.getByRole("region", { name: "Outcomes" });
    await expect(page.getByTestId("proof-outcomes-caveat")).toHaveText("Counts and price paths, not causation.");
    const pings = outcomesCard.getByTestId("outcome-kind-ping");
    await expect(pings).toContainText("Phone pings");
    await expect(pings).toContainText("2 · 1 held");
    await expect(pings).toContainText("-10.0% of 2"); // the median of -12% and -8%
    await expect(pings).toContainText("closed 1 · entered 1");
    await expect(pings).toContainText("-$40");
    await expect(outcomesCard.getByTestId("outcome-kind-radar_event")).toContainText("+$4");
    await expect(outcomesCard.getByTestId("outcome-kind-plan")).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
    await page.screenshot({ path: test.info().outputPath(`proof-${size}.png`), fullPage: true });
  });
}

test("the trade page lists what the underlying did after each ping", async ({ page }) => {
  const habits = await (await page.request.get("/api/backend/analytics/exit-habits")).json();
  const nvda = habits.alerts.find((a: { contract: string }) => a.contract.startsWith("NVDA"));
  await page.goto(`/trades/${nvda.trade_id}`);
  const alerts = page.getByTestId("trade-phone-alerts");
  await expect(alerts).toContainText("+1h −4% · +1d −12%");
  await alerts.screenshot({ path: test.info().outputPath("trade-phone-alerts-outcome.png") });
});

for (const [size, width, height, symbol] of [["desktop", 1440, 1000, "AAPL"], ["phone", 390, 844, "TSLA"]] as const) {
  test(`alert feedback survives a lost save response, reload and stale edit on ${size}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    const initial = await (await page.request.get("/api/backend/analytics/exit-habits")).json();
    const alert = initial.alerts.find((a: { contract: string }) => a.contract.startsWith(symbol));
    const baseVersion = alert.feedback?.version ?? 0;
    const endpoint = `/trades/${alert.trade_id}/phone-alerts/${alert.id}/feedback`;
    await page.goto(`/trades/${alert.trade_id}?alert=${alert.id}`);
    const form = page.getByTestId("position-alert-feedback");
    if (alert.feedback) await form.getByRole("button", { name: "Edit feedback" }).click();
    if (!alert.feedback) await expect(form.getByRole("button", { name: "Save feedback" })).toBeDisabled();
    await form.getByRole("radio", { name: "Prompted a review" }).check();
    await form.getByLabel("Reason (optional)").fill("Rechecked my original thesis.");
    let writes = 0;
    await page.route(`**${endpoint}`, async route => {
      if (++writes === 1) {
        const committed = await route.fetch();
        expect(committed.ok()).toBe(true);
        await route.abort("failed"); // server saved it; the browser never received the acknowledgement
      } else await route.continue();
    });
    await form.getByRole("button", { name: "Save feedback" }).click();
    await expect(form.getByRole("alert")).toBeVisible();
    await expect(form.getByLabel("Reason (optional)")).toHaveValue("Rechecked my original thesis.");
    await form.getByRole("button", { name: "Save feedback" }).click();
    await expect(form.getByRole("status")).toContainText("Saved: Prompted a review");
    await expect(form.getByRole("status")).toContainText("ET");
    await page.reload();
    await expect(form).toContainText("Rechecked my original thesis.");
    const saved = await (await page.request.get("/api/backend/analytics/exit-habits")).json();
    expect(saved.alerts.find((a: { id: string }) => a.id === alert.id).feedback.version).toBe(baseVersion + 1);
    expect(saved.feedback.responded).toBe(initial.feedback.responded + (alert.feedback ? 0 : 1));
    expect(saved.feedback.unanswered + saved.feedback.responded).toBe(saved.feedback.total);
    await form.scrollIntoViewIfNeeded();
    await form.screenshot({ path: test.info().outputPath(`alert-feedback-saved-${size}.png`) });

    await form.getByRole("button", { name: "Edit feedback" }).click();
    await form.getByRole("radio", { name: "Too late" }).check();
    await form.getByLabel("Reason (optional)").fill("My unsaved draft");
    // Another tab updates first: the stale form must not overwrite it.
    expect((await page.request.put(`/api/backend${endpoint}`, { data: {
      rating: "already_aware", reason: "I was already reviewing it.", base_version: baseVersion + 1,
    } })).ok()).toBe(true);
    await form.getByRole("button", { name: "Save feedback" }).click();
    await expect(form.getByRole("alert")).toContainText("Feedback may have changed");
    await expect(form.getByLabel("Reason (optional)")).toHaveValue("My unsaved draft");
    await expect(form.getByRole("button", { name: "Save feedback" })).toBeDisabled();
    await form.getByRole("button", { name: "Reload saved feedback" }).click();
    await expect(form.getByRole("status")).toContainText("Saved: Already aware");
    await form.getByRole("button", { name: "Edit feedback" }).click();
    await form.getByRole("radio", { name: "Not useful" }).check();
    await form.getByRole("button", { name: "Cancel edit" }).click();
    await expect(form.getByRole("status")).toContainText("Saved: Already aware");
    await form.getByRole("button", { name: "Edit feedback" }).click();
    await form.scrollIntoViewIfNeeded();
    await form.screenshot({ path: test.info().outputPath(`alert-feedback-edit-${size}.png`) });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
    await page.goto("/proof");
    await page.getByText("Exit habits and other evidence", { exact: true }).click();
    const summary = page.getByTestId("proof-alert-feedback");
    await expect(summary).toContainText(`${saved.feedback.responded} of 3 alerts have feedback.`);
    await expect(page.getByTestId("exit-habits-alert").filter({ hasText: symbol })).toContainText("Your feedback: Already aware");
    await expect(page.getByTestId("exit-habits-alert").filter({ hasText: symbol })).toContainText("I was already reviewing it.");
    await summary.screenshot({ path: test.info().outputPath(`alert-feedback-proof-${size}.png`) });
  });
}

test("cut-line actions and measured holding results lead Proof, with open and unscored pings separate", async ({ page }) => {
  const cut = { kind: "cut_cross", kind_label: "Crossed cut line", pings: 5, acted: 2, ignored: 2, unscored: 1,
    same_minute: 1, ignored_closed: 1, ignored_open: 1, ignored_vs_alert_usd: -70 };
  await page.route("**/copilot/desk/ping-week", route => route.fulfill({ json: { act_minutes: 15,
    last_week: { ended: "2026-11-22", kinds: [cut], cut_coverage: { late: 1, late_reasons: {}, last_trade: 0, minute_bar: 0, unpriced_minutes: 2 } },
    this_week: { since: "2026-11-22", kinds: [{ ...cut, ignored_vs_alert_usd: 0 }] } } }));
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/proof");
  const last = page.getByTestId("ping-week-last");
  await expect(last.getByTestId("cut-readout")).toBeInViewport({ ratio: 1 });
  await expect(last).toContainText("2 of 4");
  await expect(last).toContainText("4 scored · 1 unscored");
  await expect(last).toContainText("-$70");
  await expect(last).toContainText("1 ignored and closed");
  await expect(last).toContainText("1 still open");
  await expect(last).toContainText("1 same-minute sale");
  await expect(last).toContainText("Late cut-line pings: 1");
  await expect(page.getByTestId("ping-week-this")).toContainText("$0");
  expect((await last.boundingBox())!.y).toBeLessThan((await page.getByTestId("proof-leak").boundingBox())!.y);
  await page.screenshot({ path: test.info().outputPath("cut-week-phone.png") });
});

test("no pings, none scored, and a failed scorecard are distinct", async ({ page }) => {
  await page.route("**/copilot/desk/ping-week", route => route.fulfill({ json: { act_minutes: 15,
    last_week: { ended: "2026-11-22", kinds: [] },
    this_week: { since: "2026-11-22", kinds: [{ kind: "cut_cross", pings: 1, acted: 0, ignored: 0, unscored: 1, ignored_closed: 0, ignored_open: 0, ignored_vs_alert_usd: 0 }] } } }));
  await page.goto("/proof");
  await expect(page.getByTestId("ping-week-last")).toContainText("No position pings.");
  await expect(page.getByTestId("cut-readout")).toContainText("No closed comparison");
  await expect(page.getByTestId("cut-readout")).not.toContainText("$0");
  await page.route("**/copilot/desk/ping-week", route => route.fulfill({ status: 503 }));
  await page.reload();
  await expect(page.getByText("Ping scorecard could not load.")).toBeInViewport();
  await expect(page.getByText("No position pings.")).toHaveCount(0);
});

test("the live cut pings (hour guard, deep red) lead Proof while the line-cross ping is off", async ({ page }) => {
  const kind = (k: string, label: string, pings: number, acted: number, closed: number, open: number, usd: number) => ({
    kind: k, kind_label: label, pings, acted, ignored: pings - acted, unscored: 0, ignored_closed: closed, ignored_open: open,
    ignored_better: usd > 0 ? 1 : 0, ignored_worse: usd < 0 ? 1 : 0, ignored_vs_alert_usd: usd });
  await page.route("**/copilot/desk/ping-week", route => route.fulfill({ json: { act_minutes: 15,
    last_week: { ended: "2026-11-22", kinds: [kind("giveback", "Give-back", 2, 1, 1, 0, 40), kind("deep_red", "Deep red past the hour", 3, 1, 2, 0, -310),
      kind("hold_hour", "Held an hour", 4, 3, 1, 0, -120)] },
    this_week: { since: "2026-11-22", kinds: [kind("giveback", "Give-back", 1, 0, 1, 0, 20)] } } }));
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/proof");
  const last = page.getByTestId("ping-week-last");
  const readouts = last.getByTestId("cut-readout");
  await expect(readouts).toHaveCount(2);
  await expect(readouts.nth(0)).toContainText("Held an hour · acted on");
  await expect(readouts.nth(0)).toContainText("3 of 4");
  await expect(readouts.nth(1)).toContainText("Deep red past the hour · acted on");
  await expect(readouts.nth(1)).toContainText("1 of 3");
  await expect(readouts.nth(1)).toContainText("-$310");
  await expect(last.getByTestId("ping-week-kind")).toHaveCount(1);
  await expect(last.getByTestId("ping-week-kind")).toContainText("Give-back");
  await expect(readouts.nth(0)).toBeInViewport();
  await expect(page.getByTestId("ping-week-this")).toContainText("No cut pings.");
  await page.getByTestId("ping-week-last").screenshot({ path: test.info().outputPath("proof-live-cut-pings-phone.png") });
});

test("the ping scorecard says per ping type what he acted on and what ignoring cost", async ({ page }) => {
  const kind = (k: string, label: string, pings: number, acted: number, closed: number, open: number, usd: number) => ({
    kind: k, kind_label: label, pings, acted, ignored: pings - acted, ignored_closed: closed, ignored_open: open,
    ignored_better: usd > 0 ? 1 : 0, ignored_worse: usd < 0 ? 1 : 0, ignored_vs_alert_usd: usd });
  await page.route("**/copilot/desk/ping-week", route => route.fulfill({ json: { act_minutes: 15,
    last_week: { ended: "2026-11-22", cut_coverage: { late: 1, late_reasons: { "Fill first seen over 15 minutes after the buy": 1 },
      last_trade: 2, minute_bar: 3, unpriced_minutes: 4.5 }, kinds: [kind("giveback", "Give-back", 3, 1, 1, 1, 100), kind("expiry_first", "Expires today", 2, 1, 1, 0, -450)] },
    this_week: { since: "2026-11-22", kinds: [] } } }));
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/proof");
  const last = page.getByTestId("ping-week-last");
  await expect(last).toContainText("Week ending Nov 22");
  await expect(last).toContainText("Late cut-line pings: 1");
  await expect(last).toContainText("Fill first seen over 15 minutes after the buy (1)");
  await expect(last).toContainText("Crosses caught by last trade: 2 · By minute bar: 3");
  await expect(last).toContainText("Minutes without a usable midpoint across positions: 4.5");
  await expect(last.getByTestId("ping-week-kind").first()).toContainText("Give-backacted on 1 of 3Ignoring 1 paid $100 (1 still open).");
  await expect(page.getByRole("region", { name: "Which pings you acted on" })).toContainText("sold within 15 minutes of the ping");
  await expect(last.getByTestId("ping-week-kind").nth(1)).toContainText("Ignoring 1 cost $450.");
  await expect(page.getByTestId("ping-week-this")).toContainText("No position pings.");
  await page.getByRole("region", { name: "Which pings you acted on" }).screenshot({ path: test.info().outputPath("proof-ping-week-phone.png") });
});

for (const [size, width, height] of [["desktop", 1440, 1000], ["phone", 390, 844]] as const) {
  test(`the paper auto-exit says what selling automatically would have done on ${size}`, async ({ page }) => {
    const row = (contract: string, state: string, paper: number, actual: number | null, diff: number | null, extra = {}) => ({
      contract, at: 1795794600, pnl_pct: -24.5, contracts: 2, paper_usd: paper, state, actual_usd: actual, how: state === "closed" ? "sold" : null,
      why: null, paper_minus_actual_usd: diff, ...extra });
    await page.route("**/copilot/desk/ping-week", route => route.fulfill({ json: { act_minutes: 15,
      last_week: { ended: "2026-11-22", kinds: [] }, this_week: { since: "2026-11-22", kinds: [] },
      paper_cut: { enabled: true, rule: { days: 3, down_pct: 20, minutes: 60 }, observed: 3, closed: 2, open: 1, not_measured: 0,
        paper_better: 1, paper_worse: 1, paper_minus_actual_usd: 240,
        rows: [row("SPY 11/30/26 590C", "open", 300, null, null), row("NBIS 12/2/26 95C", "closed", 300, 0, 300, { how: "expired" }),
          row("MU 12/1/26 110P", "closed", 300, 360, -60)] } } }));
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.setViewportSize({ width, height });
    await page.goto("/proof");
    const section = page.getByTestId("paper-cut");
    await expect(page.getByRole("region", { name: "Which pings you acted on" }).getByTestId("paper-cut")).toHaveCount(0);
    await expect(section).toBeHidden();
    await page.getByText("Exit habits and other evidence", { exact: true }).click();
    await expect(section).toBeVisible();
    await expect(section).toContainText("Paper auto-exit: 3 days or less to expiry, down 20% after 60 min");
    await expect(page.getByTestId("paper-cut-line")).toHaveText(
      "Selling automatically would have made $240 more across 2 closed positions (better on 1, worse on 1); 1 still open.");
    await expect(section).toContainText("paper $300, you got $0 (expired)");
    await expect(section).toContainText("paper $300, still open");
    await expect(section).toContainText("still use 30%");
    expect(await section.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
    await section.screenshot({ path: test.info().outputPath(`proof-paper-cut-${size}.png`) });
    expect(errors).toEqual([]);
  });
}

test("the paper auto-exit stays hidden while off with nothing recorded", async ({ page }) => {
  await page.route("**/copilot/desk/ping-week", route => route.fulfill({ json: { act_minutes: 15,
    last_week: { ended: "2026-11-22", kinds: [] }, this_week: { since: "2026-11-22", kinds: [] },
    paper_cut: { enabled: false, rule: { days: 3, down_pct: 20, minutes: 60 }, observed: 0, closed: 0, open: 0, not_measured: 0,
      paper_better: 0, paper_worse: 0, paper_minus_actual_usd: null, rows: [] } } }));
  await page.goto("/proof");
  await expect(page.getByTestId("ping-week-this")).toContainText("No position pings.");
  await page.getByText("Exit habits and other evidence", { exact: true }).click();
  await expect(page.getByTestId("paper-cut")).toHaveCount(0);
});

test("proving ground card shows graduation progress toward 40 trades on desktop and phone", async ({ page }) => {
  await page.route(PROVING_GROUND, route => route.fulfill({ json: { ...PROVING_EMPTY, enabled: true, board: [
    paperSource("radar_setup", "Radar setup", { graduated: true, closed: 42, counted: 42, days: 22, reviewed_days: 20,
      score: 4.1, green: 29, pnl: 780, pnl_2x: 510, status: "Graduated" }),
    paperSource("jo_morning", "Jo's morning picks", { closed: 28, counted: 26, days: 14, reviewed_days: 10,
      score: 2.4, green: 16, pnl: 190, pnl_2x: 60, open: 1, status: "PAPER · 14 of 20 days, 26 of 40 trades" }),
    paperSource("open_window", "9:45 MU/NBIS rule", { closed: 40, counted: 40, days: 20, reviewed_days: 20,
      score: 1.8, green: 21, pnl: 40, pnl_2x: -90, unresolved: 1, status: "PAPER · score 1.8 of 3.2, next look at day 30" }),
    ...PROVING_EMPTY.board.slice(3),
  ] } }));
  for (const [size, width, height] of [["desktop", 1440, 1000], ["phone", 390, 844]] as const) {
    await page.setViewportSize({ width, height });
    await page.goto("/proof");
    await page.getByText("Exit habits and other evidence", { exact: true }).click();
    const card = page.getByRole("region", { name: "Proving ground graduation" });
    await expect(card).toContainText("1 of 5 sources graduated: Radar setup.");
    await expect(card).toContainText("40 closed paper trades");
    await expect(card).toContainText("20 completed sessions");
    await expect(card).toContainText("score ≥ 3.2 (reviewed every 10 sessions)");
    await expect(card).toContainText("positive net at 2× spread");
    await expect(card.getByRole("listitem")).toHaveCount(5);

    const jo = card.getByTestId("proof-proving-jo_morning");
    await expect(jo).toContainText("26 / 40 (+2 today)");
    await expect(jo).toContainText("+1 open");
    await expect(jo).toContainText("14 / 20 · score 2.4 / 3.2");
    const trades = jo.getByRole("progressbar", { name: "Jo's morning picks paper trades" });
    await expect(trades).toHaveAttribute("aria-valuenow", "26");
    await expect(trades).toHaveAttribute("aria-valuemax", "40");
    const sessions = jo.getByRole("progressbar", { name: "Jo's morning picks completed sessions" });
    await expect(sessions).toHaveAttribute("aria-valuenow", "14");
    await expect(sessions).toHaveAttribute("aria-valuemax", "20");

    const radar = card.getByTestId("proof-proving-radar_setup");
    await expect(radar).toContainText("Graduated");
    await expect(radar).toContainText("+$780");
    const radarTrades = radar.getByRole("progressbar", { name: "Radar setup paper trades" });
    await expect(radarTrades).toHaveAttribute("aria-valuenow", "40");
    await expect(radarTrades).toHaveAttribute("aria-valuetext", "42 of 40");
    const open = card.getByTestId("proof-proving-open_window");
    await expect(open).toContainText("(2× spread −$90)");
    await expect(open).toContainText("1 unresolved");
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
    await card.screenshot({ path: test.info().outputPath(`proof-proving-${size}.png`) });
  }
});

test("a source that had its full sample and failed the score is not called closest", async ({ page }) => {
  await page.route(PROVING_GROUND, route => route.fulfill({ json: { ...PROVING_EMPTY, enabled: true, board: [
    paperSource("radar_setup", "Radar setups", { closed: 43, counted: 43, days: 22, reviewed_days: 20, score: -3.5, pnl: -900,
      status: "PAPER · score -3.5 of 3.2, next look at day 30" }),
    paperSource("jo_morning", "Jo's morning picks", { closed: 12, counted: 12, days: 9 }), ...PROVING_EMPTY.board.slice(2),
  ] } }));
  await page.goto("/proof");
  await page.getByText("Exit habits and other evidence", { exact: true }).click();
  await expect(page.getByRole("region", { name: "Proving ground graduation" }))
    .toContainText("0 of 5 sources graduated. Most tested: Radar setups, not passed after 43 trades (score -3.5 of 3.2, next look at day 30).");
});

test("proving ground card handles off-with-zero-trades and error states", async ({ page }) => {
  await page.route(PROVING_GROUND, async route => {
    await expect(page.getByRole("region", { name: "Proving ground graduation", includeHidden: true }).getByRole("status", { includeHidden: true })).toHaveText("Loading proving ground…");
    await route.fulfill({ json: PROVING_EMPTY });
  }, { times: 1 });
  await page.goto("/proof");
  await page.getByText("Exit habits and other evidence", { exact: true }).click();
  const card = page.getByRole("region", { name: "Proving ground graduation" });
  await expect(card.getByText("Off", { exact: true })).toBeVisible();
  await expect(card).toContainText("Proving ground is off; no closed paper trades yet.");
  await expect(card).toContainText("currently off");

  await page.route(PROVING_GROUND, route => route.fulfill({ status: 500 }));
  await page.reload();
  await page.getByText("Exit habits and other evidence", { exact: true }).click();
  await expect(card.getByRole("status")).toHaveText("Proving ground could not load.");
});

const alt = (positions: number, difference: number, better: number) => ({ positions, alternative: 0, as_traded: 0, difference,
  difference_per_premium_pct: null, alternative_did_better: better });

for (const [size, width, height] of [["desktop", 1440, 1000], ["phone", 390, 844]] as const) {
  test(`the spread comparison says what a debit spread would have made against his contract on ${size}`, async ({ page }) => {
    const all = { spread: alt(6, 180, 4), deeper: alt(6, -40, 2), later: alt(5, 95, 3), shares: alt(4, -210, 1) };
    await page.route("**/analytics/expressions", route => route.fulfill({ json: { enabled: true, recording: true, positions: 9, counted: 6,
      left_out: { "still open or incomplete": 2, "a snapshot too far from its fill": 1 }, all,
      "same session": { positions: 4, spread: alt(4, 60, 2), deeper: alt(4, -10, 1), later: alt(3, 20, 2), shares: alt(2, -90, 0) },
      "past the entry session": { positions: 2, spread: alt(2, 120, 2), deeper: alt(2, -30, 1), later: alt(2, 75, 1), shares: alt(2, -120, 1) },
      recent: [{ ticker: "NBIS", option_type: "call", strike: 95, expiration: "2026-12-05", opened_at: 1795794600, held: "past the entry session",
        premium: 420, pnl: { as_traded: -300, spread: -140, deeper: -320 } },
        { ticker: "MU", option_type: "put", strike: 110, expiration: "2026-12-01", opened_at: 1795794000, held: "same session",
          premium: 300, pnl: { as_traded: 90, deeper: 110 } }] } }));
    await page.setViewportSize({ width, height });
    await page.goto("/proof");
    await page.getByText("Exit habits and other evidence", { exact: true }).click();
    await expect(page.getByTestId("expressions-line")).toHaveText(
      "A debit spread would have made $180 more than your contract across 6 closed positions (better on 4).");
    await expect(page.getByTestId("expressions-spread")).toContainText("Debit spread6+$180+$60+$1204 of 6");
    await expect(page.getByTestId("expressions-shares")).toContainText("-$210");
    await expect(page.getByTestId("expressions-recent")).toContainText("NBIS 95C (held): yours -$300, spread -$140");
    await expect(page.getByTestId("expressions-recent")).toContainText("MU 110P: yours +$90, no spread");
    const card = page.getByRole("region", { name: "Your contract vs a spread" });
    await expect(card).toContainText("left out: 2 still open or incomplete, 1 a snapshot too far from its fill");
    expect(await card.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
    await card.screenshot({ path: test.info().outputPath(`proof-expressions-${size}.png`) });
  });
}

test("the spread comparison names its switch while the recorder is off", async ({ page }) => {
  await page.route("**/analytics/expressions", route => route.fulfill({ json: { enabled: false, recording: false } }));
  await page.goto("/proof");
  await page.getByText("Exit habits and other evidence", { exact: true }).click();
  await expect(page.getByTestId("expressions-line")).toHaveText("Off. Switch: EXPRESSION_RECORDER_ENABLED.");
  await expect(page.getByTestId("expressions-table")).toHaveCount(0);
});

test("the spread line says when counted positions had no spread to build", async ({ page }) => {
  await page.route("**/analytics/expressions", route => route.fulfill({ json: { enabled: true, recording: true, positions: 2, counted: 2,
    left_out: {}, all: { spread: alt(0, 0, 0), deeper: alt(2, 30, 1), later: alt(0, 0, 0), shares: alt(0, 0, 0) },
    "same session": { positions: 2, spread: alt(0, 0, 0), deeper: alt(2, 30, 1), later: alt(0, 0, 0), shares: alt(0, 0, 0) },
    "past the entry session": { positions: 0, spread: alt(0, 0, 0), deeper: alt(0, 0, 0), later: alt(0, 0, 0), shares: alt(0, 0, 0) },
    recent: [] } }));
  await page.goto("/proof");
  await page.getByText("Exit habits and other evidence", { exact: true }).click();
  await expect(page.getByTestId("expressions-line")).toHaveText("2 closed positions counted; no spread could be built for any of them yet.");
  await expect(page.getByTestId("expressions-deeper")).toContainText("+$30");
});

const ticketEndings = { exit: { trades: 0, net: 0 }, stop: { trades: 0, net: 0 }, target: { trades: 0, net: 0 }, you: { trades: 0, net: 0 }, expired: { trades: 0, net: 0 } };

test("paper ticket trades start at 0 of 30 and say how to add one", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/proof"); // the real route: no ticket trade in the seed
  const card = page.getByRole("region", { name: "Paper ticket trades" });
  await expect(card.getByTestId("paper-ticket-line")).toHaveText("No ticket trades yet. Buy a call or put on paper and it counts here once it closes.");
  await expect(card.getByRole("progressbar", { name: "Finished paper ticket trades" })).toHaveAttribute("aria-valuenow", "0");
  await expect(card).toContainText("0 / 30");
  await expect(card.getByTestId("paper-ticket-timing")).toHaveCount(0);
  await card.screenshot({ path: test.info().outputPath("proof-paper-ticket-empty.png") });
});

for (const [size, width, height] of [["desktop", 1440, 1000], ["phone", 390, 844]] as const) {
  test(`paper ticket trades show costs, exit timing, landing and holding on ${size}`, async ({ page }) => {
    const row = (label: string, net: number, ending: string, timing: string | null, past: number | null) => ({ label, closed_at: 1798214400, net, ending, timing, past_pct: past });
    await page.route("**/analytics/paper-ticket", route => route.fulfill({ json: { enabled: true, target: 30, commission: 0.65, late_seconds: 180,
      closed: 12, open: 1, left_open: 0, unsettled: 1, verdict: "too_few", net: -141.6, average: -11.8, error: 21.4, wins: 5,
      endings: { exit: { trades: 5, net: -310 }, stop: { trades: 2, net: -120 }, target: { trades: 1, net: 140 }, you: { trades: 3, net: 210 }, expired: { trades: 1, net: -61.6 } },
      timing: { on_time: 7, late: 1, unmeasured: 0, missed: 1, slowest_seconds: 420 },
      price_exits: { n: 5, median_pct: 4.2, worst_pct: 16, usd: -88 }, stock_stops: { n: 2, median_pct: 0.3, worst_pct: 0.5 },
      holding: { compared: 4, better: 3, worse: 1, usd: 265, not_expired: 3, no_close: 0 },
      recent: [row("NBIS $100 Call 1/8/27", -84.6, "exit", "late", 16), row("MU $110 Put 12/31/26", 72, "you", null, null), row("SPY $590 Call 12/28/26", -61.6, "expired", "missed", null)] } }));
    await page.setViewportSize({ width, height });
    await page.goto("/proof");
    const card = page.getByRole("region", { name: "Paper ticket trades" });
    await expect(card.getByTestId("paper-ticket-line")).toHaveText("Down $142 after costs over 12 trades. Too few to judge yet.");
    await expect(card.getByTestId("paper-ticket-timing")).toContainText("7 of 9 on time (1 late, 1 missed, slowest 7 min)");
    await expect(card.getByTestId("paper-ticket-landing")).toContainText("Option price: typically 4.2% worse, at worst 16.0% worse (-$88 in all). Stock stop: stock typically 0.3% worse, at worst 0.5% worse");
    await expect(card.getByTestId("paper-ticket-holding")).toContainText("Exits saved $265 over 4 trades (better on 3); 3 not expired yet");
    await expect(card.getByTestId("paper-ticket-recent")).toContainText("sold at your option price (late)");
    await expect(card.getByTestId("paper-ticket-recent")).toContainText("expired (exit missed)");
    await expect(card.getByTestId("paper-ticket-unsettled")).toHaveText("1 trade expired but not settled, so not in these numbers. Opening your paper account settles it.");
    expect(await card.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
    await card.screenshot({ path: test.info().outputPath(`proof-paper-ticket-${size}.png`) });
  });
}

test("a paper ticket that finished thirty trades still says when it could be luck", async ({ page }) => {
  await page.route("**/analytics/paper-ticket", route => route.fulfill({ json: { enabled: true, target: 30, commission: 0.65, late_seconds: 180,
    closed: 31, open: 0, left_open: 2, unsettled: 0, verdict: "not_clear", net: 310, average: 10, error: 14, wins: 15, endings: { ...ticketEndings, you: { trades: 31, net: 310 } },
    timing: { on_time: 0, late: 0, unmeasured: 0, missed: 0, slowest_seconds: null }, price_exits: { n: 0, median_pct: null, worst_pct: null, usd: null },
    stock_stops: { n: 0, median_pct: null, worst_pct: null }, holding: { compared: 0, better: 0, worse: 0, usd: null, not_expired: 0, no_close: 0 }, recent: [] } }));
  await page.goto("/proof");
  const card = page.getByRole("region", { name: "Paper ticket trades" });
  await expect(card.getByTestId("paper-ticket-line")).toHaveText("Up $310 after costs over 31 trades. That could still be luck.");
  await expect(card.getByTestId("paper-ticket-timing")).toContainText("None has come due yet");
  await expect(card).toContainText("2 trades left open by a paper account reset, not counted.");
});
