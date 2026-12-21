import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import path from "node:path";
import { expect, test } from "@playwright/test";

const API = `http://127.0.0.1:${Number(process.env.E2E_BACKEND_PORT || 8099)}`;
const BACKEND_DIR = path.resolve(__dirname, "..", "..", "backend");
const E2E_DB = path.join(BACKEND_DIR, "data", "e2e_seed.db");
const python = existsSync(path.join(BACKEND_DIR, ".venv", "bin", "python"))
  ? path.join(BACKEND_DIR, ".venv", "bin", "python")
  : "python3";

function seedNoProviderRun(day: string, withFacts = false) {
  const runId = crypto.randomUUID();
  const oppId = crypto.randomUUID();
  const contextId = crypto.randomUUID();
  const jobId = crypto.randomUUID();
  const script = `
import json, sqlite3, sys
from datetime import datetime, timedelta, timezone
run_id, opp_id, context_id, job_id, day, with_facts = sys.argv[2:]
with_facts = with_facts == "1"
now = datetime.now(timezone.utc).replace(tzinfo=None)
stamp = now.isoformat(sep=" ")
captured = now.replace(tzinfo=timezone.utc).isoformat()
db = sqlite3.connect(sys.argv[1])
db.execute("PRAGMA foreign_keys=ON")
db.execute("insert into job_run (id, job_type, status, params_json, total, done, enriched, created_at, updated_at) values (?,?,?,?,?,?,?,?,?)", (job_id, "practice_prepare", "failed", "{}", 1, 0, 0, stamp, stamp))
db.execute("insert into practice_run (id, session_key, day, revision, parent_id, job_id, mode, comparison, status, result, late, deadline, created_at, finished_at, policy_version, policy_hash, calendar_json, brief_json, timings_json, error) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (run_id, "e2e-a3-" + run_id, day, 0, None, job_id, "manual", "independent", "failed", "failed", 0, (now + timedelta(hours=2)).isoformat(sep=" "), stamp, (now + timedelta(seconds=1)).isoformat(sep=" "), "practice-long-15m-v1", "fixture-policy-hash", json.dumps({"status":"open" if with_facts else "unavailable"}), json.dumps([{ "title":"MARKET TAPE", "text":"Unavailable: provider credentials are disabled in this fixture.", "sources":[] }, { "title":"IMPORTANT NEWS", "text":"Unavailable.", "sources":[] }, { "title":"SETUP BOARD", "text":"Provider unavailable; frozen context retained for a reasoned SKIP.", "sources":[] }]), "{}", "Provider unavailable; no agent call was attempted"))
packet = {"symbol":"SPY", "data_source":"unavailable", "missing":["Provider unavailable"], "recent_minute_bars":[]}
facts = []
if with_facts:
    for index, minutes, bar in ((0, 10, {"o":100.0,"h":101.0,"l":99.0,"c":100.5}), (1, 5, {"o":100.5,"h":103.0,"l":100.2,"c":102.0})):
        formed = (now - timedelta(minutes=minutes)).replace(tzinfo=timezone.utc).isoformat()
        for field, value in bar.items():
            facts.append({"name":f"minute:{index}:{field}","source_path":f"recent_minute_bars.{index}.{field}","value":value,"currency":"USD","unit":"USD/share","source":"alpaca_sip","formed_at":formed,"observed_at":captured,"symbol":"SPY","split_basis":"raw"})
evidence = {"context_version":1,"context_state":"ready" if with_facts else "unavailable","symbol":"SPY","provider":"alpaca_sip" if with_facts else "unavailable","captured_at":captured,"packet":packet,"price_facts":facts}
db.execute("insert into decision_context (id, operation_id, symbol, captured_at, provider, data_json, context_sha256) values (?,?,?,?,?,?,?)", (context_id, "e2e-a3-context-" + run_id, "SPY", stamp, "unavailable", json.dumps(evidence, separators=(",",":")), "fixture-context-hash"))
benchmark = {"version":"underlying-open-close-v1", "status":"unavailable", "reason":"Provider unavailable in fixture"}
db.execute("insert into practice_opportunity (id, run_id, symbol, context_id, revealed_at, benchmark_json, feedback_json) values (?,?,?,?,?,?,?)", (opp_id, run_id, "SPY", context_id, None, json.dumps(benchmark), json.dumps({"rating":"unrated","phone_received":None})))
db.commit()
db.close()
`;
  execFileSync(python, ["-c", script, E2E_DB, runId.replace(/-/g, ""), oppId.replace(/-/g, ""), contextId.replace(/-/g, ""), jobId.replace(/-/g, ""), day, withFacts ? "1" : "0"], { cwd: BACKEND_DIR });
  return { runId, oppId };
}

