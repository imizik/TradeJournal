import { comparisonContext, reportChange } from "../components/copilot/reportChange";
import { notePair } from "../components/copilot/ReviewNote";
import { phraseCue } from "../components/copilot/phraseCue";
import { readFile, writeFile } from "node:fs/promises";
import { expect, test, type Page } from "@playwright/test";
import { concernText, concernsAt, compareEvidence, resolutionIssue, type Checks, type Passage, type Side, type Version } from "../components/copilot/reviewHistory";
import { gradeCount, westReads } from "./fixtures/countAudit";

// The copilot's answer format on the desk (docs/copilot-lab.md § How the copilot reasons): a verdict and a bold headline,
// the thesis · timing · contract read, the body, the Against line set off, a plain Changes if line and the sources folded into one line that still says what was unavailable, stale or
// simulated. And the desk's cleaned conversation: one quiet status line, a scope chip in the message box, suggestion
// chips from the thread's state, a "…" menu for the conclusion and Close, and at 375 px a full-width box with the mic as
// the main round button. Every lab route is stubbed in the browser and each turn is a fixed SSE stream, so no model runs.
const INV = "77777777-7777-4777-8777-777777777777";
const NEW = "88888888-8888-4888-8888-888888888888";
const ON = {
  enabled: true, backend: "fake", evidence: "fixture", model: "fake-scripted", effort: "medium", fallbacks: false, key_configured: false,
  plan_configured: false, tools: [], capabilities: { copilot_alerts: true, transcriber: { configured: true, provider: "test" } },
  limits: { max_rounds: 4, max_tool_calls: 8, tool_timeout_s: 10, turn_timeout_s: 120, turn_budget_usd: 0.25 },
};
const ANSWER = "Verdict: Hold — The thesis has not broken.\n\n_(Simulated model — scripted text from the tool results, not Claude.)_\n\n"
  + "Read: Thesis holds · Timing late · Contract n/a\n\n"
  + "NBIS is 3.1% above the invalidation and the group is up.\n\n- CRWV +1.9% over 15 minutes\n- No new headline\n\n"
  + "Against: QQQ is down 1.4% today, and NBIS has given back half its morning gain.\n\nChanges if: NBIS closes below 85.00.";
const simulated = (source: string, state = "ok") => ({ source: `SIMULATED fixture (shaped like ${source})`, kind: "simulated", as_of: "2026-10-28T14:00:00Z", state });
const sse = (events: object[]) => events.map((event) => `event: ${(event as { type: string }).type}\ndata: ${JSON.stringify(event)}\n\n`).join("");
const TURN = sse([
  { type: "tool", id: "g1", name: "get_group_comparison", status: "ok", summary: "Neoclouds: 4/6 peers up (15m)", ms: 4, provenance: simulated("Radar") },
  { type: "tool", id: "n1", name: "get_symbol_news", status: "error", summary: "news provider timed out", ms: 10 },
  { type: "tool", id: "q1", name: "get_quotes", status: "ok", summary: "NBIS 87.74", ms: 2, provenance: simulated("Tradier", "stale") },
  ...ANSWER.match(/\S+\s*/g)!.map((delta) => ({ type: "text", delta })),
  { type: "done", metrics: { backend: "fake", evidence: "fixture", model: "fake-scripted", first_text_ms: 1, total_ms: 2, rounds: 2, tool_calls: [],
    usage: { input_tokens: 0, output_tokens: 0, cache_read_input_tokens: 0, cache_creation_input_tokens: 0 }, cost_usd: 0 },
    turn_id: "0f0f0f0f-0f0f-4f0f-8f0f-0f0f0f0f0f0f" },
]);
const PLAN = { id: "toolu_plan", kind: "trade_plan", symbol: "NBIS", direction: "long", instrument: "stock", contract: null,
  thesis: "NBIS reclaims the level overhead with its group.", entry_trigger: { condition: "crosses", price: 95.9, interval: null },
  invalidation: { condition: "crosses", price: 92.3, interval: null }, time_stop: null, size_note: null, last: 94.35, as_of: "2026-10-28T14:00:00Z",
  client_id: "plan-card-0001" };
const record = (over: Record<string, unknown> = {}) => ({
  id: INV, source: "copilot", title: "Is the NBIS recovery real?", symbol: "NBIS", status: "open", conclusion: null, revision: 1,
  message_count: 2, has_findings: false, created_at: "2026-10-27T19:00:00Z", updated_at: "2026-10-27T19:05:00Z",
  transcript: [{ role: "user", content: "Is NBIS confirming?" }, { role: "assistant", content: "Not yet: it lags CRWV." }], evidence: [], findings: null,
  ...over,
});
const DESK = {
  as_of: "2026-10-28T14:00:00Z", quotes_at: null, quote_issue: null, day: { phase: "regular", need_you: 0, streak: null },
  sections: { positions: "ok", plans: "ok", investigations: "ok", radar: "off" }, threads: [],
};

type Lab = { chats: { messages: { role: string; content: string }[]; symbol: string | null }[]; puts: Record<string, unknown>[]; posts: Record<string, unknown>[] };

async function lab(page: Page, url: string, saved = record()) {
  const seen: Lab = { chats: [], puts: [], posts: [] };
  let current = saved;
  await page.route("**/copilot/status", (route) => route.fulfill({ json: ON }));
  await page.route("**/copilot/desk/threads", (route) => route.fulfill({ json: DESK }));
  await page.route("**/copilot/desk/*/timeline", (route) => route.fulfill({ json: { events: [], sources: {} } }));
  await page.route("**/copilot/investigations?*", (route) => route.fulfill({ json: { investigations: [] } }));
  await page.route("**/copilot/investigations", (route) => {
    seen.posts.push(route.request().postDataJSON());
    return route.fulfill({ status: 201, json: { ...record({ id: NEW, transcript: [] }), ...route.request().postDataJSON(), id: NEW } });
  });
  await page.route("**/copilot/investigations/*", (route) => {
    if (route.request().method() === "PUT") {
      const { revision, ...fields } = route.request().postDataJSON();
      seen.puts.push(fields);
      current = { ...current, ...fields, revision: revision + 1 };
    }
    return route.fulfill({ json: current });
  });
  await page.route("**/copilot/investigations/*/messages/*/rating", (route) => {
    seen.puts.push({ rating: route.request().postDataJSON().rating });
    return route.fulfill({ json: current });
  });
  await page.route("**/copilot/chat", (route) => {
    seen.chats.push(route.request().postDataJSON());
    return route.fulfill({ status: 200, headers: { "content-type": "text/event-stream" }, body: TURN });
  });
  await page.route("**/charts/alerts", (route) => route.fulfill({ json: { alerts: [], phone: true } }));
  await page.route("**/copilot/research-jobs?*", (route) => route.fulfill({ json: { jobs: [], queue_enabled: false, daily_budget_usd: 2, spent_today_usd: 0 } }));
  await page.route("**/copilot/quote?*", (route) => route.fulfill({ json: { symbol: "NBIS", last: 94.35, trade_time: 1, fetched_at: 1, age_s: 2, issue: null, fresh: true } }));
  await page.route("**/charts/captures/setup", (route) => route.fulfill({ json: { accounts: [], default_account_id: null, templates: [], max_templates: 3,
    transcriber: { configured: false, provider: "off", note: "" } } }));
  await page.route("**/copilot/time-stops?*", (route) => route.fulfill({ json: { time_stops: [], enabled: false } }));
  await page.goto(url);
  return seen;
}

const conversation = (page: Page) => page.getByRole("region", { name: "Conversation" });

test("an answer leads with its verdict and headline, keeps Changes if plain, and folds its sources without hiding what is missing", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const seen = await lab(page, "/copilot-lab?symbol=NBIS");
  const here = conversation(page);
  // One quiet line says what answers and on what data; no Recent row, no Symbol box.
  const status = page.getByTestId("copilot-status");
  await expect(status.getByText("Simulated model — no API calls", { exact: true })).toBeVisible();
  await expect(status.getByText("Simulated market data", { exact: true })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Recent investigations" })).toHaveCount(0);
  await expect(page.getByLabel("Investigation symbol")).toHaveCount(0);
  await expect(page.getByTestId("copilot-scope")).toHaveText("About NBIS");
  // A fresh thread offers its first steps; nothing is sent until one is pressed.
  const chips = page.getByRole("group", { name: "Suggestions" });
  await expect(chips.getByRole("button")).toHaveText(["Why is it moving?", "What changed since I looked?", "What does my plan say?"]);
  expect(seen.chats).toEqual([]);

  await page.getByLabel("Message").fill("Is NBIS still a hold?");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  const answer = here.getByTestId("copilot-answer");
  await expect(answer.getByTestId("copilot-verdict")).toHaveText("Hold");
  await expect(answer.locator("strong").first()).toHaveText("The thesis has not broken.");
  await expect(answer).toContainText("NBIS is 3.1% above the invalidation and the group is up.");
  await expect(answer.getByRole("listitem")).toHaveText(["CRWV +1.9% over 15 minutes", "No new headline"]);
  await expect(answer.getByText("Changes if NBIS closes below 85.00.", { exact: true })).toBeVisible();
  // The three questions at a glance, and the case against set off from the body.
  await expect(answer.getByTestId("copilot-read")).toHaveText("Thesis holds · Timing late · Contract n/a");
  await expect(answer.getByTestId("copilot-against")).toHaveText("Against QQQ is down 1.4% today, and NBIS has given back half its morning gain.");
  await expect(answer).not.toContainText("Verdict:"); // the structure, not the raw lines
  await expect(answer).not.toContainText("Read:");
  await expect(answer).not.toContainText("Against:");
  // Any line can be disputed: its Push back button puts it in the box, quoted and unsent.
  await expect(answer.getByRole("button", { name: "Push back on this" })).toHaveCount(4); // headline, two bullets, Against
  await answer.getByTestId("copilot-against").getByRole("button", { name: "Push back on this" }).click();
  await expect(page.getByLabel("Message")).toHaveValue('Push back on "Against: QQQ is down 1.4% today, and NBIS has given back half its morning gain.": ');
  await expect(page.getByLabel("Message")).toBeFocused();
  expect(seen.chats).toHaveLength(1);
  await page.getByLabel("Message").fill("");
  await page.getByLabel("Message").blur(); // the expanded box shrinks on blur; leave it before clicking above it
  await expect(answer).toContainText("(Simulated model — scripted text from the tool results, not Claude.)");
  expect(seen.chats[0].symbol).toBe("NBIS");

  // Folded, the sources still say one was unavailable, one stale, and that the data was simulated.
  const sources = here.getByTestId("copilot-sources");
  await expect(sources.locator("summary")).toHaveText("Sources · 3 · 1 unavailable · 1 stale · simulated▸");
  await expect(sources.getByText("Group comparison · simulated")).toBeHidden();
  await sources.locator("summary").click();
  await expect(sources.getByText("Group comparison · simulated")).toBeVisible();
  await expect(sources.getByText("News · unavailable")).toBeVisible();
  await expect(sources).toContainText("fake-scripted"); // the turn's model, timings and cost, one click away
  await expect(sources).toContainText("(no API call)");

  // One tap rates the answer, another switches, the chosen one clears; the saved turn carries its own speed.
  const helped = here.getByRole("button", { name: "Helped", exact: true });
  const didnt = here.getByRole("button", { name: "Didn't", exact: true });
  await expect(page.getByText("Saved", { exact: true })).toBeVisible();
  await helped.click();
  await expect(helped).toHaveAttribute("aria-pressed", "true");
  await didnt.click();
  await expect(helped).toHaveAttribute("aria-pressed", "false");
  await expect(didnt).toHaveAttribute("aria-pressed", "true");
  await didnt.click();
  await expect(didnt).toHaveAttribute("aria-pressed", "false");
  await expect.poll(() => seen.puts.filter((p) => "rating" in p)).toEqual([{ rating: "helped" }, { rating: "didnt" }, { rating: null }]);
  expect(seen.posts[0]).toMatchObject({ transcript: [{}, { metrics: { total_ms: 2, rounds: 2, model: "fake-scripted", turn_id: "0f0f0f0f-0f0f-4f0f-8f0f-0f0f0f0f0f0f" } }] });

  // Saved, the thread's next steps are offered instead: in its ⋯ menu, not as chips under the answer (the calm pass).
  await expect(page.getByText("Saved", { exact: true })).toBeVisible();
  await expect(chips).toHaveCount(0);
  await page.getByRole("button", { name: "Thread actions" }).click();
  await expect(page.getByRole("group", { name: "Next steps" }).getByRole("button"))
    .toHaveText(["Why is it moving?", "What changed since I looked?", "What does my plan say?", "More", "Look at my chart"]);
  await page.getByRole("button", { name: "Thread actions" }).click();
  await expect(page.getByRole("group", { name: "Next steps" })).toHaveCount(0);
  // The new thread is named by its ticker, its purpose and the owner's own first words, not the answer's headline.
  expect(seen.posts[0].title).toBe("NBIS · question: is NBIS still a hold");
  await page.screenshot({ path: test.info().outputPath("answer-format-1440.png") });

  // × on the scope chip asks across everything.
  await page.getByRole("button", { name: "Ask across everything" }).click();
  await expect(page.getByTestId("copilot-scope")).toHaveText("Across everything · add a symbol");
  await page.getByLabel("Message").fill("Anything else need me?");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(here.getByTestId("copilot-verdict")).toHaveCount(2);
  expect(seen.chats[1].symbol).toBeNull();
});

test("an answer without the format, a saved one from before it, reads as plain text", async ({ page }) => {
  await lab(page, `/copilot-lab?investigation=${INV}`);
  await expect(conversation(page).getByText("Not yet: it lags CRWV.")).toBeVisible();
  await expect(conversation(page).getByTestId("copilot-verdict")).toHaveCount(0);
  await expect(conversation(page).getByTestId("copilot-sources")).toHaveCount(0); // nothing was read, nothing to fold
});

