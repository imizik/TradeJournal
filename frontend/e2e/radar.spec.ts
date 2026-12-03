import { expect, test } from "@playwright/test";
import { radarChartContext, radarReturnHref, radarSession } from "../lib/radar";

const API = `http://127.0.0.1:${Number(process.env.E2E_BACKEND_PORT || 8099)}`;
const EVENT = "rad_sample_mu_20261020_1";

test.beforeEach(async ({ request }) => {
  expect((await request.post(`${API}/__test/radar-seed`)).ok()).toBeTruthy();
});

for (const [size, width, height] of [["desktop", 1440, 900], ["phone", 390, 844]] as const) {
  test(`radar feed, detail, rating and chart link on ${size}`, async ({ page, request }) => {
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.setViewportSize({ width, height });
    await page.goto("/radar");
    await expect(page.getByTestId("radar-coverage")).toContainText("Recorded · 169 symbols");
    await expect(page.getByTestId("radar-coverage")).toContainText("1 missing");
    // Never visited before, so the sample event is new.
    const newSection = page.getByRole("region", { name: "New since your last visit" });
    const card = newSection.getByTestId("radar-event");
    await expect(card).toContainText("MU up 4.1% while SMH is up 0.6%");
    await expect(card).toContainText("Now: Extended");
    await expect(card.getByTestId("radar-rules-tag")).toHaveCount(0);  // only radar-rules-v0 events carry the provisional tag
    // The latest news check: catalyst headline first, marked against the move, never called its cause.
    await expect(card.getByTestId("radar-news-line")).toHaveText(
      "News nearby: Micron raises quarterly revenue forecast on AI memory demand · benzinga · 10:41 AM (before the move)");
    await expect(page.getByTestId("radar-movers")).toBeVisible();
    expect((await card.boundingBox())!.y).toBeLessThan((await page.getByTestId("radar-movers").boundingBox())!.y);
    // Discoveries lead; the healthy recording status is one quiet line after them, the Session picker stays beside the heading.
    expect((await card.boundingBox())!.y).toBeLessThan((await page.getByTestId("radar-coverage").boundingBox())!.y);
    await expect(page.getByTestId("radar-coverage")).toContainText("Universe radar-universe-v2");
    await expect(page.getByLabel("Session")).toBeVisible();
    await page.screenshot({ path: test.info().outputPath(`radar-first-glance-${page.viewportSize()!.width}.png`) });
    await card.getByRole("button").first().click();
    const original = page.getByRole("region", { name: "Original evidence" });
    await expect(original).toContainText("As first saved");
    await expect(original.getByRole("row")).toHaveCount(3);
    await expect(page.getByRole("region", { name: "Revisions" })).toContainText("Lead widened from 3.5 to 4.8 points");
    const news = page.getByRole("region", { name: "News nearby" });
    await expect(news.getByRole("link")).toHaveCount(2);
    await expect(news.getByRole("link", { name: "Memory stocks extend gains as Micron leads chip names" }))
      .toHaveAttribute("href", "https://example.com/news/memory-stocks");
    await expect(news).toContainText("benzinga · 11:20 AM (after the move)");
    await expect(news).toContainText("Checked 11:13 AM (headlines found) · 11:28 AM (headlines found)");
    await expect(news).not.toContainText("caused");
    await page.getByRole("button", { name: "Too late", exact: true }).click();
    await expect(page.getByRole("button", { name: "Too late", exact: true })).toHaveAttribute("aria-pressed", "true");
    const chartLink = new URL((await page.getByRole("link", { name: /Open chart · MU/ }).getAttribute("href"))!, "http://fixture");
    expect(chartLink.searchParams.get("symbol")).toBe("MU");
    const origin = radarChartContext(chartLink.searchParams)!;
    expect(origin).toMatchObject({ symbol: "MU", session: "2026-10-20", eventId: EVENT });
    expect(radarReturnHref(origin)).toBe(`/radar?session=2026-10-20&event=${EVENT}`);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
    await page.screenshot({ path: test.info().outputPath(`radar-${size}.png`), fullPage: true });

    // The visit was recorded when the page opened, so a reload moves the event to Earlier and keeps the rating.
    await page.reload();
    await expect(page.getByRole("region", { name: "New since your last visit" })).toHaveCount(0);
    const earlier = page.getByRole("region", { name: "Earlier in this session" }).getByTestId("radar-event");
    await expect(earlier).toContainText("Rated: Too late");
    const saved = await (await request.get(`${API}/radar/events/${EVENT}`)).json();
    expect(saved.rating).toBe("too_late");
    expect(errors).toEqual([]);
  });
}