test.afterEach(() => {
  const cleanup = `
import sqlite3,sys,uuid
db=sqlite3.connect(sys.argv[1])
db.execute("PRAGMA foreign_keys=OFF")
ids=[r[0] for r in db.execute("select id from practice_run where session_key like 'e2e-a3-%'")]
for run_id in ids:
  opps=[r[0] for r in db.execute("select id from practice_opportunity where run_id=?", (run_id,))]
  for opp_id in opps:
    db.execute("delete from decision_record where opportunity_id=?", ("a3:" + str(uuid.UUID(hex=opp_id)),))
  db.execute("delete from decision_context where operation_id=?", ("e2e-a3-context-" + run_id,))
  db.execute("delete from practice_opportunity where run_id=?", (run_id,))
  job_id=db.execute("select job_id from practice_run where id=?", (run_id,)).fetchone()[0]
  db.execute("delete from practice_run where id=?", (run_id,))
  db.execute("delete from job_run where id=?", (job_id,))
db.commit()
`;
  execFileSync(python, ["-c", cleanup, E2E_DB], { cwd: BACKEND_DIR });
});

test("manual no-provider choice persists, reveal refuses without agent output, and routine fits phone width", async ({ page, request }) => {
  const day = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
  const fixture = seedNoProviderRun(day);

  const response = await request.get(`${API}/practice/runs/${fixture.runId}`);
  expect(response.ok()).toBeTruthy();
  expect(await response.json()).toMatchObject({ id: fixture.runId, agent: { status: "disabled" }, comparison: "independent" });

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/practice");
  const routine = page.getByTestId("practice-routine");
  await expect(routine).toBeVisible();
  await expect(routine).toContainText("Provider unavailable");
  await expect(routine).toContainText("Agent disabled");
  const opportunity = routine.getByTestId("practice-opportunity");
  await expect(opportunity).toContainText("SPY");
  await opportunity.getByText("Skip", { exact: true }).click();
  await opportunity.getByLabel("Reason").fill("No verified market facts are available; preserve the decision as SKIP.");
  await opportunity.getByRole("button", { name: "Save choice (final)" }).click();
  await expect(opportunity).toContainText("Your choice: SKIP");
  await expect(opportunity).toContainText("No verified market facts are available");

  const denied = await request.post(`${API}/practice/opportunities/${fixture.oppId}/reveal`, { data: {} });
  expect(denied.status()).toBe(409);
  expect((await denied.json()).detail).toContain("both durably committed choices");

  await page.reload();
  const reopened = page.getByTestId("practice-routine").getByTestId("practice-opportunity");
  await expect(reopened).toContainText("Your choice: SKIP");
  await expect(reopened).toContainText("No verified market facts are available");
  await expect(reopened).toContainText("unavailable");
  await expect(reopened.getByText("Agent choice: Unavailable")).toHaveCount(0);

  const widths = await page.evaluate(() => ({
    viewport: window.innerWidth,
    scrollWidth: document.documentElement.scrollWidth,
    routine: document.querySelector('[data-testid="practice-routine"]')?.getBoundingClientRect().right ?? Infinity,
  }));
  expect(widths.routine).toBeLessThanOrEqual(widths.viewport + 1);
  expect(widths.scrollWidth).toBeLessThanOrEqual(widths.viewport + 1);
});