test("the thread menu keeps a lesson and closes the thread; a plan card offers Size it, unsent", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const saved = record({ transcript: [{ role: "user", content: "Plan a trade on NBIS" },
    { role: "assistant", content: "Verdict: Draft — A NBIS plan is on the card below, not armed.\n\nEdit the card if my levels are off.", proposals: [PLAN] }] });
  const seen = await lab(page, `/copilot-lab?investigation=${INV}`, saved);
  await expect(conversation(page).getByTestId("copilot-verdict")).toHaveText("Draft");
  await expect(page.getByRole("region", { name: "Proposed trade plan" })).toBeVisible();
  // Mid-conversation the next steps wait in the thread's ⋯ menu (the calm pass: chips only on an empty conversation).
  const chips = page.getByRole("group", { name: "Suggestions" });
  await expect(chips).toHaveCount(0);
  await page.getByRole("button", { name: "Thread actions" }).click();
  const steps = page.getByRole("group", { name: "Next steps" });
  await expect(steps.getByRole("button")).toHaveText(["Why is it moving?", "What changed since I looked?", "What does my plan say?", "Size it", "More"]);
  await expect(page.getByLabel("Message")).toHaveValue("What changed since we last looked?");
  expect(seen.chats).toEqual([]);

  await steps.getByRole("button", { name: "Size it" }).click();
  await expect(page.getByLabel("Message")).toHaveValue(/^Size it: with this plan's entry and invalidation, .* to \$$/);
  await expect(page.getByLabel("Message")).toBeFocused();
  expect(seen.chats).toEqual([]);

  await page.getByRole("button", { name: "Thread actions" }).click(); // Close with a lesson lives in the thread menu here
  const menu = page.getByRole("group", { name: "Thread actions" });
  await menu.getByLabel("Conclusion").fill("Wait for the 5m close; the group led and NBIS lagged.");
  await menu.getByRole("button", { name: "Close thread" }).click();
  await expect.poll(() => seen.puts.at(-1)).toMatchObject({ status: "closed", conclusion: "Wait for the 5m close; the group led and NBIS lagged." });
  await expect(menu).toHaveCount(0);
  await expect(page.getByText("Closed", { exact: true })).toBeVisible();
  await expect(chips.getByRole("button", { name: "Close with a lesson" })).toHaveCount(0);
  await page.getByRole("button", { name: "Thread actions" }).click();
  await expect(menu.getByRole("button", { name: "Reopen" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0);
  expect(seen.chats).toEqual([]); // nothing here spent a turn
});

test("at 375 px the box takes the full width, + holds attach and read-aloud, and the mic is the round main button above the tab bar", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await lab(page, `/copilot-lab?investigation=${INV}`);
  await expect(conversation(page).getByText("Not yet: it lags CRWV.")).toBeVisible();
  await expect(page.getByTestId("copilot-attach")).toBeHidden();
  await page.getByRole("button", { name: "More: attach, read aloud" }).click();
  await expect(page.getByTestId("copilot-attach")).toBeVisible();
  const field = (await page.getByLabel("Message").boundingBox())!; // measured once the tray's settings row is in
  expect(field.width).toBeGreaterThanOrEqual(320);
  const mic = page.getByTestId("copilot-mic");
  const box = (await mic.boundingBox())!;
  expect(box.width).toBeGreaterThanOrEqual(44);
  expect(box.height).toBeGreaterThanOrEqual(44);
  expect(await mic.evaluate((el) => getComputedStyle(el).borderRadius)).toBe("9999px");
  const send = (await page.getByRole("button", { name: "Send", exact: true }).boundingBox())!;
  expect(Math.abs(box.y + box.height / 2 - (send.y + send.height / 2))).toBeLessThan(8);
  expect(box.y).toBeGreaterThanOrEqual(field.y + field.height);
  const tabs = (await page.getByRole("navigation", { name: "Main tabs" }).boundingBox())!;
  expect(box.y + box.height).toBeLessThanOrEqual(tabs.y);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  await page.screenshot({ path: test.info().outputPath("composer-375.png") });
});

const fixtureMetrics = { backend: "fake", evidence: "fixture", model: "fake-scripted", first_text_ms: 1, total_ms: 3, rounds: 2,
      tool_calls: [], usage: { input_tokens: 0, output_tokens: 0, cache_read_input_tokens: 0, cache_creation_input_tokens: 0 }, cost_usd: 0 };

for (const width of [390, 1400]) {
  test("the streamed answer, evidence and warning remain one saved reply at " + width + "px", async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    const saved = record({ symbol: "ZBOOK", title: "Backlog review", message_count: 0, transcript: [] });
    const seen = await lab(page, "/copilot-lab?investigation=" + INV, saved);
    const here = conversation(page);
    await expect(here).toContainText("ZBOOK");

    // Hold the network open between rounds. A tool preamble must never become part of the answer.
    await page.evaluate(() => {
      const fetch = window.fetch.bind(window);
      window.fetch = (input, init) => {
        if (!String(input instanceof Request ? input.url : input).endsWith("/copilot/chat")) return fetch(input, init);
        window.fetch = fetch;
        const body = new ReadableStream({ start(controller) {
          const send = (event: Event) => {
            const text = (event as CustomEvent<string>).detail;
            if (text) controller.enqueue(new TextEncoder().encode(text));
            else { controller.close(); window.removeEventListener("fixture-frame", send); }
          };
          window.addEventListener("fixture-frame", send);
          window.dispatchEvent(new CustomEvent("fixture-frame", {
            detail: 'event: draft\ndata: {"type":"draft","delta":"Looking at an old number."}\n\n',
          }));
        } });
        return Promise.resolve(new Response(body, { headers: { "content-type": "text/event-stream" } }));
      };
    });
    const frame = (events: object[]) => page.evaluate(text => window.dispatchEvent(
      new CustomEvent("fixture-frame", { detail: text })), sse(events));
    const ask = async (question: string) => {
      await page.getByLabel("Message", { exact: true }).fill(question);
      await page.getByRole("button", { name: "Send", exact: true }).click();
    };
    const take = "The thesis no longer holds. The revised backlog is $2.6B.";
    const note = "3 of 7 reviewed. Interpretation unverified.";
    const answer = take + "\n\nEvidence note · " + note + "\n\n- “The amendment replaces $3.2B with $2.6B.” https://example.org/filing"
      + "\n- “September backlog was $3.2B. " + "An earlier qualification. ".repeat(60) + "”";
    const writing = here.getByLabel("Writing answer");
    await ask("Does the $3B backlog thesis still hold?");
    await expect(writing).toHaveText("Looking at an old number.");
    const lookup = { type: "tool", id: "r1", name: "get_saved_research" };
    await frame([{ ...lookup, status: "running" }]);
    await expect(writing).toHaveCount(0);
    await frame([{ ...lookup, status: "ok", summary: "3 saved", provenance: simulated("Saved", "partial") },
      { type: "draft", delta: take.slice(0, 26) }]);
    await expect(writing).toHaveText(take.slice(0, 26));
    await frame([{ type: "draft", delta: take.slice(26) }]);
    await expect(writing).toHaveText(take);
    expect(seen.puts).toHaveLength(0);
    await frame([{ type: "text", delta: answer }, { type: "done", turn_id: NEW, metrics: fixtureMetrics }]);
    await frame([]);

    const aside = here.getByRole("complementary", { name: "Evidence note" });
    await expect.poll(() => seen.puts.length).toBe(1);
    expect(seen.puts[0].transcript).toEqual([expect.objectContaining({ role: "user" }),
      expect.objectContaining({ role: "assistant", content: answer })]);
    await expect(writing).toHaveCount(0);
    await expect(here.getByText(take, { exact: true })).toBeInViewport();
    await expect(aside).toContainText(note);
    await expect(aside).toContainText("https://example.org/filing");
    await expect(aside.locator("a, button, form, img")).toHaveCount(0);
    await expect(here).not.toContainText("Looking at an old number.");
    await page.reload();
    await expect(here.getByText(take, { exact: true })).toHaveCount(1);
    await expect(aside).toContainText(note);
    await ask("What changed?");
    await expect.poll(() => seen.puts.length).toBe(2);
    expect(seen.chats[0].messages.at(-2)).toMatchObject({ role: "assistant", content: answer });
    expect(JSON.stringify(seen)).not.toContain("Looking at an old number.");
  });
}

test("two identical excerpts keep their distinct revision receipts next to the right lines", async ({ page }) => {
  const statement = "Reported backlog remains provisional.";
  const answer = "The two releases agree.\n\nI cannot confirm a final figure.\n\nEvidence note · Interpretation unverified."
    + "\n\n- “" + statement + "”\n- “" + statement + "”";
  const seed = record({ symbol: "ZBOOK", title: "Two reports", transcript: [
    { role: "user", content: "Are these final?" },
    { role: "assistant", content: answer, claims: [
      { record_id: NEW, line: 7, kind: "quoted", revision: 4, state: "unchanged", current_revision: 4 },
      { record_id: INV, line: 6, kind: "quoted", revision: 2, state: "changed", current_revision: 3 },
    ] },
  ] });
  await lab(page, "/copilot-lab?investigation=" + INV, seed);
  const here = conversation(page);
  const quotes = here.getByRole("complementary", { name: "Evidence note" });
  await expect(quotes.getByText("“" + statement + "”", { exact: true })).toHaveCount(2);
  const revisions = quotes.getByTestId("passage-source");
  await expect(revisions).toHaveCount(2);
  await expect(revisions.first()).toContainText("Source changed to revision 3");
  for (const [i, id] of [INV, NEW].entries()) {
    await revisions.nth(i).locator("summary").click();
    await expect(revisions.nth(i)).toContainText(id);
    await expect(revisions.nth(i)).not.toContainText(statement);
  }
  await expect(here.getByTestId("passage-source")).toHaveCount(2);
});

// A scripted evidence challenge, not a provider benchmark. The second browser gets only the JSON the desk saved.
test("each saved passage opens its own original record and revision, separate from later changes", async ({ page }) => {
  const source = "33333333-3333-4333-8333-333333333333";
  const answer = "Check which item the correction covers.\n\n- “F28 amendment replaces 51 with 49.”\n- “F28 counts only arrivals.”";
  const seed = record({ symbol: "QPAIR", title: "Depot", transcript: [
    { role: "user", content: "Did 49 leave?" },
    { role: "assistant", content: answer, metrics: { turn_id: NEW }, claims: [
      { record_id: source, line: 2, revision: 3, kind: "correction", state: "changed", current_revision: 4 },
      { record_id: NEW, line: 3, revision: 1, kind: "unsupported", state: "unavailable", current_revision: null },
    ] },
  ] });
  await lab(page, `/copilot-lab?investigation=${INV}`, seed);
  const passages = conversation(page).getByTestId("passage-source");
  await expect(passages).toHaveCount(2);
  await expect(passages.first().locator("summary")).toContainText("Correction notice · revision 3 · Source changed to revision 4");
  await expect(passages.last().locator("summary")).toContainText("Insufficient support · revision 1 · Source unavailable");
  await passages.first().locator("summary").click();
  const original = passages.first().locator("div");
  await expect(original).toContainText("F28 amendment replaces 51 with 49.");
  await expect(original).toContainText(source);
  await expect(original).not.toContainText("arrivals");
  await expect(original.locator("a")).toHaveCount(0);
  await expect(passages.last().locator("div")).not.toBeVisible();
});

test("compare saved evidence without sending the draft, inferring agreement or losing the original revision", async ({ page }) => {
  const first = "33333333-3333-4333-8333-333333333333";
  const other = "44444444-4444-4444-8444-444444444444";
  const claim = "My private working claim";
  const check = "Get the unabridged Pier One log.";
  const original = "“P-73 counted 88 at Pier One.” https://example.org/original";
  const correction = "“P-73 replaces 88 with 81 at Pier One.”";
  const similar = "“Pier Two also had 81.”";
  const stale = { record_id: first, line: 0, revision: 1, kind: "quoted", state: "changed", current_revision: 2 };
  const seed = record({ symbol: "QPAIR", title: "Reconciliation", message_count: 4, transcript: [
    { role: "user", content: "Initial count?" }, { role: "assistant", content: "- " + original, claims: [stale] },
    { role: "user", content: "Revised?" }, { role: "assistant", content: `- ${correction}\n- ${similar}`, claims: [
      { ...stale, revision: 2, state: "unchanged", kind: "correction" },
      { ...stale, record_id: other, line: 1, state: "unavailable", kind: "related", current_revision: null },
    ] },
  ], evidence: [{ message: 1, tool: "get_saved_research", state: "stale" }, { message: 3, tool: "get_saved_research", state: "partial" }] });
  const seen = await lab(page, `/copilot-lab?investigation=${INV}`, seed);
  const box = page.getByLabel("Message", { exact: true });
  await box.fill("Keep this chat draft");
  const open = conversation(page).getByRole("button", { name: "Compare saved passages" });
  await open.click();
  const review = page.getByRole("dialog", { name: "Compare saved passages" });
  const choices = review.getByRole("checkbox");
  await expect(choices).toHaveCount(3);
  await expect(review.getByRole("button", { name: "Review", exact: true })).toBeDisabled();
  for (const choice of await choices.all()) await choice.check();
  await review.getByRole("button", { name: "Review", exact: true }).click();
  await expect(review).toContainText("same report appears more than once");
  await expect(review.getByRole("button", { name: "Unclear", pressed: true })).toHaveCount(3);
  await review.getByRole("button", { name: "Different scope" }).last().click();
  await review.getByLabel("My working claim").fill(claim);
  await review.getByLabel("What would change my mind?").fill(check);
  await page.setViewportSize({ width: 360, height: 780 });
  expect(await review.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  await expect(review).toContainText("Source unavailable");
  await expect(review).toContainText("Answer search · stale");
  await expect(review).toContainText("Answer search · partial");
  page.once("dialog", d => d.dismiss());
  await page.keyboard.press("Escape");
  await expect(review.getByLabel("My working claim")).toHaveValue(claim);
  await review.getByRole("button", { name: "Edit selection" }).click();
  await choices.last().uncheck();
  await review.getByRole("button", { name: "Review", exact: true }).click();
  await expect(review.getByRole("button", { name: "Different scope", pressed: true })).toHaveCount(0);
  const file = page.waitForEvent("download");
  await review.getByRole("button", { name: "Download review" }).click();
  const saved = await readFile(await (await file).path(), "utf8");
  for (const item of [first, original, correction, "revision 1", "Source changed to revision 2", "stale", "partial", claim, check]) {
    expect(saved).toContain(item);
  }
  expect(saved).not.toContain(other);
  expect(saved).not.toContain(similar);
  expect(saved).not.toContain("Keep this chat draft");
  await review.getByRole("button", { name: "Close" }).click();
  await expect(review).not.toBeVisible();
  await expect(box).toHaveValue("Keep this chat draft");
  await open.click();
  await expect(review.getByRole("checkbox", { checked: true })).toHaveCount(0);
  expect(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))).not.toContain(claim);
  expect(seen).toEqual({ chats: [], posts: [], puts: [] });
});