for (const [size, width, height] of [["desktop", 1440, 900], ["phone", 390, 844]] as const) {
  test(`radar movers panel is a plain ranking on ${size}`, async ({ page }) => {
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.setViewportSize({ width, height });
    await page.goto("/radar");
    const panel = page.getByTestId("radar-movers");
    await expect(panel.getByTestId("radar-movers-header")).toHaveText("SPY −1.4% · QQQ −1.9% · 168 of 169 symbols · 11:12");
    await expect(panel).toContainText("not alerts");
    const leaders = panel.getByRole("region", { name: "Leaders" });
    const laggards = panel.getByRole("region", { name: "Laggards" });
    await expect(leaders.getByTestId("radar-mover")).toHaveCount(10);
    await expect(laggards.getByTestId("radar-mover")).toHaveCount(10);
    const spot = leaders.getByTestId("radar-mover").first();
    await expect(spot).toContainText("SPOT");
    await expect(spot).toContainText("+10.6%");
    await expect(spot).toContainText("+12.0%"); // versus SPY
    await expect(spot).toContainText("Opening gap +10.0%");
    await expect(spot).toContainText("Since open +0.5%"); // opened at the gap: from open +0.5%, under a third of the day move
    const target = new URL((await spot.getByRole("link", { name: "SPOT" }).getAttribute("href"))!, "http://fixture");
    expect(target.searchParams.get("symbol")).toBe("SPOT");
    expect(target.searchParams.get("radar_session")).toBe("2026-10-20");
    expect(target.searchParams.get("radar_group")).toBeNull();
    expect(radarChartContext(target.searchParams)?.symbol).toBe("SPOT");
    const cohr = laggards.getByTestId("radar-mover").first();
    await expect(cohr).toContainText("COHR");
    await expect(cohr).toContainText("−13.3%");
    await expect(cohr).toContainText("Opening gap 0.0%");
    await expect(cohr).toContainText("Since open −13.3%");
    await expect(cohr).toContainText("−0.2%"); // last 15 min, from the earlier seeded pass
    await expect(panel.getByTestId("radar-mover-group").first()).toContainText("median");
    await expect(panel.getByTestId("radar-mover-group").first()).toContainText("most:");
    if (size === "phone") {
      const a = await leaders.boundingBox();
      const b = await laggards.boundingBox();
      expect(b!.y).toBeGreaterThan(a!.y + a!.height - 1); // stacked
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
    await panel.screenshot({ path: test.info().outputPath(`radar-movers-${size}.png`) });
    expect(errors).toEqual([]);
  });
}

for (const [status, line] of [["none_found", "No news found — cause unknown"], ["unavailable", "News unavailable — cause unknown"]] as const) {
  test(`radar says the cause is unknown when news is ${status}`, async ({ page, request }) => {
    expect((await request.post(`${API}/__test/radar-seed?news=${status}`)).ok()).toBeTruthy();
    await page.setViewportSize({ width: 375, height: 812 });
    await page.goto("/radar");
    const card = page.getByTestId("radar-event");
    await expect(card.getByTestId("radar-news-line")).toHaveText(line);
    await card.getByRole("button").first().click();
    const news = page.getByRole("region", { name: "News nearby" });
    await expect(news).toContainText(`${line}.`);
    await expect(news.getByRole("link")).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
    if (status === "none_found") await page.screenshot({ path: test.info().outputPath("radar-no-news-phone.png"), fullPage: true });
  });
}


test("a Radar phone alert tap opens the event and its Useful action saves the rating", async ({ page, request }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/radar?event=${EVENT}&rate=useful`);
  // The tap is the rating: saved before the event shows, then dropped from the address so a reload cannot repeat it.
  await expect(page.getByRole("region", { name: "Original evidence" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Useful", exact: true })).toHaveAttribute("aria-pressed", "true");
  const address = new URL(page.url());
  expect(address.searchParams.get("rate")).toBeNull();
  expect(address.searchParams.get("event")).toBe(EVENT);
  expect((await (await request.get(`${API}/radar/events/${EVENT}`)).json()).rating).toBe("useful");
  await page.screenshot({ path: test.info().outputPath("radar-alert-tap-phone.png"), fullPage: true });
  expect(errors).toEqual([]);
});


test("Radar navigation context rejects invalid dates and keeps return links internal", () => {
  const query = new URLSearchParams({ radar_symbol: "NVDA", radar_session: "2026-10-20",
    radar_at: "2026-10-20T15:12:00Z", radar_group: "AI & compute", radar_groups: "all", return: "https://example.com" });
  const context = radarChartContext(query)!;
  expect(context.group).toBe("AI & compute");
  expect(radarReturnHref(context)).toBe("/radar?session=2026-10-20&groups=all#radar-group-AI%20%26%20compute");
  for (const [key, value] of [["radar_symbol", "../bad"], ["radar_session", "2026-02-30"],
    ["radar_at", "bad"], ["radar_at", "2026-10-21T15:12:00Z"], ["radar_at", "2026-10-20T15:12:00"], ["radar_group", " "],
    ["radar_event", "../bad"], ["radar_event", ""], ["radar_event", "x".repeat(121)]]) {
    const invalid = new URLSearchParams(query); invalid.set(key, value);
    expect(radarChartContext(invalid)).toBeNull();
  }
  expect(radarSession("2026-02-30")).toBeUndefined();
  expect(radarSession("../../")).toBeUndefined();
});


test("Radar empty events and stale rankings remain explicit on phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route("**/radar/feed*", async route => {
    const response = await route.fetch();
    const body = await response.json();
    await route.fulfill({ json: { ...body, events: [], since_last_visit: [] } });
  });
  await page.route("**/radar/movers?*", async route => {
    const response = await route.fetch();
    const body = await response.json();
    await route.fulfill({ json: { ...body, state: "stale", reason: "Recording has fallen behind; these numbers are from the last pass shown." } });
  });
  await page.goto("/radar");
  const empty = page.getByText("Radar has not produced any developments yet", { exact: false });
  await expect(empty).toBeVisible();
  const panel = page.getByTestId("radar-movers");
  await expect(panel).toContainText("Recording has fallen behind");
  await expect(panel).toContainText("missing or invalid timestamps are excluded");
  expect((await empty.boundingBox())!.y).toBeLessThan((await panel.boundingBox())!.y);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  await page.screenshot({ path: test.info().outputPath("radar-empty-stale-phone.png") });
});

test("a stale recording still leads the Radar page, above the developments", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route("**/radar/feed*", async route => {
    const response = await route.fetch();
    await route.fulfill({ json: { ...await response.json(), state: "stale" } });
  });
  await page.goto("/radar");
  const coverage = page.getByTestId("radar-coverage");
  await expect(coverage).toContainText("Stale since");
  expect((await coverage.boundingBox())!.y).toBeLessThan((await page.getByTestId("radar-event").first().boundingBox())!.y);
  await page.screenshot({ path: test.info().outputPath("radar-stale-leads-phone.png") });
});

for (const [size, width, height] of [["desktop", 1440, 900], ["phone", 375, 812]] as const) {
  test(`Radar defaults to unseen, toggles Movers and opens linked events on ${size}`, async ({ page }) => {
    const errors: string[] = [];
    page.on("pageerror", error => errors.push(error.message));
    await page.setViewportSize({ width, height });
    await page.route("**/radar/feed*", async route => {
      const response = await route.fetch();
      const body = await response.json();
      const sample = body.events[0];
      await route.fulfill({ json: { ...body, events: [
        { ...sample, event_id: "unseen", on_movers: false, summary: "Unseen development" },
        { ...sample, event_id: "unknown", on_movers: null, summary: "Original Movers quotes unavailable" },
        { ...sample, on_movers: true, summary: "Already on Movers" },
      ] } });
    });
    await page.goto("/radar");
    const filter = page.getByRole("checkbox", { name: "Not on Movers", exact: true });
    await expect(filter).toBeChecked();
    await expect(page.getByTestId("radar-event")).toHaveCount(2);
    await expect(page.getByTestId("radar-movers-tag")).toHaveText(["Movers unavailable", "Not on Movers"]);
    await page.screenshot({ path: test.info().outputPath(`radar-unseen-${size}.png`) });
    await filter.uncheck();
    await expect(page.getByTestId("radar-event")).toHaveCount(3);
    await expect(page.getByTestId("radar-movers-tag").first()).toHaveText("On Movers");
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
    await page.screenshot({ path: test.info().outputPath(`radar-all-movers-${size}.png`) });
    await page.goto(`/radar?event=${EVENT}&rate=useful`);
    await expect(filter).toBeChecked();
    await expect(page.getByRole("region", { name: "Original evidence" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Useful", exact: true })).toHaveAttribute("aria-pressed", "true");
    expect(errors).toEqual([]);
  });
}

test("Radar explains when all events are hidden by the Movers filter", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.route("**/radar/feed*", async route => {
    const response = await route.fetch();
    const body = await response.json();
    await route.fulfill({ json: { ...body, events: body.events.map((event: object) => ({ ...event, on_movers: true })) } });
  });
  await page.goto("/radar");
  await expect(page.getByText("All developments were on Movers when first seen.", { exact: false })).toBeVisible();
  await expect(page.getByTestId("radar-event")).toHaveCount(0);
  await page.getByRole("checkbox", { name: "Not on Movers", exact: true }).uncheck();
  await expect(page.getByTestId("radar-event")).toHaveCount(1);
});

test("Shadow book folds events below the bar into one line on phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const event = (symbol: string, at: string) => ({ kind: "relative_to_spy", direction: "up", symbols: [symbol], first_seen_at: at,
                                                  summary: `${symbol} up vs SPY` });
  const row = (id: string, decision: string, reason: string, symbol: string, at: string) => ({
    id, radar_event_id: id, session_date: "2026-10-29", event: event(symbol, at), decision, status: decision, reason, plan: null,
    model: null, decided_at: null, entry: null, exit: null, result: null, unresolved: null });
  await page.route("**/radar/shadow-book*", (route) => route.fulfill({ json: {
    enabled: true, max_turns: 12, week: { start: "2026-10-26", end: "2026-10-30" },
    summary: { shadow: { decisions: 3, turns: 1, filtered: 2, plans: 0, closed: 0, pnl_usd: 0 },
               owner: { state: "ok", trades: 2, pnl_usd: 40 }, note: "Side by side, not compared." },
    decisions: [row("e3", "skip", "Already extended.", "LAD", "2026-10-29T14:20:00Z"),
                row("e2", "filtered", "Below the strong-event bar: NBIS +2.1% vs SPY", "NBIS", "2026-10-29T14:10:00Z"),
                row("e1", "filtered", "Below the strong-event bar: APLD −4.6% vs SPY", "APLD", "2026-10-29T14:05:00Z")],
  } }));
  await page.goto("/radar");
  const section = page.getByTestId("shadow-book");
  await expect(section.getByTestId("shadow-week-line")).toContainText("(1 turns, 2 below the bar)");
  await expect(section.getByTestId("shadow-decision")).toHaveCount(1);  // the filtered rows are not full rows
  const folded = section.getByTestId("shadow-filtered");
  await expect(folded.locator("summary")).toHaveText("2 events below the bar, no turn spent");
  await expect(folded.getByText("NBIS +2.1% vs SPY", { exact: false })).toBeHidden();
  await folded.locator("summary").click();
  await expect(folded.getByText("NBIS +2.1% vs SPY", { exact: false })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  await section.screenshot({ path: test.info().outputPath("shadow-book-filtered-phone.png") });
});

for (const [size, width, height] of [["desktop", 1440, 900], ["phone", 390, 844]] as const) {
  test(`outside-list checkpoint coverage, rows and earlier failure on ${size}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await page.route("**/radar/feed*", async route => {
      const response = await route.fetch();
      await route.fulfill({ json: { ...await response.json(), outside_list: [
        { as_of: "2026-10-20T10:30:00-04:00", status: "ok", source: "tradier-quotes", covered: 827, requested: 830,
          rows: [{ kind: "outside_list", symbol: "OUT", price: 23, move_vs_spy_pp: -7.13, dollar_volume: 32100000, sector: "Utilities" }] },
        { as_of: "2026-10-20T09:45:00-04:00", status: "unavailable", rows: [] },
      ] } });
    });
    await page.goto("/radar");
    const panel = page.getByRole("region", { name: "Outside your list" });
    await expect(panel.getByRole("cell", { name: "−7.13 pp" })).toBeVisible();
    await expect(panel).toContainText("827/830 stocks with fresh data");
    await expect(panel).toContainText("$32.1M");
    await expect(panel).toContainText("Day $ volume (est.)");
    await expect(panel).toContainText("Utilities");
    await expect(panel).toContainText("9:45 AM ET · scan unavailable");
    await panel.scrollIntoViewIfNeeded();
    await page.screenshot({ path: test.info().outputPath(`radar-outside-${size}.png`) });
    await panel.getByText(/10:30 AM ET/).click();
    await expect(panel.getByRole("cell", { name: "−7.13 pp" })).toBeHidden();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
  });
}