test("TAKE is answered with plain fields from saved prices, not JSON, and the server's plan check accepts it", async ({ page, request }) => {
  const day = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
  const fixture = seedNoProviderRun(day, true);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/practice?practice_run=${fixture.runId}`);
  const routine = page.getByTestId("practice-routine");
  await expect(routine).toContainText("choose Take, Wait or Skip on 1 setup");
  await expect(routine).toContainText("0 of 1 answered");
  const opp = routine.getByTestId("practice-opportunity");
  await expect(opp).not.toContainText("JSON");
  await opp.getByText("Take", { exact: true }).click();
  await opp.getByLabel("Reason").fill("Holding above the opening range");
  await opp.getByLabel("Trigger (15-min close above)").selectOption("minute:0:h");
  await opp.getByLabel("Stop").selectOption("minute:0:l");
  await opp.getByLabel("Target").selectOption("minute:1:h");
  await expect(opp.getByLabel("Enter only between")).toHaveValue("101");
  await opp.getByLabel("and", { exact: true }).fill("102");
  const tomorrow = new Date(Date.now() + 86_400_000);
  const local = new Date(tomorrow.getTime() - tomorrow.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
  await opp.getByLabel("Plan expires").fill(local);
  await expect(opp).toContainText("Risk 2.00 per share · reward 2.00 · about 1.0R");
  await page.screenshot({ path: test.info().outputPath("practice-take-fields-phone.png"), animations: "disabled", fullPage: true });
  await opp.getByRole("button", { name: "Save choice (final)" }).click();
  await expect(opp).toContainText("Your choice: TAKE");
  await expect(opp).toContainText("Trigger 101 · Stop 99 · Target 103");
  await expect(routine).toContainText("All 1 setup answered");
  const saved = (await (await request.get(`${API}/practice/runs/${fixture.runId}`)).json()).opportunities[0].human;
  expect(saved.plan).toMatchObject({ instrument: "stock", direction: "long", trigger_level: 101, stop: 99, target: 103, trigger_fact: "minute:0:h", entry_guard: { min: 101, max: 102 }, max_holding_sessions: 2, freshness_limit_seconds: 3600, cost_model: { version: "p0-cost-v1" } });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});

test("independent comparison hides a committed agent choice until human commit and explicit reveal", async ({ page, request }) => {
  const day = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
  const fixture = seedNoProviderRun(day);
  const script = `
import sys,uuid
from sqlmodel import Session
from app.database import engine
from app.engine import practice
from app.models import PracticeOpportunity
with Session(engine) as db:
    opp=db.get(PracticeOpportunity,uuid.UUID(sys.argv[1]))
    practice.choose(db,opp,{"decision":"wait","rationale":"Agent WAIT verdict withheld until reveal","wait_condition":"Price facts remain unavailable","wait_expiry":"2030-01-01T21:00:00Z"},actor="agent:a3")
`;
  execFileSync(python, ["-c", script, fixture.oppId], { cwd: BACKEND_DIR, env: { ...process.env, DATABASE_URL: `sqlite:///${E2E_DB}`, MIGRATION_DATABASE_URL: `sqlite:///${E2E_DB}`, PRACTICE_AGENT_ENABLED: "false" } });
  await page.goto(`/?practice_run=${fixture.runId}`);
  const routine = page.getByTestId("practice-routine");
  const opp = routine.getByTestId("practice-opportunity");
  await expect(routine).not.toContainText("Agent WAIT verdict");
  const before = await request.get(`${API}/practice/runs/${fixture.runId}`);
  expect((await before.json()).opportunities[0].agent).toBeNull();
  await routine.getByLabel("Review records").selectOption("wait");
  await expect(routine.getByTestId("practice-opportunity")).toHaveCount(0);
  await routine.getByLabel("Review records").selectOption("all");
  await opp.getByText("Skip", { exact: true }).click();
  await opp.getByLabel("Reason").fill("Human fixture committed without agent result");
  await opp.getByRole("button", { name: "Save choice (final)" }).click();
  await expect(opp).toContainText("Your choice: SKIP");
  await expect(routine).not.toContainText("Agent WAIT verdict");
  await opp.getByRole("button", { name: "Reveal agent choice" }).click();
  await expect(opp).toContainText("Agent choice: WAIT");
  await expect(opp).toContainText("Agent WAIT verdict withheld until reveal");
  await routine.getByLabel("Review records").selectOption("wait");
  await expect(routine.getByTestId("practice-opportunity")).toContainText("Your choice: SKIP");
  await expect(routine.getByTestId("practice-opportunity")).toContainText("Agent choice: WAIT");
  await page.reload();
  const reopened = page.getByTestId("practice-routine");
  await expect(reopened).toContainText("Agent choice: WAIT");
  await expect(reopened).toContainText("Your choice: SKIP");
  await reopened.getByLabel("Review records").selectOption("wait");
  await expect(reopened.getByTestId("practice-opportunity")).toContainText("Agent choice: WAIT");
  await expect(reopened.getByTestId("practice-opportunity")).toContainText("Your choice: SKIP");
  await expect(reopened.getByRole("button", { name: "Save choice (final)" })).toHaveCount(0);
});

