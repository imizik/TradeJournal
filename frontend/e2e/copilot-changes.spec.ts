import { expect, test, type Page } from "@playwright/test";
import { openDeskThreads } from "./desk-fixtures";

// "What changed?" on a reopened investigation. Every lab route is stubbed in the browser and the turn is a fixed SSE
// stream, so no model runs.
const INV = "44444444-4444-4444-8444-444444444444";
const ON = {
  enabled: true, backend: "fake", evidence: "live", model: "fake-scripted", effort: "medium", fallbacks: false, key_configured: false,
  plan_configured: false, tools: [], capabilities: { copilot_alerts: true },
  limits: { max_rounds: 4, max_tool_calls: 8, tool_timeout_s: 10, turn_timeout_s: 120, turn_budget_usd: 0.25 },
};
const record = {
  id: INV, source: "copilot", title: "NBIS bounce", symbol: "NBIS", status: "open", conclusion: "Lagging its group", revision: 3,
  message_count: 2, has_findings: false, created_at: "2026-10-23T15:00:00Z", updated_at: "2026-10-23T15:20:00Z",
  transcript: [{ role: "user", content: "Is NBIS confirming?" }, { role: "assistant", content: "Not yet: it lags CRWV." }],
  evidence: [{ tool: "get_group_comparison", as_of: "2026-10-23T15:12:00Z", kind: "recorded", message: 1 }], findings: null,
};
// The desk's thread list, with the saved investigation as its one row (copilot-thread-list.spec.ts covers the list).
const DESK = {
  as_of: "2026-10-24T14:00:00Z", quotes_at: null, quote_issue: null, day: { phase: "regular", need_you: 0, streak: null },
  sections: { positions: "ok", plans: "ok", investigations: "ok", radar: "off" },
  threads: [{ key: `investigation:${INV}`, group: "watch", symbol: "NBIS", title: "NBIS bounce", instrument: null, value: null,
    status: { text: "Lagging its group", tone: "muted" }, meter: null, investigation_id: INV, trade_id: null, radar_event_id: null, path: null,
    changed_at: null }],
};
const ANSWER = "Since Oct 23 the 92.46 alert fired at 92.40, and a research result finished. The saved conclusion still holds.";
const TURN = [
  { type: "tool", id: "c1", name: "get_investigation_changes", status: "running" },
  { type: "tool", id: "c1", name: "get_investigation_changes", status: "ok", summary: "1 alerts (1 fired), 1 research jobs", ms: 3,
    provenance: { source: "Saved investigation, its alerts and research jobs (TradeJournal)", kind: "saved", as_of: "2026-10-24T14:00:00Z" } },
  { type: "text", delta: ANSWER },
  { type: "done", metrics: { backend: "fake", evidence: "live", model: "fake-scripted", first_text_ms: 1, total_ms: 2, rounds: 2, tool_calls: [],
    usage: { input_tokens: 0, output_tokens: 0, cache_read_input_tokens: 0, cache_creation_input_tokens: 0 }, cost_usd: 0 } },
].map((event) => `event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`).join("");

async function lab(page: Page, url = "/copilot-lab?view=briefing", saved = record) {
  const chats: { investigation_id?: string; image_ids?: string[]; messages: { role: string; content: string }[] }[] = [];
  await page.route("**/copilot/status", (route) => route.fulfill({ json: ON }));
  await page.route("**/copilot/desk/threads", (route) => route.fulfill({ json: DESK }));
  await page.route("**/copilot/investigations?*", (route) => route.fulfill({ json: { investigations: [record] } }));
  await page.route(`**/copilot/investigations/${INV}`, (route) => route.fulfill({ json: route.request().method() === "PUT" ? { ...saved, revision: 4 } : saved }));
  await page.route("**/copilot/chat", (route) => {
    chats.push(route.request().postDataJSON());
    return route.fulfill({ status: 200, headers: { "content-type": "text/event-stream" }, body: TURN });
  });
  await page.route("**/charts/alerts", (route) => route.fulfill({ json: { alerts: [], phone: true } }));
  await page.route("**/copilot/research-jobs?*", (route) => route.fulfill({ json: { jobs: [], queue_enabled: false, daily_budget_usd: 2, spent_today_usd: 0 } }));
  await page.goto(url);
  await openDeskThreads(page);
  return chats;
}

test("a reopened investigation's What changed since I looked? runs one turn with its id and shows the answer", async ({ page }) => {
  const chats = await lab(page);
  await page.getByRole("navigation", { name: "Thread list" }).getByRole("button", { name: /^NBIS, / }).click();
  await expect(page.getByText("Not yet: it lags CRWV.")).toBeVisible();
  // A conversation with answers keeps its next steps in the thread's ⋯ menu (chips are an empty conversation's only).
  await page.getByRole("button", { name: "Thread actions" }).click();
  const button = page.getByRole("group", { name: "Next steps" }).getByRole("button", { name: "What changed since I looked?" });
  await expect(button).toBeVisible();
  expect(chats).toEqual([]); // opening costs nothing
  await button.click();
  await expect(page.getByText(ANSWER)).toBeVisible();
  expect(chats).toHaveLength(1);
  const sent = chats[0].messages;
  expect(sent.slice(0, 2)).toEqual(record.transcript); // the saved conversation goes with it
  expect(chats[0].investigation_id).toBe(INV);
  expect(sent.at(-1)).toEqual({ role: "user", content: "What changed?" });
  await expect(page.getByRole("region", {name: "Conversation"})).not.toContainText("get_investigation_changes");
  // The answer's one source, folded; opening it names the source and its kind.
  const sources = page.getByTestId("copilot-sources").last();
  await expect(sources.locator("summary")).toHaveText(/^Sources · 1\b/);
  await sources.locator("summary").click();
  await expect(sources.getByText("What changed · saved")).toBeVisible();
});