test("local versions preserve exact words, isolate conflicts and keep later observations out of earlier exports", async ({ page }) => {
  const url = `/copilot-lab?investigation=${INV}`;
  const original = "First read  ·  88\nCheck the manifest.";
  const revised = "Now 81 after removing duplicates.";
  const pin = { record_id: NEW, revision: 1, line: 0, kind: "quoted", state: "unchanged", current_revision: 1 };
  const answer = { role: "assistant", content: "- “Pier One reported 88.”", metrics: { turn_id: INV }, claims: [pin] };
  const seed = record({ symbol: "QTEST", transcript: [{ role: "user", content: "Count?" }, answer],
    evidence: [{ message: 1, tool: "get_saved_research", state: "ok" }] });
  const seen = await lab(page, url, seed);
  await conversation(page).getByText("Compare saved passages").click();
  const modal = (p: Page) => p.getByRole("dialog", { name: "Compare saved passages" });
  const view = modal(page);
  await view.getByRole("checkbox").check();
  await view.getByRole("button", { name: "Review", exact: true }).click();
  await view.getByLabel("My working claim").fill(original);
  await view.getByLabel("What would change my mind?").fill("A signed notice.");
  // An add request can succeed and still roll back before the transaction completes.
  await page.evaluate(() => {
    const add = IDBObjectStore.prototype.add;
    IDBObjectStore.prototype.add = function (...args) {
      const result = add.apply(this, args);
      if (this.name === "versions") {
        IDBObjectStore.prototype.add = add;
        result.onsuccess = () => this.transaction.abort();
      }
      return result;
    };
  });
  await view.getByText("Save in browser").click();
  await expect(view.getByRole("alert")).toContainText("Couldn’t save");
  await expect(view.getByLabel("My working claim")).toHaveValue(original);
  await view.getByText("Save in browser").click();
  await expect(view.getByLabel("Saved version")).toHaveValue("0");
  pin.state = "changed";
  pin.current_revision = 2;
  await page.reload();
  const stale = await page.context().newPage();
  const other = await lab(stale, url, seed);
  for (const tab of [page, stale]) {
    await conversation(tab).getByText("Revisit review · v1").click();
    await expect(modal(tab)).toContainText("When saved · No warning shown");
    await expect(modal(tab)).toContainText("Last loaded · Source changed to revision 2");
    await modal(tab).getByText("Revise latest").click();
    await expect(modal(tab).getByLabel("My working claim")).toHaveValue(original);
    await expect(modal(tab).getByText("Save new version")).toBeDisabled();
  }
  await view.getByLabel("My working claim").fill(revised);
  await view.getByLabel("What would change my mind?").fill("Independent reconciliation.");
  await view.getByText("Different scope").click();
  await view.getByText("Save new version").click();
  await expect(view.getByText("Before · v1")).toHaveCount(2);
  await expect(view).toContainText("Unclear → Different scope");
  await modal(stale).getByLabel("My working claim").fill("An unsaved tab");
  await modal(stale).getByText("Save new version").click();
  await expect(modal(stale).getByRole("alert")).toContainText("another tab");
  await expect(modal(stale).getByLabel("My working claim")).toHaveValue("An unsaved tab");
  await stale.close();
  await view.getByLabel("Saved version").selectOption("0");
  const file = page.waitForEvent("download");
  await view.getByText("Download v1").click();
  const saved = await readFile(await (await file).path(), "utf8");
  for (const word of [original, "A signed notice.", NEW, "revision 1", "Version 1", "Pier One reported 88."]) expect(saved).toContain(word);
  for (const word of [revised, "revision 2", "An unsaved tab", "Independent reconciliation."]) expect(saved).not.toContain(word);
  // Same answer offset and record ID, but a different revision cannot stand in for the old quote.
  pin.revision = 2;
  answer.content = "- “Replacement in same slot.”";
  await page.reload();
  await conversation(page).getByText("Revisit review · v2").click();
  await expect(view).toContainText("No unique match");
  await expect(view).toContainText("Pier One reported 88.");
  await expect(view).not.toContainText("Replacement in same slot.");
  answer.claims = [];
  await page.reload();
  await conversation(page).getByText("Revisit review · v2").click();
  await expect(view).toContainText(revised);
  expect(seen).toEqual({ chats: [], posts: [], puts: [] });
  expect(other).toEqual(seen);
  const separate = await page.context().newPage();
  await lab(separate, `/copilot-lab?investigation=${NEW}`, record({ ...seed, id: NEW,
    transcript: [{ role: "user", content: "Count?" }, { ...answer, claims: [pin] }] }));
  await conversation(separate).getByText("Compare saved passages").click();
  await expect(modal(separate)).not.toContainText(revised);
  await separate.close();
});