for (const stage of ["list", "detail"] as const) for (const failure of [false, true]) test(`an initial historical ${stage} ${failure ? "failure" : "held response"} survives Reload`, async ({ page, request }) => {
  const width = stage === "list" ? 1440 : 390;
  await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
  const today = new Date();
  const format = (date: Date) => new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" }).format(date);
  const historical = new Date(today);
  historical.setDate(historical.getDate() - 1);
  const archived = seedNoProviderRun(format(historical));
  const current = seedNoProviderRun(format(today));
  const list = await (await request.get(`${API}/practice/runs?day=${format(today)}`)).json();
  const detail = await (await request.get(`${API}/practice/runs/${archived.runId}`)).json();
  let calls = 0;
  let release: () => void = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const url = stage === "list" ? "**/api/backend/practice/runs?**" : `**/api/backend/practice/runs/${archived.runId}`;
  await page.route(url, async (route) => {
    const call = ++calls;
    if (call === 1) {
      if (failure) return route.fulfill({ status: 503, json: { detail: "Temporary initial read failure" } });
      await held;
      return route.fulfill({ status: 503, json: { detail: "Stale initial read failure" } });
    }
    await route.fulfill({ json: stage === "list" ? list : detail });
  });
  await page.goto(`/?practice_run=${archived.runId}`);
  const routine = page.getByTestId("practice-routine");
  await expect.poll(() => calls).toBe(1);
  if (failure) await expect(routine).toContainText("Temporary initial read failure");
  await routine.getByRole("button", { name: "Reload run" }).click();
  await expect(routine.getByTestId("practice-opportunity")).toContainText(archived.oppId);
  // Reloading the accepted historical selection never chooses the day-list's first row.
  await routine.getByRole("button", { name: "Reload run" }).click();
  await expect(routine.getByTestId("practice-opportunity")).toContainText(archived.oppId);
  await expect(routine.getByLabel("Saved run")).toHaveValue(archived.runId);
  // A later explicit selection wins even though the entry URL still names the archive.
  await routine.getByLabel("Saved run").selectOption(current.runId);
  await expect(routine.getByTestId("practice-opportunity")).toContainText(current.oppId);
  if (!failure) {
    const stale = page.waitForResponse(url);
    release();
    await stale;
    await expect(routine.getByTestId("practice-opportunity")).toContainText(current.oppId);
    await expect(routine).not.toContainText("Stale initial read failure");
  }
  await routine.getByRole("button", { name: "Reload run" }).click();
  await expect(routine.getByTestId("practice-opportunity")).toContainText(current.oppId);
});

for (const operation of ["Reload", "Prepare"] as const) test(`${operation} failure settles a superseded selection and preserves its original timer`, async ({ page, request }) => {
  const width = operation === "Reload" ? 1440 : 390;
  await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
  const day = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
  const original = seedNoProviderRun(day);
  const other = seedNoProviderRun(day);
  await page.goto(`/?practice_run=${original.runId}`);
  const routine = page.getByTestId("practice-routine");
  await expect(routine.getByTestId("practice-opportunity")).toContainText(original.oppId);
  await routine.getByRole("button", { name: "Start morning timing" }).click();
  const otherBody = await (await request.get(`${API}/practice/runs/${other.runId}`)).json();
  let asked = 0, writes = 0;
  let release: () => void = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route(`**/api/backend/practice/runs/${other.runId}`, async (route) => { asked++; await held; await route.fulfill({ json: otherBody }); });
  await page.route("**/api/backend/practice/runs/*/timing", (route) => { writes++; return route.continue(); });
  await routine.getByLabel("Saved run").selectOption(other.runId);
  await expect.poll(() => asked).toBe(1);
  await expect(routine.getByTestId("practice-opportunity")).toHaveCount(0);
  const failureUrl = operation === "Reload" ? "**/api/backend/practice/runs?**" : "**/api/backend/practice/prepare";
  await page.route(failureUrl, (route) => route.fulfill({ status: 503, json: { detail: `Temporary ${operation} failure` } }));
  await routine.getByRole("button", { name: operation === "Reload" ? "Reload run" : "Prepare today" }).click();
  await expect(routine).toContainText(`Temporary ${operation} failure`);
  await page.screenshot({ path: test.info().outputPath(`practice-${operation.toLowerCase()}-failed-${width === 390 ? "phone" : "desktop"}.png`), animations: "disabled" });
  await expect(routine).not.toContainText("Loading selected run…");
  await expect(routine.getByLabel("Saved run")).toHaveValue(original.runId);
  await expect(routine.getByTestId("practice-opportunity")).toContainText(original.oppId);
  const stale = page.waitForResponse(`**/api/backend/practice/runs/${other.runId}`);
  release();
  await stale;
  await expect(routine.getByTestId("practice-opportunity")).toContainText(original.oppId);
  expect(writes).toBe(0);
  await page.unroute(failureUrl);
  await routine.getByRole("button", { name: "Save morning time" }).click();
  await expect(routine.getByRole("button", { name: "Save morning time" })).toHaveCount(0);
  expect(writes).toBe(1);
  expect((await (await request.get(`${API}/practice/runs/${original.runId}`)).json()).timings.morning.seconds).toBeGreaterThan(0);
  expect((await (await request.get(`${API}/practice/runs/${other.runId}`)).json()).timings).toEqual({});
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
});