test("opened from an alert's link, What changed? waits in the message box, unsent", async ({ page }) => {
  const chats = await lab(page, `/copilot-lab?investigation=${INV}`);
  await expect(page.getByText("Not yet: it lags CRWV.")).toBeVisible();
  await expect(page.getByLabel("Message")).toHaveValue("What changed?");
  await page.waitForTimeout(300);
  expect(chats).toEqual([]);
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText(ANSWER)).toBeVisible();
  expect(chats).toHaveLength(1);
  expect(chats[0].investigation_id).toBe(INV);
  expect(chats[0].messages.at(-1)).toEqual({role: "user", content: "What changed?"});
});

test("the screenshot marker survives a legacy alert and a new change check without routing text", async ({ page }) => {
  const legacy = "[shared a screenshot] What changed? Use get_investigation_changes for investigation " + INV
    + ", then compare it with fresh group, peer, news and quote reads, and say whether the saved conclusion still holds.";
  const saved = { ...record, transcript: [{ role: "user", content: legacy }, record.transcript[1]] };
  const image = { id: "a".repeat(32), width: 1, height: 1, bytes: 68 };
  await page.route("**/copilot/images", route => route.fulfill({ status: 201, json: image }));
  const chats = await lab(page, `/copilot-lab?investigation=${INV}`, saved);
  const conversation = page.getByRole("region", { name: "Conversation" });
  await expect(conversation.getByText("[shared a screenshot] What changed?", { exact: true })).toBeVisible();
  await expect(conversation).not.toContainText("get_investigation_changes");
  const png = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==", "base64");
  await page.getByTestId("copilot-image-input").setInputFiles({ name: "sample.png", mimeType: "image/png", buffer: png });
  await expect(page.getByRole("img", { name: "Attached screenshot" })).toBeVisible();
  await expect(page.getByLabel("Message")).toHaveValue("What changed?");
  expect(chats).toEqual([]);
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page.getByText(ANSWER)).toBeVisible();
  expect(chats).toHaveLength(1);
  expect(chats[0].investigation_id).toBe(INV);
  expect(chats[0].image_ids).toEqual([image.id]);
  expect(chats[0].messages.at(-1)).toEqual({ role: "user", content: "[shared a screenshot] What changed?" });
  await expect(conversation).not.toContainText("get_investigation_changes");
});

test("a full 300-character alert keeps its Unicode headline and sends only the visible question for this record", async ({ page }) => {
  // thesis_watch.prepared_question counts Unicode code points. A UTF-16 slice would clip the instruction's last period.
  const start = 'New since my thesis: "';
  const end = '". What changed? Use get_investigation_changes for investigation ' + INV + ' and say whether it still holds.';
  const headline = "📦" + "x".repeat(300 - start.length - end.length - 2) + "…";
  const context = start + headline + end;
  expect(Array.from(context)).toHaveLength(300);
  expect(context).toHaveLength(301);
  const url = "/copilot-lab?investigation=" + INV + "&context=" + encodeURIComponent(context) + "&origin=thesis_watch";
  const chats = await lab(page, url);
  const expected = start + headline + '". What changed? Does it still hold?';
  const editor = page.getByLabel("Message", { exact: true });
  await expect(editor).toHaveValue(expected);
  // A previous build saved the clipped, untouched prefill under the shorter key. An owner edit must always win.
  const originalKey = await page.evaluate(({ id, clipped }) => {
    const prefix = "tradejournal:copilot:draft:";
    return Object.keys(sessionStorage).find(key => {
      if (!key.startsWith(prefix)) return false;
      const [, thread, , entry] = JSON.parse(key.slice(prefix.length));
      return thread === id && entry && JSON.parse(entry).context === clipped;
    });
  }, { id: INV, clipped: context.slice(0, 300) });
  expect(originalKey).toBeTruthy();
  const putDraft = async (text: string, typed: boolean) => {
    await page.evaluate(({ key, text, typed }) => {
      const saved = JSON.parse(sessionStorage.getItem(key)!);
      sessionStorage.setItem(key, JSON.stringify({ ...saved, text, typed }));
    }, { key: originalKey!, text, typed });
    await page.goto(url);
  };
  await putDraft("My own wording.", true);
  await expect(editor).toHaveValue("My own wording.");
  await putDraft(context.slice(0, 300), false);
  await expect(editor).toHaveValue(expected);
  expect(chats).toEqual([]);
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page.getByText(ANSWER)).toBeVisible();
  expect(chats).toHaveLength(1);
  expect(chats[0].investigation_id).toBe(INV);
  expect(chats[0].messages.at(-1)).toEqual({ role: "user", content: expected });
});

test("saved alert links keep the headline and an edited question is sent as written", async ({ page }) => {
  const link = 'New since my thesis: "Revised count". What changed? Use get_investigation_changes for investigation ' + INV + ' and say whether it still holds.';
  const chats = await lab(page, "/copilot-lab?investigation=" + INV + "&context=" + encodeURIComponent(link));
  const editor = page.getByLabel("Message", {exact:true});
  await expect(editor).toHaveValue('New since my thesis: "Revised count". What changed? Does it still hold?');
  expect(chats).toEqual([]);
  await editor.fill("What did the earlier report say?");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page.getByText(ANSWER)).toBeVisible();
  expect(chats).toHaveLength(1);
  expect(chats[0].investigation_id).toBe(INV);
  expect(chats[0].messages.at(-1)).toEqual({role: "user", content: "What did the earlier report say?"});
});