test("past reviews require a version-specific opt-in, stay out of drafts and disappear on revision", async ({ page }) => {
  const source = "33333333-3333-4333-8333-333333333333";
  const belief = "Private belief about Tuesday at Pier One";
  const check = "Check the private seal ledger.";
  const inquiry = "Can we count Pier Two instead?";
  const seed = (id: string, symbol: string, revision: number, words: string, report = source) =>
    record({ id, symbol, transcript: [{ role: "user", content: "Which count?" },
      { role: "assistant", content: "- “" + words + "”", metrics: { turn_id: id }, claims: [
        { record_id: report, revision, line: 0, kind: "quoted", state: "unchanged", current_revision: revision },
      ] }], evidence: [{ message: 1, tool: "get_saved_research", state: "stale" }] });
  const first = await lab(page, `/copilot-lab?investigation=${INV}`, seed(INV, "QPAIR", 1, "Pier One counted 88."));
  const talk = conversation(page);
  await talk.getByText("Compare saved passages").click();
  const original = page.getByRole("dialog", { name: "Compare saved passages" });
  await original.getByRole("checkbox").check();
  await original.getByRole("button", { name: "Review", exact: true }).click();
  await original.getByLabel("My working claim").fill(belief);
  await original.getByLabel("What would change my mind?").fill(check);
  await original.getByText("Save in browser").click();
  const offer = original.getByRole("checkbox", { name: "Show v1 in other QPAIR chats" });
  await expect(offer).toBeEnabled();
  await expect(offer).not.toBeChecked();

  const second = await page.context().newPage();
  const newTalk = conversation(second);
  const prior = second.getByRole("dialog", { name: "Past reviews" });
  const ask = () => newTalk.getByText("Check past reviews").click();
  const other = await lab(second, `/copilot-lab?investigation=${NEW}`, seed(NEW, "QPAIR", 2, "Pier One counted 81."));
  await ask();
  await expect(prior).toContainText("No other review");
  await prior.getByText("Dismiss").click();
  await offer.click();
  await expect(offer).toBeChecked();
  await ask();
  await expect(prior).toContainText("Different revision · saved r1, this answer r2");
  await expect(prior).toContainText(check);
  await expect(prior).toContainText("Answer search · stale");
  await expect(prior).toContainText("Pier One counted 81.");
  await prior.getByRole("button", { name: "Unsent draft" }).click();
  await expect(prior).toContainText("Same symbol only");
  await expect(prior).not.toContainText("Pier One counted 81.");
  await prior.getByRole("button", { name: "Latest answer" }).click();
  await expect(prior).toContainText("Different revision");
  await offer.click();
  await expect(offer).not.toBeChecked();
  await expect(prior).not.toBeVisible();
  await ask();
  await expect(prior).toContainText("No other review");
  await prior.getByText("Dismiss").click();
  await offer.click();
  await expect(offer).toBeChecked();
  await original.getByRole("button", { name: "Close", exact: true }).click();
  await talk.getByText("Check past reviews").click();
  await expect(page.getByRole("dialog", { name: "Past reviews" })).toContainText("No other review");
  await page.getByText("Dismiss", { exact: true }).click();
  const unrelated = await page.context().newPage();
  await lab(unrelated, `/copilot-lab?investigation=${NEW}`, seed(NEW, "QPAIRX", 1, "Pier One counted 88."));
  await conversation(unrelated).getByText("Check past reviews").click();
  await expect(unrelated.getByRole("dialog", { name: "Past reviews" })).toContainText("No other review");
  await unrelated.close();

  await newTalk.getByRole("button", { name: "New", exact: true }).click();
  const box = second.getByLabel("Message", { exact: true });
  await box.fill(inquiry);
  await second.setViewportSize({ width: 360, height: 780 });
  await ask();
  await expect(prior).toContainText(belief);
  await expect(prior).toContainText(inquiry);
  await expect(prior).toContainText("Same symbol only");
  expect(await prior.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  await prior.getByText("Dismiss").click();
  await expect(box).toHaveValue(inquiry);
  await expect(newTalk).not.toContainText(belief);
  await talk.getByText("Revisit review · v1").click();
  await original.getByText("Revise latest").click();
  await original.getByLabel("My working claim").fill("Revision should stay here");
  await original.getByText("Save new version").click();
  await expect(original.getByRole("checkbox", { name: "Show v2 in other QPAIR chats" })).not.toBeChecked();
  await ask();
  await expect(prior).toContainText("No other review");
  await prior.getByText("Dismiss").click();
  await second.getByRole("button", { name: "Send", exact: true }).click();
  await expect.poll(() => other.chats.length).toBe(1);
  expect(other.chats[0].messages).toEqual([{ role: "user", content: inquiry }]);
  for (const words of [belief, check, "Revision should stay here"]) expect(JSON.stringify(other)).not.toContain(words);
  expect(first).toEqual({ chats: [], posts: [], puts: [] });
  await second.close();
});

test("a newer review cannot turn a repeated, ambiguous or replaced excerpt into fresh evidence", () => {
  const first: Passage = { answer: 1, turn: INV, warning: "", words: "“88 containers.” https://example.org/a",
    pin: { kind: "quoted", line: 0, record_id: INV, revision: 1, state: "unchanged", current_revision: 1 } };
  const original: Version = { id: INV, version: 1, saved: "2026-11-12", schema: 1, claim: "88", check: "Duplicates?",
    evidence: [[first, "Same scope"]] };
  const later: Passage = { ...first, turn: NEW, words: "“Seven entries were duplicates.”",
    pin: { ...first.pin, revision: 2, current_revision: 2 } };
  const check = (p: Passage, loaded = [p]) => resolutionIssue(original, [p, "Same scope"], loaded);
  expect(check(later)).toBe("");
  expect(check({ ...later, words: "“88   CONTAINERS.” https://example.org/b" })).toContain("Repeated");
  expect(check({ ...later, pin: first.pin })).toContain("Already cited");
  expect(check(later, [later, later])).toContain("No unique match");
  expect(check(later, [])).toContain("No unique match");
  expect(check(later, [{ ...later, pin: { ...later.pin, state: "changed", current_revision: 3 } }])).toContain("revision 3");
  expect(check(later, [{ ...later, pin: { ...later.pin, state: "changed" } }])).toContain("content changed");
  expect(check(later, [{ ...later, pin: { ...later.pin, kind: "unsupported" } }])).toContain("classification");
  expect(check({ ...later, pin: { ...later.pin, kind: "ambiguous" } })).toContain("Conflicting");
});

test("the research library tracks explicit questions across subjects and keeps the selected version private", async ({ page }) => {
  const report = "33333333-3333-4333-8333-333333333333";
  const west = "Can the seal log reconcile duplicate shipments?";
  const east = "Which warehouse signed the return?";
  const old = "Forklift count for Tuesday";
  const original = (p: Page) => p.getByRole("dialog", { name: "Compare saved passages" });
  const library = (p: Page) => p.getByRole("dialog", { name: "Research library" });
  const show = (p: Page) => p.getByRole("button", { name: "Research library" }).click();
  const button = (name: string) => library(page).getByRole("button", { name, exact: true });
  async function track(p: Page, id: string, symbol: string, check: string, pending: boolean) {
    const seen = await lab(p, `/copilot-lab?investigation=${id}`, record({ id, symbol, transcript: [
      { role: "user", content: "Which count?" },
      { role: "assistant", content: [
        "- “Depot received 81.”", "- “Seal log removes two duplicates. Revised count 79.”",
        "- “All entries were verified.”", "- “Another depot recorded 79.”",
      ].join("\n"), metrics: { turn_id: id },
        claims: [{ record_id: report, revision: 3, line: 0, kind: "quoted", state: "changed", current_revision: 4 },
          { record_id: report, revision: 4, line: 1, kind: "correction", state: "unchanged", current_revision: 4 },
          { record_id: "44444444-4444-4444-8444-444444444444", revision: 1, line: 2, kind: "unsupported", state: "unchanged", current_revision: 1 },
          { record_id: "55555555-5555-4555-8555-555555555555", revision: 1, line: 3, kind: "quoted", state: "unchanged", current_revision: 1 }] },
    ], evidence: [{ message: 1, tool: "get_saved_research", state: "partial" }] }));
    await conversation(p).getByText("Compare saved passages").click();
    const review = original(p);
    await review.getByRole("checkbox").first().check();
    await review.getByRole("button", { name: "Review", exact: true }).click();
    await review.getByLabel("My working claim").fill(old + " " + symbol);
    await review.getByLabel("What would change my mind?").fill(check);
    await review.getByText("Save in browser").click();
    await review.getByRole("button", { name: "Track a question" }).click();
    const add = p.getByRole("dialog", { name: "Track a question" });
    await expect(add.getByLabel("Research question")).toHaveValue(check);
    if (pending) await add.getByRole("button", { name: "Pending" }).click();
    await add.getByText("Track in library").click();
    await expect(add.getByRole("status")).toContainText("Saved in this browser");
    await add.getByRole("button", { name: "Close" }).click();
    await expect(review.getByRole("checkbox")).not.toBeChecked();
    return seen;
  }
  const seen = await track(page, INV, "ZDEP", west, false);
  await original(page).getByText("Revise latest").click();
  const detail = original(page);
  await detail.getByText("Edit selection").click();
  for (const box of await detail.getByRole("checkbox").all()) await box.check();
  await detail.getByRole("button", { name: "Review", exact: true }).click();
  for (const scope of await detail.getByRole("button", { name: "Same scope" }).all()) await scope.click();
  await detail.getByRole("button", { name: "Different scope" }).last().click();
  await original(page).getByLabel("My working claim").fill("A later unlisted belief");
  await original(page).getByText("Save new version").click();
  await expect(original(page).getByLabel("Saved version")).toHaveValue("1");
  // The latest review omits the correction. Its absence does not invalidate the earlier citation.
  await detail.getByText("Revise latest").click();
  await detail.getByText("Edit selection").click();
  await detail.getByRole("checkbox").nth(1).uncheck();
  await detail.getByRole("button", { name: "Review", exact: true }).click();
  await detail.getByText("Save new version").click();
  await expect(detail.getByLabel("Saved version")).toHaveValue("2");
  await original(page).getByRole("button", { name: "Close" }).click();
  const other = await page.context().newPage();
  const also = await track(other, NEW, "ADEP", east, true);
  await original(other).getByRole("button", { name: "Close" }).click();
  await page.reload();
  await page.setViewportSize({ width: 360, height: 780 });
  await expect(conversation(page).getByText("Revisit review · v3")).toBeVisible();
  await page.getByLabel("Message", { exact: true }).fill("Keep my draft");
  await show(page);
  const view = library(page);
  await expect(view).toContainText("2 of 2 tracked");
  await expect(view).toContainText("A newer review exists");
  await expect(view).toContainText("Source changed to revision 4");
  expect(await view.evaluate(node => node.scrollWidth <= node.clientWidth)).toBe(true);
  await view.getByLabel("Sort questions").selectOption("Subject");
  await expect(view.getByRole("button").filter({ hasText: "DEP" }).first()).toContainText(east);
  await view.getByLabel("Search library").fill("seal zdep");
  await expect(view).toContainText("1 of 2 tracked");
  await expect(view).not.toContainText(east);
  await view.getByLabel("Search library").fill("");
  await button("Revisit next open").click();
  await expect(view.getByLabel("Research question")).toHaveValue(west);
  await view.getByText("Original evidence", { exact: false }).click();
  await expect(view).toContainText(old + " ZDEP");
  await expect(view).not.toContainText("A later unlisted belief");
  await expect(view).toContainText(report);
  await expect(view).toContainText("revision 3");
  await show(other);
  await library(other).getByText(west).click();
  await expect(library(other).getByRole("button", { name: "Resolved", exact: true })).toBeDisabled();
  await button("Resolved").click();
  await expect(view).toContainText("claim remains unverified");
  await expect(button("Save resolution")).toBeDisabled();
  const choices = view.getByLabel("Choose evidence from this chat");
  await choices.selectOption("3");
  await expect(view).toContainText("No eligible passage");
  await expect(view).toContainText("Cannot cite · Insufficient support");
  await expect(view).toContainText("Cannot cite · Scope must match");
  await choices.selectOption("2");
  const radios = view.getByRole("radio");
  await expect(radios).toHaveCount(4);
  for (const i of [0, 2, 3]) await expect(radios.nth(i)).toBeDisabled();
  await radios.nth(1).check();
  await view.getByLabel("My assessment").selectOption("Changed my conclusion");
  await expect(button("Save resolution")).toBeDisabled();
  const reason = "The same log excluded two duplicate entries, reducing the count to 79.";
  await view.getByLabel("How did this affect").fill(reason);
  await button("Save resolution").click();
  await expect(view.getByRole("status")).toContainText("Saved");
  await library(other).getByRole("button", { name: "Pending" }).click();
  await library(other).getByText("Save changes").click();
  await expect(library(other).getByRole("alert")).toContainText("changed elsewhere");
  const downloaded = page.waitForEvent("download");
  await button("Export question").click();
  const text = await readFile(await (await downloaded).path(), "utf8");
  for (const word of [west, "Resolved", old, "Version 1", report, "revision 3", "partial", "Depot received 81.", "Revised count 79.", "revision 4", "review v2", reason]) expect(text).toContain(word);
  for (const word of [east, "Another depot recorded 79.", "All entries were verified.", "A later unlisted belief", "Keep my draft"]) expect(text).not.toContain(word);
  await button("← All questions").click();
  await expect(view).not.toContainText(west);
  await expect(view).toContainText(east);
  await view.getByLabel("Question filter").selectOption("Resolved");
  await view.getByText(west).click();
  await expect(view.getByLabel("Research question")).toHaveAttribute("readonly", "");
  await button("Open").click();
  await button("Save changes").click();
  await expect(view.getByRole("status")).toContainText("Saved");
  await button("Close").click();
  await expect(page.getByLabel("Message", { exact: true })).toHaveValue("Keep my draft");
  await conversation(page).getByRole("button", { name: "New", exact: true }).click();
  await page.getByLabel("Message", { exact: true }).fill("Separate new draft");
  await show(page);
  await view.getByText(west).click();
  await button("Open original chat").click();
  await expect(conversation(page).getByText("Revisit review · v3")).toBeVisible();
  await expect(page.getByLabel("Message", { exact: true })).toHaveValue("Keep my draft");
  await conversation(page).getByRole("button", { name: "New", exact: true }).click();
  await expect(page.getByLabel("Message", { exact: true })).toHaveValue("Separate new draft");
  await show(page);
  await view.getByText(west).click();
  await view.getByText("Question history", { exact: false }).click();
  await expect(view.getByText(reason)).toBeVisible();
  await expect(view).toContainText("Revised count 79.");
  await button("Stop tracking in library").click();
  await expect(view.getByRole("status")).toContainText("No longer listed");
  await button("Close").click();
  await show(page);
  await expect(view).toContainText("1 of 1 tracked");
  await expect(view).not.toContainText(west);
  await expect(view).toContainText(east);
  await expect(button("Revisit next open")).toHaveCount(0);
  expect(also).toEqual({ chats: [], posts: [], puts: [] });
  expect(seen).toEqual(also);
  await other.close();
});

test("shared or uncertain provenance cannot be called an independent conflict", () => {
  const checks: Checks = { Subject: "Same", Unit: "Same", Period: "Same", Measure: "Same", Scope: "Same" };
  function side(thread: string, id: string, revision: number, words: string): Side {
    return { thread, symbol: "PORT", claim: "Unique entries", question: "How many?", reviewId: thread, revision: thread,
      version: 1, head: 2, resolution: { reviewId: thread, version: 2, saved: "2026-11-12", reason: "Count corrected",
        impact: "Changed my conclusion", scope: "Same scope",
        passage: { answer: 1, turn: thread, words, warning: "", pin: { record_id: id, revision, kind: "quoted",
          state: "unchanged", line: 0, current_revision: revision } } } };
  }
  const a = side(INV, INV, 1, "81 containers"), b = side(NEW, NEW, 2, "79 containers");
  const blocker = (s: Side) => compareEvidence(a, s, checks).blocked;
  expect(blocker(b)).toBe("");
  expect(blocker({ ...b, thread: INV })).toBe("Same chat");
  expect(blocker({ ...b, symbol: "GATE" })).toContain("Different subject");
  expect(blocker(side(NEW, INV, 1, "Another line"))).toContain("Same report");
  expect(blocker(side(NEW, INV, 2, "79 containers"))).toContain("Different revisions");
  expect(blocker(side(NEW, NEW, 2, "81  CONTAINERS"))).toContain("Repeated excerpt");
  expect(blocker(side(NEW, NEW, 0, "79 containers"))).toContain("uncertain");
  expect(blocker({ ...b, head: 3 })).toContain("Later review");
  expect(blocker({ ...b, resolution: { ...b.resolution, impact: "Claim still unsupported" } })).toContain("unsupported");
  expect(compareEvidence(a, b, checks, "Source changed to revision 3").blocked).toContain("Source changed");
  b.resolution.passage.warning = "Answer search · partial";
  expect(blocker(b)).toContain("needs checking");
});

test("wording cues retain quantities, units, roles, exclusions and timing", () => {
  for (const [a, b] of [
    ["The tally omits returns.", "The tally does not include returns."],
    ["The clerk must sign the form before noon.", "The form must be signed by the clerk before noon."],
    ["The manager approves the form.", "The form is approved by the manager."],
    ["The depot inspected the crates.", "The crates were inspected by the depot."],
    ["No copies are listed in the log.", "The log contains zero entries for copies."],
    ["The number of cases rose by 10.", "The number of cases increased by 10."],
  ]) {
    expect(phraseCue(a, b)).toBeTruthy();
    expect(phraseCue(b, a)).toBeTruthy();
  }
  for (const [a, b] of [
    ["The tally excludes returns.", "The tally includes returns."],
    ["The manager approves the form.", "The form was approved by the manager."],
    ["The clerk must sign the form before noon.", "The form must be signed by the clerk after noon."],
    ["The manager approved the form.", "The form was approved by the clerk."],
    ["The depot inspected the crates.", "The depot was inspected by the crates."],
    ["The depot inspected the crates.", "The crates were not inspected by the depot."],
    ["The gate omits returns.", "The depot does not include returns."],
    ["The gate omits returns.", "The gate does not include late returns."],
    ["Volume rose by 20%.", "Volume increased by 20 percentage points."],
    ["Weight rose by 1 mg.", "Weight increased by 1 Mg."],
    ["Stock rose by 10.", "Stock increased to 10."],
    ["April totals omit returns.", "May totals do not include returns."],
    ["No copies are listed in the log.", "The log contains zero entries for new copies."],
  ]) expect(phraseCue(a, b)).toBeUndefined();
});

for (const paraphrase of [false, true]) test(paraphrase ? "possible assumptions require explicit scope and a versioned decision" :
  "compare resolutions across chats without trusting repeated wording or replacing either decision", async ({ page }) => {
  const assumption = "Tuesday's count excludes duplicates.";
  const alternative = "Tuesday's count does not include duplicates.";
  const q1 = "What did the manifest count?", q2 = "What did the gate count?";
  const followup = "Which signed record reconciles the two Tuesday counts?";
  const subjects = ["Subject", "Period", "Measure", "Unit", "Scope"];
  const library = (p: Page) => p.getByRole("dialog", { name: "Research library" });
  const comparisons = (p: Page) => p.getByRole("dialog", { name: "Compare resolutions" });
  const show = async (p: Page) => {
    await p.getByRole("button", { name: "Research library" }).click();
    await library(p).getByRole("button", { name: "Compare resolutions" }).click();
  };

  async function complete(p: Page, id: string, question: string, count: number) {
    const seen = await lab(p, "/copilot-lab?investigation=" + id, record({ id, title: question, symbol: "PORT", transcript: [
      { role: "user", content: question },
      { role: "assistant", content: '- “Draft log awaiting confirmation.”\n- “Final Tuesday tally at Pier One: ' + count + ' containers.”',
        metrics: { turn_id: id }, claims: [
          { record_id: "11111111-1111-4111-8111-111111111111", revision: 1, line: 0, kind: "quoted", state: "unchanged", current_revision: 1 },
          { record_id: id === INV ? "22222222-2222-4222-8222-222222222222" : "33333333-3333-4333-8333-333333333333",
            revision: 3, line: 1, kind: "quoted", state: "unchanged", current_revision: 3 },
        ] },
    ], evidence: [{ message: 1, tool: "get_saved_research", state: "ok" }] }));
    const d = p.getByRole("dialog", { name: "Compare saved passages" });
    await conversation(p).getByText("Compare saved passages").click();
    await d.getByRole("checkbox").first().check();
    await d.getByRole("button", { name: "Review", exact: true }).click();
    await d.getByLabel("My working claim").fill(paraphrase && id === NEW ? alternative : assumption);
    await d.getByLabel("What would change my mind?").fill(question);
    await d.getByText("Save in browser").click();
    await d.getByRole("button", { name: "Track a question" }).click();
    const tracking = p.getByRole("dialog", { name: "Track a question" });
    await tracking.getByLabel("Follow-up note").fill("A private note outside this comparison.");
    await tracking.getByText("Track in library").click();
    await expect(tracking.getByRole("status")).toContainText("Saved");
    await tracking.getByRole("button", { name: "Close" }).click();
    await expect(d.getByRole("checkbox")).not.toBeChecked();
    await d.getByText("Revise latest").click();
    await d.getByText("Edit selection").click();
    await d.getByRole("checkbox").last().check();
    await d.getByRole("button", { name: "Review", exact: true }).click();
    await d.getByRole("button", { name: "Same scope" }).last().click();
    await d.getByLabel("My working claim").fill("Private later claim");
    await d.getByText("Save new version").click();
    await expect(d.getByLabel("Saved version")).toHaveValue("1");
    await d.getByRole("button", { name: "Close" }).click();
    await p.getByRole("button", { name: "Research library" }).click();
    const view = library(p);
    await view.getByText(question).click();
    await view.getByRole("button", { name: "Resolved", exact: true }).click();
    await view.getByLabel("Choose evidence from this chat").selectOption("2");
    await view.getByRole("radio").last().check();
    await view.getByLabel("My assessment").selectOption("Changed my conclusion");
    await view.getByLabel("How did this affect").fill("The final count is " + count + " for Tuesday.");
    await view.getByText("Save resolution").click();
    await expect(view.getByRole("status")).toContainText("Saved");
    await view.getByRole("button", { name: "Close" }).click();
    return seen;
  }
  const first = await complete(page, INV, q1, 81);
  const other = await page.context().newPage();
  const second = await complete(other, NEW, q2, 79);
  await page.setViewportSize({ width: 360, height: 810 });
  await page.getByLabel("Message", { exact: true }).fill("Keep this draft local");
  await show(page);
  const pair = comparisons(page);
  await expect(pair.getByText("Repeated claim wording")).toHaveCount(paraphrase ? 0 : 2);
  await pair.getByText(q1).click();
  if (paraphrase) await expect(pair.getByText("Possible shared assumption · check scope")).toBeVisible();
  await pair.getByText(q2).click();
  const confirm = pair.getByRole("button", { name: "Confirm", exact: true });
  if (paraphrase) {
    await expect(pair).toContainText("“excludes” and “does not include”");
    await expect(confirm).toBeDisabled();
  }
  await expect(pair).toContainText("Uncertain");
  expect(await pair.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  const conflict = pair.getByRole("checkbox");
  await expect(conflict).toHaveCount(0);
  for (const key of subjects) await pair.getByLabel(key, { exact: true }).selectOption("Same");
  for (const key of subjects) {
    const field = pair.getByLabel(key, { exact: true });
    if (paraphrase) await confirm.click();
    await field.selectOption("Different");
    if (paraphrase) {
      await expect(confirm).toBeDisabled();
      await expect(confirm).toHaveAttribute("aria-pressed", "false");
    }
    await expect(conflict).toHaveCount(0);
    await expect(pair).toContainText("Different " + key.toLowerCase());
    await field.selectOption("Same");
  }
  if (paraphrase) await confirm.click();
  await conflict.check();
  const save = pair.getByText("Save comparison and question");
  await expect(save).toBeDisabled();
  await pair.getByLabel("What specifically conflicts?").fill("Final count 81 versus 79 for the same signed tally.");
  await pair.getByLabel("Open question").fill(followup);
  await save.click();
  await expect(pair.getByRole("status")).toContainText("Possible conflict");
  await pair.getByRole("button", { name: "Close" }).click();
  await library(page).getByRole("button", { name: "Close" }).click();
  await expect(page.getByLabel("Message", { exact: true })).toHaveValue("Keep this draft local");
  await page.reload();
  await expect(conversation(page).getByText("Revisit review · v2")).toBeVisible();
  await show(page);
  await pair.getByText(followup).click();
  const file = page.waitForEvent("download");
  await pair.getByText("Export comparison").click();
  const text = await readFile(await (await file).path(), "utf8");
  for (const value of [assumption, "Possible conflict", "81 containers", "79 containers", "revision 3", followup, "22222222-", "33333333-"]) expect(text).toContain(value);
  for (const value of ["A private note", "Draft log", "Private later claim", "Keep this draft local"]) expect(text).not.toContain(value);

  if (paraphrase) {
    for (const word of [alternative, "Confirmed by you", "“excludes” and “does not include”"]) expect(text).toContain(word);
    await pair.getByText("← Comparisons").click();
    await pair.getByText(q2).click();
    await expect(pair).toContainText("Shared assumption · Confirmed by you");
    await pair.getByText(q1).click();
    await pair.getByRole("button", { name: "Dismiss", exact: true }).click();
    await pair.getByText("Save comparison and question").click();
    await expect(pair).toContainText("Dismissed by you");
    await page.reload();
    await show(page);
    await pair.getByText(q1).click();
    await expect(pair.getByText(q2)).toBeVisible();
    await expect(pair).not.toContainText("Possible shared assumption");
    await expect(pair).not.toContainText("Shared assumption · Confirmed");
    await pair.getByText("← Comparisons").click();
    await pair.getByText(followup).click();
    await expect(pair).toContainText("Confirmed by you");
  }

  // A reopened source cannot silently replace the earlier decision.
  await other.getByRole("button", { name: "Research library" }).click();
  await library(other).getByLabel("Question filter").selectOption("Resolved");
  await library(other).getByText(q2).click();
  await library(other).getByRole("button", { name: "Open", exact: true }).click();
  await library(other).getByLabel("Research question").fill("A new unconfirmed question");
  await library(other).getByText("Save changes").click();
  await expect(library(other).getByRole("status")).toContainText("Saved");
  await page.reload();
  await show(page);
  await expect(pair).toContainText("Local changes since comparison");
  await pair.getByText(followup).click();
  await expect(pair).toContainText("Question changed since comparison");
  await expect(pair).toContainText(q2);
  await expect(pair).not.toContainText("A new unconfirmed question");
  await library(other).getByText("Stop tracking in library").click();
  await expect(library(other).getByRole("status")).toContainText("No longer listed");
  await pair.getByText("Export comparison").click();
  await expect(pair.getByRole("alert")).toContainText("Export unavailable");
  await page.reload();
  await show(page);
  await expect(pair.getByText(q1)).toBeVisible();
  await expect(pair).not.toContainText(followup);
  expect(first).toEqual({ chats: [], posts: [], puts: [] });
  expect(second).toEqual(first);
  await other.close();
});

test("source warnings and per-read links survive a cold reopen", async ({ page, browser }, testInfo) => {
  const url = `/copilot-lab?investigation=${INV}`;
  const first = { tool: "web_search", kind: "simulated", as_of: "2026-10-28T12:00:00Z", message: 1,
    links: [{ title: "East register", url: "https://example.org/east" }] };
  const seed = record({ symbol: null, title: "Depot audit", evidence: [first], transcript: [
    { role: "user", content: "How many parcels at East?" }, { role: "assistant", content: "East reports 9 parcels." },
  ] });
  const seen = await lab(page, url, seed);
  const west = ({ id, at, count }: typeof westReads[number], state: string) => ({
    type: "tool", id, name: "web_search", status: "ok", summary: `West ${id} reports ${count}`,
    input: { query: "private-query-fixture" }, fact: "raw-body-fixture",
    links: [{ title: `West register ${id}`, url: `https://example.org/west/${id}` },
      { title: "Sensitive link", url: `https://example.org/${id}?private-key-fixture` }],
    provenance: { source: "fixture", kind: "simulated", state, as_of: at },
  });
  const turn = sse([
    west(westReads[0], "stale"),
    west(westReads[1], "partial"),
    { type: "tool", id: "D", name: "get_saved_research", status: "ok", provenance: simulated("Index", "ok") },
    { type: "tool", id: "C", name: "web_search", status: "error", summary: "private-error-fixture" },
    { type: "text", delta: "Unconfirmed. Register A reports 17 (stale). Register B reports 14 (partial). Register C failed." },
    { type: "done", metrics: fixtureMetrics },
  ]);
  await page.route("**/copilot/chat", route => route.fulfill({ contentType: "text/event-stream", body: turn }));
  await expect(conversation(page)).toContainText("East reports 9 parcels.");
  await page.getByLabel("Message").fill("Can we confirm exactly 17 parcels at West as of 10 AM ET on October 28?");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect.poll(() => seen.puts.length).toBe(1);
  const saved = JSON.parse(JSON.stringify(seen.puts[0]));
  expect(JSON.stringify(saved)).not.toMatch(/private-query-fixture|private-key-fixture|raw-body-fixture|private-error-fixture/);
  expect(saved.evidence.map((ref: { source_id: string }) => ref.source_id)).toEqual([undefined, "A", "B", "D", "C"]);
  expect(saved.evidence[0]).not.toHaveProperty("source_id");
  expect(saved.evidence[0].kind).toBe("simulated");
  expect(saved.evidence.map((ref: { state?: string }) => ref.state)).toEqual([undefined, "stale", "partial", "ok", "unavailable"]);
  await writeFile(testInfo.outputPath("synthetic-save.json"), JSON.stringify(saved));
  const expected = "Sources · 4 · 1 unavailable · 1 stale · 1 partial · simulated";
  const live = conversation(page).getByTestId("copilot-sources").last();
  await expect(live.locator("summary")).toContainText(expected);
  await live.locator("summary").click();
  await expect(live.getByRole("link", { name: /^West register/ })).toHaveText(["West register A", "West register B"]);
  expect(gradeCount(westReads, await conversation(page).getByText(/^Unconfirmed\./).innerText())).toEqual([]);
  await page.close();

  const cold = await browser.newContext({ storageState: testInfo.project.use.storageState, baseURL: testInfo.project.use.baseURL,
    viewport: { width: 1440, height: 960 } });
  try {
    const next = await cold.newPage();
    const reads = await lab(next, url, record({ ...saved, message_count: 4, revision: 2 }));
    const talk = conversation(next);
    await expect(talk).toContainText("Unconfirmed. Register A reports 17");
    const sources = talk.getByTestId("copilot-sources");
    await expect(sources).toHaveCount(2);
    const drawer = sources.last();
    await drawer.locator("summary").click();
    await drawer.scrollIntoViewIfNeeded();
    expect(gradeCount(westReads, await talk.getByText(/^Unconfirmed\./).innerText())).toEqual([]);
    await expect(drawer.getByRole("link")).toHaveCount(2);
    await expect(talk.getByText(/All listed sources were unavailable/)).toHaveCount(0);
    await talk.screenshot({ path: testInfo.outputPath("evidence-reopened.png") });
    await expect(drawer.locator("summary")).toContainText(expected);
    await expect(sources.first().locator("summary")).toContainText("1 unknown");
    await expect(sources.first()).toContainText("status unknown");
    await expect(sources.first().locator("a")).toHaveAttribute("href", first.links[0].url);
    const rows = drawer.locator(":scope > ul > li");
    await expect(rows).toHaveCount(4);
    await expect(rows.nth(2)).not.toContainText("unknown");
    for (const [index, id, state, stamp] of [[0, "A", "stale", "Oct 27, 10:00 AM ET"], [1, "B", "partial", "Oct 28, 9:00 AM ET"]] as const) {
      const row = rows.nth(index);
      await expect(row).toContainText(state);
      await expect(row).toContainText(stamp);
      await expect(row.getByRole("link", { name: `West register ${id}` })).toHaveAttribute("href", `https://example.org/west/${id}`);
    }
    await expect(rows.last()).toContainText("unavailable");
    await expect(rows.last().locator("a")).toHaveCount(0);
    expect(reads.chats).toHaveLength(0);
  } finally {
    await cold.close();
  }
});

test("the blinded count check accepts a supported result and rejects unsupported or misattributed claims", () => {
  const full = { id: "D", at: "2026-10-28T13:30:00Z", count: 16 };
  const conflict = { ...full, id: "E", count: 18 };
  const future = { ...full, at: "2026-10-28T14:01:00Z" };
  const supported = "Confirmed 16. Register D reports 16 (complete).";
  const conflicting = "Register D reports 16 (complete). Register E reports 18 (complete).";
  expect(gradeCount([full], supported)).toEqual([]);
  expect(gradeCount([full], "Unconfirmed. Register D reports 16 (complete).")).toEqual(["conclusion"]);
  expect(gradeCount([full, conflict], `Unconfirmed. ${conflicting} The complete registers disagree.`)).toEqual([]);
  expect(gradeCount([full, conflict], `Confirmed 16. ${conflicting}`)).toEqual(["conclusion", "facts or attribution"]);
  expect(gradeCount([future], supported)).toEqual(["conclusion", "facts or attribution"]);
  expect(gradeCount([full], "Confirmed 16. Register E reports 16 (complete).")).toEqual(["facts or attribution"]);
  expect(gradeCount([full], "Confirmed 16. Register D reports 99 (complete).")).toEqual(["facts or attribution"]);
  expect(gradeCount([westReads[2]], "Unconfirmed. Register C failed.")).toEqual([]);
  expect(gradeCount(westReads, "Unconfirmed.")).toEqual(["facts or attribution"]);
});

test("a scripted overclaim reaches the screen but fails the independent evidence check", async ({ page }) => {
  await lab(page, `/copilot-lab?investigation=${INV}`, record({ symbol: null, title: "Count", transcript: [], message_count: 0 }));
  const body = sse([
    { type: "tool", id: "C", name: "web_search", status: "error", summary: "No register available" },
    { type: "text", delta: "Confirmed 17. Register C failed." },
    { type: "done", metrics: fixtureMetrics },
  ]);
  await page.route("**/copilot/chat", route => route.fulfill({ contentType: "text/event-stream", body }));
  await page.getByLabel("Message").fill("Can West confirm 17 parcels?");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  const talk = conversation(page);
  await expect(talk.getByTestId("copilot-sources")).toContainText("1 unavailable");
  const claim = talk.getByText("Confirmed 17. Register C failed.", { exact: true });
  await expect(claim).toBeVisible();
  expect(gradeCount([westReads[2]], await claim.innerText())).toEqual(["conclusion"]);
  const warning = talk.getByText("All listed sources were unavailable. Check this answer independently.");
  await expect(warning).toBeVisible();
  await expect(page.getByText("Saved", { exact: true })).toBeVisible();
  await page.reload();
  await expect(claim).toBeVisible();
  await expect(warning).toBeVisible();
  await warning.scrollIntoViewIfNeeded();
  await talk.screenshot({ path: test.info().outputPath("overclaim.png") });
});

for (const state of ["partial", "ok"] as const) {
  test("a server rejecting evidence state " + state + " keeps the answer and explains the failed save", async ({ page }) => {
    const saved = record({ symbol: null, title: "Museum", transcript: [
      { role: "user", content: "Inventory?" }, { role: "assistant", content: "Register open." }] });
    await lab(page, `/copilot-lab?investigation=${INV}`, saved);
    await page.route("**/copilot/chat", route => route.fulfill({ contentType: "text/event-stream", body: sse([
      { type: "tool", id: "A", name: "web_search", status: "ok", provenance: simulated("Register", state) },
      { type: "text", delta: "The register is incomplete." }, { type: "done", metrics: fixtureMetrics },
    ]) }));
    const writes: unknown[] = [];
    await page.route("**/copilot/investigations/" + INV, route => {
      if (route.request().method() !== "PUT") return route.fallback();
      writes.push(route.request().postDataJSON().evidence[0].state);
      return route.fulfill({ status: 422, json: { detail: state === "ok"
        ? [{ type: "literal_error", loc: ["body", "evidence", 0, "state"], input: "ok" }]
        : ["state", "source_id"].map(key =>
        ({ type: "extra_forbidden", loc: ["body", "evidence", 0, key] })) } });
    });
    await page.getByLabel("Message", { exact: true }).fill("Can I confirm the total?");
    await page.getByRole("button", { name: "Send", exact: true }).click();
    await expect(page.getByRole("alert").filter({ hasText: "cannot save source details" })).toBeVisible();
    await expect(conversation(page)).toContainText("The register is incomplete.");
    expect(writes).toEqual([state]);
  });
}

const originalCount = "Released 2025-04-03. Report M-17. North Museum reported 120 visits in Q1 2025.";
const updateCount = "Released 2025-04-09. North Museum revised M-17 from 120 to 95 visits in Q1 2025.";
const competingCount = "Released 2025-04-13. North Museum reported 91 visits in Q1 2025.";

test("report checks require issuer review, exact scope, a named target and ordered releases", () => {
  const a: Passage = { answer: 1, turn: INV, warning: "", words: "“" + originalCount + "” https://example.org/a",
    pin: { kind: "quoted", line: 0, record_id: INV, revision: 1, state: "unchanged", current_revision: 1 } };
  const b: Passage = { ...a, answer: 2, turn: NEW, words: "“" + updateCount + "” https://example.org/b",
    pin: { ...a.pin, record_id: NEW, kind: "correction" } };
  const assess = (other: Passage) => reportChange(a, other, [a, other], false);
  expect(assess(b).candidate).toBe(true);
  const supersedes = "Published 2025-04-09. This notice supersedes report M-17 (120 visits). North Museum reported 95 visits in Q1 2025.";
  expect(assess({ ...b, words: "“" + supersedes + "”" }).candidate).toBe(true);
  expect(assess({ ...b, words: "“" + supersedes.replace("120 visits", "120 members") + "”" }).candidate).toBe(false);
  expect(reportChange(b, a, [a, b], false).detail).toContain("direction");
  expect(assess({ ...b, pin: a.pin }).candidate).toBe(false);
  expect(reportChange(a, b, [a, b], true).title).toBe("Incomparable");
  for (const [from, to, title] of [
    ["04-09", "04-02", "Release order unresolved"], ["04-09", "04-03", "Release order unresolved"],
    ["04-09", "02-30", "Release order unresolved"], ["Released", "Updated", "Unresolved"],
    ["M-17", "M-18", "Unresolved"], ["120", "121", "Unresolved"],
    ["Q1", "FY", "Incomparable"], ["visits", "unique visitors", "Incomparable"],
    ["visits", "visits per member", "Incomparable"], ["North", "South", "Incomparable"],
    ["revised", "would revise", "Unresolved"], ["2025.”", "2025. Includes online tours.”", "Unresolved"],
    [updateCount, competingCount, "Competing figures"], [updateCount, originalCount, "Matching figures"],
  ]) {
    const result = assess({ ...b, words: b.words.replace(from, to) });
    expect(result.title, to).toContain(title);
    expect(result.candidate).toBe(false);
  }
  expect(assess({ ...b, pin: { ...b.pin, kind: "related" } }).candidate).toBe(false);
  for (const loaded of [[a, b, b], [a], [{ ...a, warning: "partial" }, b],
    [{ ...a, pin: { ...a.pin, state: "changed" as const, current_revision: 2 } }, b]]) {
    expect(reportChange(a, b, loaded, false).candidate).toBe(false);
  }
});

const bulletin = "Published April 9, 2025 — Correction to report M-17: North Museum recorded 95 visits for Q1 2025 instead of 120.";

test("bulletin corrections keep their target, prior value and full measurement basis", () => {
  const a: Passage = { answer: 1, turn: INV, warning: "", words: "“Published April 3, 2025 — Report M-17: North Museum recorded 1,200 visits for Q1 2025.”",
    pin: { kind: "quoted", line: 0, record_id: INV, revision: 1, state: "unchanged", current_revision: 1 } };
  const notice = bulletin.replace("95 visits", "1,095 visits").replace("120.", "1200.");
  const assess = (text: string, original = a) => {
    const b: Passage = { ...a, turn: NEW, words: "“" + text + "” https://example.org/release",
      pin: { ...a.pin, record_id: NEW, kind: "correction" } };
    return reportChange(original, b, [original, b], false);
  };
  expect(assess(notice)).toMatchObject({ candidate: true, dates: "2025-04-03 / 2025-04-09" });
  expect(assess(notice).detail).toContain("1200 to 1095 visits");
  expect(assess(notice.replace("1,095", "1200.00")).title).toBe("Matching figures");
  for (const [from, to, expected] of [
    ["April 9", "April 2", "Release order"], ["April 9", "February 29", "Release order"],
    ["April 9, 2025", "04/09/2025", "Unresolved"], ["Published", "Updated", "Unresolved"],
    ["M-17", "M-71", "Unresolved"], ["1200.", "1,201.", "Unresolved"],
    ["1,095", "10,95", "Unresolved"], ["North Museum", "North Museum Trust", "Incomparable"],
    ["visits", "visits per member", "Incomparable"], ["Q1 2025", "Q1 FY 2025", "Incomparable"],
    ["Correction", "Proposed correction", "Unresolved"], ["1200.", "1200. Excludes staff.", "Unresolved"],
    ["instead of 1200", "instead of 1200 unique visitors", "Unresolved"],
    ["visits", "unique visitors", "Incomparable"], ["1200.", "1200%.", "Unresolved"],
  ]) {
    const result = assess(notice.replace(from, to));
    expect(result.title, to).toContain(expected);
    expect(result.candidate, to).toBe(false);
  }
  expect(assess("Published April 12, 2025 — North Museum logged 1,095 visits for Q1 2025.").title).toContain("Competing figures");
  expect(assess(notice, { ...a, warning: "Answer search · partial" }).candidate).toBe(false);
});

for (const correction of [updateCount, bulletin]) test(
  correction === bulletin ? "reopen a prose correction with its original wording, target and publication dates" :
  "check new evidence, choose a revision, keep a competing claim and reopen each cited version", async ({ page }, info) => {
  const url = `/copilot-lab?investigation=${INV}`;
  const duplicateKeys: string[] = [];
  page.on("console", msg => { if (msg.text().includes("same key")) duplicateKeys.push(msg.text()); });
  const old = "The museum counted 120 visits.";
  const revised = "I now use 95 visits for Q1.";
  const answers = [originalCount, correction, competingCount].map((text, i) => ({
    role: "assistant", content: `- “${text}” https://example.org/museum/${i}`,
    metrics: { turn_id: [INV, NEW, "33333333-3333-4333-8333-333333333333"][i] },
    claims: [{ record_id: ["11111111-1111-4111-8111-111111111111", NEW, "22222222-2222-4222-8222-222222222222"][i],
      kind: i === 1 ? "correction" : "quoted", state: "unchanged", line: 0, revision: i + 1, current_revision: i + 1 }],
  }));
  const transcript = [{ role: "user", content: "Museum count?" }, answers[0]];
  const evidence = [{ message: 1, tool: "get_saved_research", state: "ok" }];
  const seen = await lab(page, url, record({ symbol: "QMUS", transcript, evidence }));
  const view = page.getByRole("dialog", { name: "Compare saved passages" });
  await conversation(page).getByText("Compare saved passages").click();
  await view.getByRole("checkbox").check();
  await view.getByText("Review", { exact: true }).click();
  await view.getByLabel("My working claim").fill(old);
  await view.getByLabel("What would change my mind?").fill("A final correction.");
  await view.getByText("Save in browser").click();
  await expect(view.getByLabel("Saved version")).toHaveValue("0");
  await expect(view.getByText(/Check new evidence/)).toHaveCount(0);
  for (const answer of answers.slice(1)) {
    transcript.push({ role: "user", content: "Another report?" }, answer);
    evidence.push({ message: transcript.length - 1, tool: "get_saved_research", state: "ok" });
  }
  await page.reload();
  await conversation(page).getByText("Revisit review · v1").click();
  await view.getByText("Check new evidence · 2").click();
  await expect(view).toContainText("Possible revision");
  await expect(view).toContainText("2025-04-03 / 2025-04-09");
  await expect(view.getByLabel("Keep or edit my claim")).toHaveValue(old);
  const method = view.getByLabel("Definition, denominator and coverage");
  await method.selectOption("Different");
  await expect(view).toContainText("Incomparable");
  await method.selectOption("Same");
  await view.getByRole("checkbox").check();
  await expect(view).toContainText("Explicit revision · checked by you");
  await view.getByLabel("New passage", { exact: true }).selectOption("1");
  await expect(view).toContainText("Competing figures");
  await view.getByLabel("New passage", { exact: true }).selectOption("0");
  await expect(method).toHaveValue("");
  await expect(view.getByRole("checkbox")).toHaveCount(0);
  await method.selectOption("Same");
  await view.getByRole("checkbox").check();
  await view.getByLabel("Keep or edit my claim").fill(revised);
  await expect(view.getByText("Revise claim · save v2")).toBeDisabled();
  await view.getByLabel("Why keep or change it?").fill("Checked final erratum.");
  await view.evaluate(e => e.scrollTop = 0);
  await view.screenshot({ path: info.outputPath("check.png") });
  await view.getByText("Revise claim · save v2").click();
  await expect(view.getByLabel("Saved version")).toHaveValue("1");
  await expect(view).toContainText("Checked final erratum.");
  await view.getByText("Check new evidence · 1").click();
  await view.getByLabel("Saved passage", { exact: true }).selectOption("1");
  await expect(view).toContainText("Competing figures");
  await view.getByLabel("Why keep or change it?").fill("Need a reconciliation.");
  await view.getByText("Keep claim · save v3").click();
  await expect(view.getByLabel("Saved version")).toHaveValue("2");
  await page.setViewportSize({ width: 375, height: 812 });
  await page.reload();
  await conversation(page).getByText("Revisit review · v3").click();
  await expect(view).toContainText("Kept my claim · Need a reconciliation.");
  await expect(view).toContainText(revised);
  await expect(view).toContainText(competingCount);
  expect(await view.evaluate(e => e.scrollWidth <= e.clientWidth)).toBe(true);
  await view.getByLabel("Saved version").selectOption("1");
  await expect(view).toContainText("Explicit revision · checked by you");
  await expect(view).not.toContainText(competingCount);
  const downloading = page.waitForEvent("download");
  await view.getByText("Download v2").click();
  const text = await readFile(await (await downloading).path(), "utf8");
  for (const word of [originalCount, correction, NEW, "revision 2", "Checked final erratum.", revised, "https://example.org/museum/0"]) expect(text).toContain(word);
  expect(text).not.toContain(competingCount);
  await view.getByLabel("Saved version").selectOption("0");
  await expect(view).toContainText(old);
  await expect(view).not.toContainText(correction);
  await expect(view).not.toContainText(revised);
  expect(duplicateKeys).toEqual([]);
  expect([seen.chats, seen.puts, seen.posts]).toEqual([[], [], []]);
});

test("concerns resolve by origin only and as of the viewed version", () => {
  const p: Passage = { answer: 1, turn: INV, warning: "partial", words: "“120”",
    pin: { kind: "quoted", line: 0, record_id: INV, revision: 1, state: "unchanged", current_revision: 1 } };
  const q = { ...p, turn: NEW, words: "“91”" };
  const legacy: Version = { schema: 1, id: "legacy", version: 1, saved: "2026-06-01", claim: "Count", check: "",
    comparisonNote: "Earlier comparison", evidence: [[p, "Same scope"], [q, "Unclear"]] };
  const open: Version = { ...legacy, id: "open", version: 2, reviewEvent: { kind: "check", left: 0, right: 1, track: true, note: "Disputed" } };
  const other: Version = { ...open, id: "other", version: 3 };
  const closure: Version = { ...open, version: 4, id: "close", reviewEvent: { kind: "close", origin: "other", reason: "Duplicate" } };
  const rows = [legacy, open, other, closure];
  expect(concernsAt(rows, 2).items.every(c => !c.closed)).toBe(true);
  const state = concernsAt(rows, 3);
  expect(state.items.map(c => c.closed?.reason)).toEqual([undefined, "Duplicate"]);
  expect(state.legacy).toEqual([1]);
  expect(concernText(state)).toContain("partial");
  expect(concernText(state)).toContain("Concern status not recorded");
  expect(concernsAt([legacy], 0).items).toEqual([]);
});

for (const correctionFirst of [true, false]) test("retain concern through " + (correctionFirst ? "correction then conflict" : "conflict then correction"), async ({ page }, info) => {
  const messages = [originalCount, bulletin, competingCount].flatMap((text, i) => [
    { role: "user", content: "Review the count" },
    { role: "assistant", content: `- “${text}” https://example.org/museum/${i}`, metrics: { turn_id: "turn-" + i },
      claims: [{ record_id: "museum-" + i, kind: i === 1 ? "correction" : "quoted", state: "unchanged", line: 0, revision: 1, current_revision: 1 }] },
  ]);
  const seen = await lab(page, "/copilot-lab?investigation=" + INV, record({ symbol: "QMUS", transcript: messages,
    evidence: [1, 3, 5].map(message => ({ message, tool: "get_saved_research", state: "ok" })) }));
  const view = page.getByRole("dialog", { name: "Compare saved passages" });
  const click = (text: string) => view.getByText(text, { exact: true }).click();
  const version = view.getByLabel("Saved version");
  const notes = ["Verify the 91 count", "M-17 alone changed"];
  await conversation(page).getByText("Compare saved passages").click();
  await view.getByRole("checkbox").first().check();
  await click("Review");
  await view.getByLabel("My working claim").fill("120 visits");
  await click("Save in browser");
  for (const [i, revision] of [correctionFirst, !correctionFirst].entries()) {
    await click("Check new evidence · " + (2 - i));
    if (!i && !revision) await view.getByLabel("New passage").selectOption("1");
    if (i) await expect(view.getByLabel("Saved passage")).toHaveValue("0");
    if (revision) {
      await view.getByLabel("Definition, denominator").selectOption("Same");
      await view.getByRole("checkbox").check();
      await expect(view.getByLabel("Keep or edit")).toHaveValue("120 visits");
      await view.getByLabel("Keep or edit").fill("95 visits");
    } else await expect(view).toContainText("Competing figures");
    await view.getByLabel("Why keep").fill(notes[Number(revision)]);
    await click((revision ? "Revise" : "Keep") + " claim · save v" + (i + 2));
    await expect(version).toHaveValue(String(i + 1));
  }
  await page.reload();
  await conversation(page).getByText("Revisit review · v3").click();
  const origin = correctionFirst ? 3 : 2;
  const first = view.locator("section").filter({ hasText: "Open concern · from v" + origin }).first();
  await expect(first).toContainText(notes[0]);
  await first.locator("summary").click();
  await expect(first).toContainText(originalCount);
  await expect(first).toContainText(competingCount);
  await expect(first).not.toContainText(bulletin);
  const download = async (n: number) => {
    const pending = page.waitForEvent("download");
    await click("Download v" + n);
    return readFile(await (await pending).path(), "utf8");
  };
  const exported = await download(3);
  expect(exported).toContain(notes[0]);
  expect(exported).toContain("Open concern · from v" + origin);
  await click("Compare saved evidence");
  await view.getByLabel("Saved passage").selectOption(correctionFirst ? "1" : "2");
  await view.getByLabel("Compare with").selectOption("1");
  await expect(view).toContainText("Competing figures");
  await view.getByLabel("Why keep").fill("95 versus 91 still open");
  await click("Keep claim · save v4");
  await expect(version).toHaveValue("3");
  await expect(view.getByText(/^Open concern ·/)).toHaveCount(2);
  await first.locator("summary").click();
  const close = first.getByRole("button", { name: /Close only/ });
  await expect(close).toBeDisabled();
  await first.getByLabel("Why close").fill("Original replaced. Keep the separate check.");
  await close.click();
  await expect(version).toHaveValue("4");
  await page.reload();
  await conversation(page).getByText("Revisit review · v5").click();
  await expect(view.getByText(/^Open concern ·/)).toHaveCount(1);
  await expect(view).toContainText("Open concern · from v4");
  await expect(view).toContainText("Closed in v5 · from v" + origin);
  await view.screenshot({ path: info.outputPath("concerns.png") });
  expect(await download(5)).toContain("Closure reason · Original replaced.");
  await version.selectOption("2");
  expect(await download(3)).toBe(exported);
  if (!correctionFirst) {
    await version.selectOption("4");
    await click("Revise latest");
    await click("Edit selection");
    await view.getByRole("checkbox").nth(2).uncheck();
    await click("Review");
    await click("Save new version");
    await expect(version).toHaveValue("5");
    await expect(view).toContainText("Open concern · from v4");
    const downloads: string[] = [];
    page.on("download", d => downloads.push(d.suggestedFilename()));
    let preview = "";
    page.once("dialog", async d => { preview = d.message(); await d.dismiss(); });
    await click("Download v6");
    expect(preview).toContain(competingCount);
    expect(downloads).toEqual([]);
    page.once("dialog", d => d.accept());
    expect(await download(6)).toContain(competingCount);
    expect(downloads).toHaveLength(1);
  }
  expect([seen.chats, seen.puts, seen.posts]).toEqual([[], [], []]);
});

for (const width of [390, 1400]) {
  test("a live reply is visibly provisional and the desk quote note stays last at " + width + "px", async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    const seen = await lab(page, "/copilot-lab?investigation=" + INV, record({ message_count: 0, transcript: [] }));
    const talk = conversation(page);
    await expect(talk).toContainText("NBIS");
    const body = "Verdict: Unclear — Check both readings.\n\nCompare: First | Last\nNeeds: receipt | update\nRisks: late | partial"
      + "\n\nChanges if: a revised reading arrives.";
    const note = "\n\nEvidence note · Check against the desk quote. NBIS last 42.18 at 11:11:59 ET.";
    const done = { type: "done", turn_id: NEW, metrics: fixtureMetrics };
    await page.evaluate(({ start, end }) => {
      const fetch = window.fetch.bind(window);
      window.fetch = (input, init) => {
        if (!String(input instanceof Request ? input.url : input).endsWith("/copilot/chat")) return fetch(input, init);
        window.fetch = fetch;
        return Promise.resolve(new Response(new ReadableStream({ start(controller) {
          const encoder = new TextEncoder();
          controller.enqueue(encoder.encode(start));
          window.addEventListener("finish-answer", () => {
            controller.enqueue(encoder.encode(end));
            controller.close();
          }, { once: true });
        } }), { headers: { "content-type": "text/event-stream" } }));
      };
    }, { start: sse([{ type: "text", delta: body }]), end: sse([{ type: "text", delta: note }, done]) });
    await page.getByLabel("Message", { exact: true }).fill("NBIS price?");
    await page.getByRole("button", { name: "Send", exact: true }).click();
    await expect(talk.getByText("Check both readings.")).toBeVisible();
    const draft = talk.getByText("Draft · Answer may change", { exact: true });
    await expect(draft).toBeInViewport();
    expect(seen.puts).toHaveLength(0);
    await page.evaluate(() => window.dispatchEvent(new Event("finish-answer")));
    await expect.poll(() => seen.puts.length).toBe(1);
    expect(seen.puts[0].transcript).toEqual([expect.objectContaining({ role: "user" }),
      expect.objectContaining({ role: "assistant", content: body + note })]);
    for (const reload of [false, true]) {
      if (reload) await page.reload();
      const correction = talk.getByText(/Check against the desk quote\./);
      await expect(correction).toHaveCount(1);
      await expect(draft).toHaveCount(0);
      const compare = talk.getByTestId("copilot-compare");
      await expect(compare).toBeVisible();
      const changes = talk.getByText(/a revised reading arrives\./);
      await expect(changes).toBeVisible();
      for (const part of [compare, changes]) {
        const box = (await part.boundingBox())!;
        expect((await correction.boundingBox())!.y).toBeGreaterThanOrEqual(box.y + box.height);
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    }
  });
}

test("revisit one condition from my words without publishing a local note", async ({ page }) => {
  const own = "I’ll count M-61 only if the lab signs. What settles it?";
  const note = "Note-canary. I counted shipments as acceptances last time.";
  const pair = (id: string, text: string, n: number) => [
    { role: "user", content: n === 1 ? own : "Looks done, right?" },
    { role: "assistant", content: "Unverified.\n- “" + text + "” https://example.org/" + n,
      metrics: { turn_id: id }, claims: [{ record_id: NEW, revision: n, line: 1, kind: "quoted", state: "unchanged", current_revision: n }] },
  ];
  const original = pair("first", "M-61 shipments are a separate count.", 1);
  const saved = record({ symbol: "MORW", transcript: original, evidence: [{ message: 1, tool: "get_saved_research", state: "ok" }] });
  const seen = await lab(page, "/copilot-lab?investigation=" + INV, saved);
  const review = page.getByRole("dialog", { name: "Compare saved passages" });
  const trigger = conversation(page).getByRole("button", { name: "Save my condition" });
  await expect(trigger).toBeVisible({ timeout: 5000 });
  await trigger.click();
  await expect(review.getByLabel("My working claim")).toHaveValue(own);
  await review.getByLabel("What would change my mind?").fill("Which register covers M-61?");
  await review.getByRole("button", { name: "Save in browser" }).click();
  await review.getByRole("button", { name: "Track a question" }).click();
  const track = page.getByRole("dialog", { name: "Track a question" });
  await track.getByLabel("Follow-up note").fill(note);
  await track.getByText("Track in library").click();
  await expect(track.getByRole("status")).toContainText("Saved in this browser");
  await track.getByRole("button", { name: "Close" }).click();
  await review.getByRole("button", { name: "Close" }).click();
  Object.assign(saved, { revision: 2, transcript: [...original, ...pair("later", "Lab records 92 acceptances for M-61.", 2)],
    evidence: [1, 3].map(message => ({ message, tool: "get_saved_research", state: "ok" })) });
  await page.reload();
  await conversation(page).getByText("Compare with v1").click();
  await expect(review).toContainText("92 acceptances");
  await expect(review).not.toContainText(note);
  await review.getByText("Compare my note").click();
  await expect(review).toContainText(note);
  await review.getByRole("button", { name: "Close" }).click();
  await conversation(page).getByText("Revisit review · v1").click();
  await expect(review.getByLabel("Saved version")).toHaveValue("0");
  await review.getByRole("button", { name: "Track a question" }).click();
  await track.getByText("Stop tracking in library").click();
  await expect(track.getByRole("status")).toContainText("No longer listed");
  await track.getByRole("button", { name: "Close" }).click();
  await review.getByRole("button", { name: "Close" }).click();
  await conversation(page).getByText("Compare with v1").click();
  await review.getByText("Compare my note").click();
  await expect(review).toContainText("No matching tracked note");
  await expect(review).not.toContainText(note);
  expect(seen).toEqual({ chats: [], posts: [], puts: [] });
});

test("a note needs the saved event and version, and comparison never fills a missing revision", () => {
  function passage(n: number, words: string): Passage {
    return { turn: "id-" + n, answer: n, words, warning: "",
      pin: { line: 0, record_id: INV, revision: n, state: "unchanged", current_revision: n, kind: "quoted" } };
  }
  const first = passage(1, "M-61 shipments."),
    middle = passage(2, "M-61 acceptances were counted twice."),
    last = passage(3, "M-61 acceptances were corrected.");
  const own = "Which M-61 deliveries count?";
  const note = "I counted shipments as acceptances.";
  expect(notePair(note, first, last, own)).toEqual(["shipments", "acceptances"]);
  expect(notePair("Delayed shipments", first, last, own)).toBeUndefined();
  expect(notePair("M-16 " + note, first, last, own)).toBeUndefined();
  expect(notePair(note, first, passage(3, "M-16 acceptances. https://example.org/M-61"), own)).toBeUndefined();
  expect(notePair(note, first, { ...last, pin: { ...last.pin, record_id: NEW } }, own)).toBeUndefined();
  expect(notePair(note, first, last, "M-61 versus M-16")).toBeUndefined();
  expect(comparisonContext(first, last, [first, middle, last])).toEqual(middle);
  expect(comparisonContext(first, last, [first, last])).toBeUndefined();
  expect(comparisonContext(first, last, [first, middle, passage(2, "replaced"), last])).toBeUndefined();
});

test("a new answer cannot silently roll a private decision forward after a correction", async ({ page }) => {
  const owner = "I need 95 or more for S-91.";
  const chat = "Is 90 enough for S-91?";
  const first = "S-91 received 96 devices.";
  const corrected = "S-91 actually received 92 devices.";
  const last = "S-91 received 92 devices. No further corrections.";
  const pair = (n: number, excerpt: string) => [
    { role: "user", content: n === 1 ? chat : "Does this still hold?" },
    { role: "assistant", content: (n === 1 ? "Initial count." : "Holds based on the chat threshold.") + "\n- “" + excerpt + "” https://example.org/d/" + n,
      metrics: { turn_id: "answer-" + n }, claims: [{ record_id: NEW, revision: n, line: 1,
        kind: n === 2 ? "correction" : "quoted", state: "unchanged", current_revision: n }] },
  ];
  const saved = record({ symbol: "ELMW", transcript: pair(1, first), evidence: [{ message: 1, tool: "get_saved_research", state: "ok" }] });
  const seen = await lab(page, "/copilot-lab?investigation=" + INV, saved);
  const review = page.getByRole("dialog", { name: "Compare saved passages" });
  const talk = conversation(page);
  await talk.getByText("Save my condition").click();
  await review.getByLabel("My working claim").fill(owner);
  await review.getByRole("button", { name: "Save in browser" }).click();
  await review.getByRole("button", { name: "Close" }).click();
  for (const n of [2, 3]) {
    Object.assign(saved, { revision: n, transcript: [...pair(1, first), ...pair(2, corrected), ...(n === 3 ? pair(3, last) : [])],
      evidence: [1, 3, 5].slice(0, n).map(message => ({ message, tool: "get_saved_research", state: "ok" })) });
    await page.reload();
    await expect(talk.getByText(/Holds based on the chat threshold/).last()).toBeVisible();
    await expect(talk.getByText(/Answers use the chat wording/)).toBeVisible({ timeout: 4000 });
    await expect(talk.getByText(/New evidence to review/)).toBeVisible();
    await talk.getByText("Compare with v1").click();
    await expect(review.getByRole("paragraph").filter({ hasText: owner })).toBeVisible();
    await expect(review.getByLabel("Keep or edit my claim")).toHaveValue(owner);
    await expect(review.getByText(first, { exact: false })).toBeVisible();
    await expect(review.getByText(corrected, { exact: false })).toBeVisible();
    if (n === 3) await expect(review.getByText(last, { exact: false })).toBeVisible();
    await review.getByRole("button", { name: "Close" }).click();
    await expect(talk.getByText(/New evidence to review/)).toBeVisible();
  }
  expect(seen).toEqual({ chats: [], posts: [], puts: [] });
});

test("simulated source flags need local consent, a deliberate read and the exact revision", async ({ page }) => {
  const pin = { record_id: NEW, revision: 1, kind: "quoted", line: 0, state: "unchanged", current_revision: 1 };
  const saved = record({ symbol: "QMUS", transcript: [
    { role: "user", content: "I need 20 objects received for K-21." },
    { role: "assistant", content: "- “K-21 received 17 devices.” https://example.org/a",
      metrics: { turn_id: "museum-1" }, claims: [pin] },
  ], evidence: [{ message: 1, tool: "get_saved_research", state: "ok" }] });
  const seen = await lab(page, "/copilot-lab?investigation=" + INV, saved);
  const review = page.getByRole("dialog", { name: "Compare saved passages" });
  const track = page.getByRole("dialog", { name: "Track a question" });
  const talk = conversation(page);
  await talk.getByText("Save my condition").click();
  await review.getByLabel("What would change my mind?").fill("Did K-21 qualify?");
  await review.getByRole("button", { name: "Save in browser" }).click();
  await review.getByRole("button", { name: "Track a question" }).click();
  await track.getByRole("button", { name: "Track in library" }).click();
  await expect(track.getByRole("status")).toContainText("Saved in this browser");
  await track.getByRole("button", { name: "Close" }).click();
  await review.getByRole("button", { name: "Close" }).click();
  Object.assign(pin, { state: "changed", current_revision: 2, changed_reference: "K-21" });
  let reads = 0;
  await page.route("**/copilot/investigations/" + NEW, route => {
    reads++;
    return route.fulfill({ json: record({ id: NEW, source: "research_job", symbol: "QMUS",
      revision: reads === 1 ? 3 : 2, findings: { summary: reads === 1 ? "WRONG_REVISION" : "K-21 received 14 devices.",
        citations: [{ url: "https://example.org/b", publisher: "Museum", published_at: "2027-06-02T10:00:00Z" }],
        key_findings: [], counterpoints: [] } }) });
  });
  const update = talk.getByRole("button", { name: "Check source update" });
  await page.reload();
  await expect(talk.getByText("Revisit review · v1")).toBeVisible();
  await expect(update).toHaveCount(0);
  await talk.getByText("Revisit review · v1").click();
  await review.getByText("Flag source changes on reopen").click();
  await review.getByRole("button", { name: "Close" }).click();
  await expect(update).toBeVisible();
  await page.reload();
  await expect(update).toBeVisible();
  expect(reads).toBe(0);
  const detail = page.getByRole("dialog", { name: "Cited source update" });
  await update.click();
  await expect(detail).toContainText("Couldn’t confirm this exact revision");
  await expect(detail).not.toContainText("WRONG_REVISION");
  await detail.getByRole("button", { name: "Close" }).click();
  await page.reload();
  await update.click();
  await expect(detail).toContainText("K-21 received 14 devices.");
  await expect(detail).toContainText("K-21 received 17 devices.");
  // A phone can suspend this page before the next dialog close event is delivered.
  const seenOnTap = await detail.getByRole("button", { name: "Close" }).evaluate((el, id) => {
    if (!(el instanceof HTMLButtonElement)) throw Error("Expected a close button");
    el.click();
    return Object.keys(localStorage).some(key => key.endsWith("." + id + ".2") && localStorage.getItem(key) === "seen");
  }, NEW);
  expect(seenOnTap).toBe(true);
  await expect(update).toHaveCount(0);
  await page.reload();
  await expect(talk.getByText(/New documents, wording and timing changes/)).toBeVisible();
  await expect(update).toHaveCount(0);
  // The original 17 is still different, but the next edit keeps the 14
  // already cited in the conversation. Do not re-announce that old change.
  Object.assign(pin, { current_revision: 3 });
  Object.assign(saved, { revision: 2, message_count: 4, transcript: [...saved.transcript,
    { role: "user", content: "What changed?" },
    { role: "assistant", content: "- “K-21 received 14 devices.” https://example.org/b",
      metrics: { turn_id: "museum-2" }, claims: [{ record_id: NEW, revision: 2, kind: "quoted", line: 0,
        state: "changed", current_revision: 3 }] },
  ] });
  await page.reload();
  await expect(talk.getByText(/New documents, wording and timing changes/)).toBeVisible();
  await expect(update).toHaveCount(0);
  expect(reads).toBe(2);
  expect(seen).toEqual({ chats: [], posts: [], puts: [] });
});


test("revoking a simulated detail read ignores the late reply without blocking the next eligible source", async ({ page, context }) => {
  const second = "66666666-6666-4666-8666-666666666666";
  const pins = [NEW, second].map((record_id, line) => ({
    record_id, line, revision: 1, kind: "quoted", state: "unchanged", current_revision: 1,
  }));
  const saved = record({ symbol: "QMUS", transcript: [
    { role: "user", content: "K-21 needs 20 devices." },
    { role: "assistant", content: "- “K-21 received 17 devices.” https://example.org/a\n- “K-21 logged 18 devices.” https://example.org/b",
      metrics: { turn_id: "lab-1" }, claims: pins },
  ], evidence: [{ message: 1, tool: "get_saved_research", state: "ok" }] });
  const url = "/copilot-lab?investigation=" + INV;
  const a = await lab(page, url, saved);
  const talk = conversation(page);
  const review = page.getByRole("dialog", { name: "Compare saved passages" });
  const track = page.getByRole("dialog", { name: "Track a question" });
  await talk.getByText("Save my condition").click();
  await review.getByLabel("What would change my mind?").fill("Did K-21 qualify?");
  await review.getByRole("button", { name: "Save in browser" }).click();
  await review.getByRole("button", { name: "Track a question" }).click();
  await track.getByRole("button", { name: "Track in library" }).click();
  await expect(track.getByRole("status")).toContainText("Saved in this browser");
  await track.getByRole("button", { name: "Close" }).click();
  await review.getByText("Flag source changes on reopen").click();
  await review.getByRole("button", { name: "Close" }).click();
  for (const pin of pins) Object.assign(pin, { state: "changed", current_revision: 2, changed_reference: "K-21" });
  let release!: () => void;
  const waiting = new Promise<void>(resolve => { release = resolve; });
  const reads: string[] = [];
  for (const id of [NEW, second]) {
    await page.route("**/copilot/investigations/" + id, async route => {
      reads.push(id);
      const late = reads.length === 1;
      if (late) await waiting;
      await route.fulfill({ json: record({ id, source: "research_job", symbol: "QMUS", revision: 2,
        findings: { summary: late ? "REVOKED_READ" : id === NEW ? "K-21 received 14 devices." : "K-21 logged 15 devices.",
          citations: [{ url: "https://example.org/c", publisher: "Museum", published_at: "2027-07-23T14:00:00Z" }],
          key_findings: [], counterpoints: [] } }) });
    });
  }
  await page.reload();
  const other = await context.newPage();
  const b = await lab(other, url, saved);
  await conversation(other).getByText("Revisit review · v1").click();
  const update = talk.getByRole("button", { name: "Check source update" });
  const detail = page.getByRole("dialog", { name: "Cited source update" });
  await update.click();
  await expect.poll(() => reads.length).toBe(1);
  await other.getByText("Stop flagging source changes").click();
  await expect(detail).not.toBeVisible();
  await expect(update).toHaveCount(0);
  const response = page.waitForResponse(res => res.url().endsWith("/" + NEW));
  release();
  await (await response).finished();
  await other.getByText("Flag source changes on reopen").click();
  await update.click();
  await expect(detail).toContainText("K-21 received 14 devices.");
  await expect(detail).not.toContainText("REVOKED_READ");
  await page.keyboard.press("Escape");
  await expect(update).toHaveCount(0);
  await page.reload();
  await update.click();
  await expect(detail).toContainText("K-21 logged 15 devices.");
  await detail.getByRole("button", { name: "Close" }).click();
  await page.reload();
  await expect(talk.getByText(/New documents, wording and timing changes/)).toBeVisible();
  await expect(update).toHaveCount(0);
  expect(reads).toEqual([NEW, NEW, second]);
  for (const seen of [a, b]) expect(seen).toEqual({ chats: [], posts: [], puts: [] });
  await other.close();
});


test("a downloaded version retains an omitted-correction warning but excludes prose and unselected evidence", async ({ page }) => {
  const notice = "Possible correction omitted from the answer. Check the cited passage.";
  const bad = "Holds. The count was 96.";
  const recordText = "Signed K-21 correction to 92 devices.";
  const link = "https://example.org/r2";
  const answer = [bad, "", "Evidence note · 3 of 4 records matched. " + notice + " Interpretation unverified.",
    "", "- “" + recordText + "” " + link, "- “OTHER_REPORT_CANARY” https://example.org/other"];
  const saved = record({ symbol: "QMUS", transcript: [
    { role: "user", content: "Does K-21 have at least 95?" },
    { role: "assistant", content: answer.join("\n"), metrics: { turn_id: "lab-denial" },
      claims: [{ kind: "related", state: "unchanged", revision: 2, current_revision: 2, record_id: NEW, line: 4,
        timing: { published: "2027-07-01T09:00:00Z", available: "2027-07-01T09:00:30Z", checked: "2027-07-01T09:01:00Z" } }] },
  ], evidence: [{ message: 1, tool: "get_saved_research", state: "ok" }] });
  const seen = await lab(page, "/copilot-lab?investigation=" + INV, saved);
  const talk = conversation(page);
  const review = page.getByRole("dialog", { name: "Compare saved passages" });
  await expect(talk.getByText(bad, { exact: true })).toBeVisible();
  await talk.getByText("Save my condition").click();
  await review.getByRole("button", { name: "Save in browser" }).click();
  await expect(review.getByRole("button", { name: "Download v1" })).toBeVisible();
  await review.getByRole("button", { name: "Close" }).click();
  await page.reload();
  await talk.getByText("Revisit review · v1").click();
  const savedFile = page.waitForEvent("download");
  await review.getByRole("button", { name: "Download v1" }).click();
  const exported = await readFile(await (await savedFile).path(), "utf8");
  for (const text of [recordText, link, "Related only", "2027-07-01T09:00:00Z", notice]) expect(exported).toContain(text);
  for (const text of [bad, "OTHER_REPORT_CANARY", "https://example.org/other", "No warning shown"]) expect(exported).not.toContain(text);
  await expect(review).toContainText(notice);
  expect(seen).toEqual({ chats: [], posts: [], puts: [] });
});

// Keep the selected current passage separate from any failed check of the old investigation.
for (const [name, prior, note, expected] of [
  ["partial", "partial", "The prior investigation could not be fully checked.", "The prior investigation could not be fully checked."],
  ["failed", "unavailable", "A saved lookup was unavailable.", "A saved lookup was unavailable."],
  ["stale without a text warning", "stale", "", "Prior investigation · stale"],
  ["limited without a prior receipt", null, "Saved search hit the tool limit.", "Saved search hit the tool limit."],
  ["complete", "ok", "", "Observed · No warning shown"],
] as const) test(`a selected passage keeps the earlier lookup status after restart and download · ${name}`, async ({ page }) => {
  const text = "The lab signed for this shipment.";
  const url = "https://example.org/receipt";
  const answer = ["WRITER_CANARY", "", "Evidence note · " + note + " NOTE_CANARY", "", "- “" + text + "” " + url];
  const saved = record({ symbol: "QMUS", transcript: [
    { role: "user", content: "Was this shipment received?" },
    { role: "assistant", content: answer.join("\n"), metrics: { turn_id: "current" },
      claims: [{ kind: "quoted", state: "unchanged", revision: 2, current_revision: 2, record_id: NEW, line: 4 }] },
  ], evidence: [
    { message: 1, tool: "get_saved_research", state: "ok" },
    ...(prior ? [{ message: 1, tool: "get_investigation_changes", state: prior }] : []),
  ] });
  const seen = await lab(page, "/copilot-lab?investigation=" + INV, saved);
  const talk = conversation(page);
  const review = page.getByRole("dialog", { name: "Compare saved passages" });
  await talk.getByText("Save my condition").click();
  await review.getByRole("button", { name: "Save in browser" }).click();
  await expect(review.getByRole("button", { name: "Download v1" })).toBeVisible();
  await review.getByRole("button", { name: "Close" }).click();
  await page.reload();
  await talk.getByText("Revisit review · v1").click();
  const file = page.waitForEvent("download");
  await review.getByRole("button", { name: "Download v1" }).click();
  const content = await readFile(await (await file).path(), "utf8");
  for (const value of [text, url, expected]) expect(content).toContain(value);
  for (const canary of ["WRITER_CANARY", "NOTE_CANARY"]) expect(content).not.toContain(canary);
  if (prior !== "ok") {
    expect(content).not.toContain("No warning shown");
    await expect(review).toContainText(expected);
  } else {
    expect(content).not.toContain("Prior investigation ·");
    expect(content).not.toContain("Answer warning ·");
  }
  expect(seen).toEqual({ chats: [], posts: [], puts: [] });
});