for (const width of [1440, 390]) test(`pending run selection and delayed reload preserve the timer origin at ${width}px`, async ({ page, request }) => {
  await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
  const day = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
  const original = seedNoProviderRun(day);
  const other = seedNoProviderRun(day);
  await page.goto(`/?practice_run=${original.runId}`);
  const routine = page.getByTestId("practice-routine");
  await expect(routine.getByTestId("practice-opportunity")).toContainText(original.oppId);
  await routine.getByRole("button", { name: "Start morning timing" }).click();
  await page.screenshot({ path: test.info().outputPath(`practice-timer-ready-${width === 390 ? "phone" : "desktop"}.png`), animations: "disabled" });
  let releaseOld: () => void = () => {};
  const oldGate = new Promise<void>((resolve) => { releaseOld = resolve; });
  let releaseOther: () => void = () => {};
  const otherGate = new Promise<void>((resolve) => { releaseOther = resolve; });
  let oldAsked = 0, otherAsked = 0, writes = 0;
  let oldReadGate = oldGate;
  const oldBody = await (await request.get(`${API}/practice/runs/${original.runId}`)).json();
  const otherBody = await (await request.get(`${API}/practice/runs/${other.runId}`)).json();
  await page.route(`**/api/backend/practice/runs/${original.runId}`, async (route) => {
    oldAsked++;
    await oldReadGate;
    await route.fulfill({ json: oldBody });
  });
  await page.route(`**/api/backend/practice/runs/${other.runId}`, async (route) => {
    otherAsked++;
    await otherGate;
    await route.fulfill({ json: otherBody });
  });
  await page.route("**/api/backend/practice/runs/*/timing", (route) => { writes++; return route.continue(); });
  await routine.getByRole("button", { name: "Reload run" }).click();
  await expect.poll(() => oldAsked).toBeGreaterThan(0);
  await routine.getByLabel("Saved run").selectOption(other.runId);
  await expect.poll(() => otherAsked).toBe(1);
  await expect(routine.getByLabel("Saved run")).toHaveValue(other.runId);
  await expect(routine.getByTestId("practice-opportunity")).toHaveCount(0);
  await expect(routine.getByRole("button", { name: "Start morning timing" })).toBeDisabled();
  await expect(routine.getByRole("button", { name: "Save choice (final)" })).toHaveCount(0);
  await routine.getByRole("button", { name: "Save morning time" }).click();
  await page.screenshot({ path: test.info().outputPath(`practice-selection-pending-${width === 390 ? "phone" : "desktop"}.png`), animations: "disabled" });
  await expect(routine).toContainText("Select the run where this timer began");
  expect(writes).toBe(0);
  releaseOther();
  await expect(routine.getByTestId("practice-opportunity")).toContainText(other.oppId);
  const oldReply = page.waitForResponse(`**/api/backend/practice/runs/${original.runId}`);
  releaseOld();
  await oldReply;
  await expect(routine.getByLabel("Saved run")).toHaveValue(other.runId);
  await expect(routine.getByTestId("practice-opportunity")).toContainText(other.oppId);
  await routine.getByRole("button", { name: "Save morning time" }).click();
  await expect(routine).toContainText("Select the run where this timer began");
  expect(writes).toBe(0);
  expect((await (await request.get(`${API}/practice/runs/${other.runId}`)).json()).timings).toEqual({});
  await routine.getByLabel("Saved run").selectOption(original.runId);
  await expect(routine.getByTestId("practice-opportunity")).toContainText(original.oppId);
  let releaseSaved: () => void = () => {};
  const savedGate = new Promise<void>((resolve) => { releaseSaved = resolve; });
  let committed = false;
  await page.route(`**/api/backend/practice/runs/${original.runId}/timing`, async (route) => {
    writes++;
    const response = await route.fetch(); // Actual fixture write committed, receipt held.
    committed = true;
    await savedGate;
    await route.fulfill({ response });
  });
  let releaseStale: () => void = () => {};
  oldReadGate = new Promise<void>((resolve) => { releaseStale = resolve; });
  await routine.getByRole("button", { name: "Save morning time" }).click();
  await expect.poll(() => committed).toBe(true);
  const readsBefore = oldAsked;
  await routine.getByRole("button", { name: "Reload run" }).click();
  await expect.poll(() => oldAsked).toBeGreaterThan(readsBefore);
  releaseSaved();
  await expect(routine.getByRole("button", { name: "Save morning time" })).toHaveCount(0);
  expect(writes).toBe(1);
  const saved = (await (await request.get(`${API}/practice/runs/${original.runId}`)).json()).timings.morning.seconds;
  expect(saved).toBeGreaterThan(0);
  await expect(routine).toContainText(`Timing: morning ${saved}s`);
  const staleReply = page.waitForResponse(`**/api/backend/practice/runs/${original.runId}`);
  releaseStale();
  await staleReply;
  await expect(routine).toContainText(`Timing: morning ${saved}s`);
  await expect(routine.getByLabel("Saved run")).toHaveValue(original.runId);
  await page.screenshot({ path: test.info().outputPath(`practice-timer-saved-${width === 390 ? "phone" : "desktop"}.png`), animations: "disabled" });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
});