test.describe("Radar setup cards", () => {
  const today = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York" }).format(new Date());
  test.beforeEach(async ({ request }) => {
    expect((await request.post(`${API}/__test/radar-setups-seed?today=${today}`)).ok()).toBeTruthy();
  });
  test.afterEach(async ({ request }) => {
    await request.post(`${API}/__test/radar-setups-seed?clear=true`);
  });

  for (const [size, width, height] of [["desktop", 1440, 900], ["phone", 390, 844]] as const) {
    test(`today's setup cards, their record and Plan it on ${size}`, async ({ page }) => {
      const errors: string[] = [];
      page.on("pageerror", (error) => errors.push(error.message));
      await page.setViewportSize({ width, height });
      let planned = 0;
      // The server's Plan it path is covered by the backend tests; here the button shows what the server answered.
      await page.route("**/radar/setups/*/plan", async (route) => {
        planned += 1;
        await route.fulfill({ json: { id: "x", reply: "Planned NBIS: out below 59.85. Alert armed. 60-minute check armed.", planned: true, plan_state: "planned" } });
      });
      await page.goto(`/radar?session=${today}`);
      const section = page.getByTestId("radar-setups");
      const cards = section.getByTestId("radar-setup");
      await expect(cards).toHaveCount(2);
      const nbis = cards.first();
      await expect(nbis).toContainText("NBIS dip turning up");
      await expect(nbis).toContainText("10:05 AM ET");
      await expect(nbis).toContainText("In near 61.20 · out below 59.85 (−2.2%)");
      await expect(nbis).toContainText("Candidate: NBIS Nov 20 62C · 1.10 × 1.20 (8.7% wide) · Δ0.45");
      await expect(nbis).toContainText("Your dip buys: 9 trades · 6 green · +$412");
      await expect(nbis.getByTestId("radar-setup-paper")).toHaveText("Paper: waiting for a fill.");
      const amd = cards.nth(1);
      await expect(amd).toContainText("AMD reversing down after a gap up");
      await expect(amd).toContainText("No liquid contract found.");
      await expect(amd.getByTestId("radar-setup-paper")).toHaveText("Paper: none (no liquid contract).");
      await expect(amd).toContainText("Not planned: AMD is already above 153.00");
      await expect(amd.getByRole("button", { name: "Plan it" })).toHaveCount(0);
      const record = page.getByTestId("radar-setup-record");
      await expect(record).toContainText("Dip turning up");
      await expect(record).toContainText("2 cards · 1 planned · 1 paper closed · 1 green · +$50.70");
      await expect(record).toContainText("Gap up turning down");
      await expect(section).not.toContainText(/\bbuy\b/i);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
      await page.screenshot({ path: test.info().outputPath(`radar-setups-${size}.png`), fullPage: true });
      await nbis.getByRole("button", { name: "Plan it" }).click();
      await expect(nbis.getByText("Planned", { exact: true })).toBeVisible();
      await expect(nbis).toContainText("Planned NBIS: out below 59.85. Alert armed.");
      await expect(nbis.getByRole("button", { name: "Plan it" })).toHaveCount(0);
      await expect(record).toContainText("2 cards · 2 planned");
      expect(planned).toBe(1);
      expect(errors).toEqual([]);
    });
  }

  test("a setup event's detail shows its card, and an empty session says so", async ({ page }) => {
    await page.goto("/radar?session=2026-10-20");
    const card = page.getByTestId("radar-event").first();
    await card.getByRole("button").first().click();
    const inDetail = card.getByTestId("radar-setup");
    await expect(inDetail).toContainText("In near 104.10 · out below 101.50");
    await expect(inDetail.getByTestId("radar-setup-paper")).toHaveText("Paper: closed after 60 minutes · 2.10 → 2.62 · +$50.70");
    await expect(inDetail.getByText("Planned", { exact: true })).toBeVisible();
    await page.goto("/radar?session=2026-10-19");
    await expect(page.getByTestId("radar-setups")).toContainText("No setup cards for this session.");
  });
});