test("a slow queued-run refresh completes before polling again", async ({ page, request }) => {
  const day = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
  // Keep timer advances inside the seeded New York session, even at midnight.
  // Install before navigation so the polling interval uses the controlled clock.
  await page.clock.install({ time: new Date(`${day}T16:00:00Z`) });
  const fixture = seedNoProviderRun(day);
  const body = await (await request.get(`${API}/practice/runs/${fixture.runId}`)).json();
  let calls = 0;
  let release: () => void = () => {};
  const gate = new Promise<void>((resolve) => { release = resolve; });
  await page.route(`**/api/backend/practice/runs/${fixture.runId}`, async (route) => {
    calls++;
    if (calls > 1) await gate;
    await route.fulfill({ json: { ...body, status: calls === 1 ? "queued" : "failed" } });
  });
  await page.goto(`/?practice_run=${fixture.runId}`);
  const routine = page.getByTestId("practice-routine");
  await expect(routine.getByTestId("practice-run")).toContainText("QUEUED");
  await page.clock.fastForward(2000);
  await expect.poll(() => calls).toBe(2);
  await expect(routine).toContainText("Loading selected run…");
  await page.clock.fastForward(6000);
  expect(calls).toBe(2);
  release();
  await expect(routine.getByTestId("practice-run")).toContainText("FAILED");
  await expect(routine).not.toContainText("Loading selected run…");
  await page.clock.fastForward(6000);
  expect(calls).toBe(2);
});

test("attention timing stays with its original run and a failed save preserves the timer", async ({ page, request }) => {
  const day = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
  const original = seedNoProviderRun(day);
  const other = seedNoProviderRun(day);
  await page.goto(`/?practice_run=${original.runId}`);
  const routine = page.getByTestId("practice-routine");
  await expect(routine.getByTestId("practice-run")).toBeVisible();
  await routine.getByRole("button", { name: "Start morning timing" }).click();
  await routine.getByLabel("Saved run").selectOption(other.runId);
  await expect(routine.getByTestId("practice-opportunity")).toContainText(other.oppId);
  await routine.getByRole("button", { name: "Save morning time" }).click();
  await expect(routine).toContainText("Select the run where this timer began");
  const untouched = await request.get(`${API}/practice/runs/${other.runId}`);
  expect((await untouched.json()).timings).toEqual({});
  await routine.getByLabel("Saved run").selectOption(original.runId);
  await expect(routine.getByTestId("practice-opportunity")).toContainText(original.oppId);
  let attempts = 0;
  await page.route(`**/api/backend/practice/runs/${original.runId}/timing`, async (route) => {
    attempts++;
    if (attempts === 1) await route.fulfill({ status: 503, json: { detail: "Temporary timing write failure" } });
    else await route.continue();
  });
  await routine.getByRole("button", { name: "Save morning time" }).click();
  await expect(routine).toContainText("Temporary timing write failure");
  await expect(routine.getByRole("button", { name: "Save morning time" })).toBeVisible();
  await routine.getByRole("button", { name: "Save morning time" }).click();
  await expect(routine.getByRole("button", { name: "Save morning time" })).toHaveCount(0);
  const recorded = await request.get(`${API}/practice/runs/${original.runId}`);
  expect((await recorded.json()).timings.morning.seconds).toBeGreaterThan(0);
});

test("an explicit historical run deep-link reopens its frozen choices without overriding a later session", async ({ page, request }) => {
  const historical = new Date();
  historical.setDate(historical.getDate() - 1);
  const day = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" }).format(historical);
  const fixture = seedNoProviderRun(day);
  await page.goto(`/?practice_run=${fixture.runId}`);
  const routine = page.getByTestId("practice-routine");
  await expect(routine.getByTestId("practice-opportunity")).toContainText(fixture.oppId);
  await routine.getByText("Run details", { exact: true }).click();
  await expect(routine.getByRole("button", { name: "Refresh underlying benchmark" })).toBeVisible();
  await expect(routine.getByRole("button", { name: "Prepare assisted revision" })).toHaveCount(0);
  await routine.getByText("Skip", { exact: true }).click();
  await routine.getByLabel("Reason").fill("Historical fixture choice preserves its frozen context");
  await routine.getByRole("button", { name: "Save choice (final)" }).click();
  await expect(routine).toContainText("Your choice: SKIP");
  await page.reload();
  await expect(routine.getByTestId("practice-opportunity")).toContainText(fixture.oppId);
  await expect(routine).toContainText("Your choice: SKIP");
  await expect(routine.getByRole("button", { name: "Prepare assisted revision" })).toHaveCount(0);
  await routine.getByRole("button", { name: "Start morning timing" }).click();
  const next = new Date();
  next.setDate(next.getDate() + 1);
  const nextDay = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" }).format(next);
  const nextFixture = seedNoProviderRun(nextDay);
  let writes = 0;
  await page.route("**/api/backend/practice/runs/*/timing", (route) => { writes++; return route.continue(); });
  // Navigate to an explicitly requested day using the real daily-review route.
  await page.goto(`/daily/${nextDay}`);
  await expect(routine.getByTestId("practice-opportunity")).toContainText(nextFixture.oppId);
  await expect(routine).not.toContainText(fixture.oppId);
  await expect(routine.getByRole("button", { name: "Save morning time" })).toHaveCount(0);
  await expect(routine.getByRole("button", { name: "Prepare assisted revision" })).toHaveCount(0);
  expect(writes).toBe(0);
  expect((await (await request.get(`${API}/practice/runs/${nextFixture.runId}`)).json()).timings).toEqual({});
});

test("historical runs do not offer current-facts assisted revisions", async ({ page }) => {
  const today = new Date();
  today.setDate(today.getDate() - 1);
  const day = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" }).format(today);
  const old = seedNoProviderRun(day);
  await page.goto(`/daily/${day}?practice_run=${old.runId}`);
  const routine = page.getByTestId("practice-routine");
  await expect(routine.getByTestId("practice-run")).toBeVisible();
  await routine.getByText("Run details", { exact: true }).click();
  await expect(routine.getByRole("button", { name: "Refresh underlying benchmark" })).toBeVisible();
  await expect(routine.getByRole("button", { name: "Prepare assisted revision" })).toHaveCount(0);
});
