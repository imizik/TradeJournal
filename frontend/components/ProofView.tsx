"use client";
import Link from "next/link";

import { useEffect, useState } from "react";
import { apiUrl } from "@/lib/api";
import { money } from "@/lib/format";
import { ALERT_FEEDBACK_LABELS } from "@/lib/alertFeedback";
import { DashboardCard, dashboardLink, pnlTone } from "./dashboard/DashboardCard";
import { ExitHabitsView, EXIT_HABIT_VERDICT, EXIT_HABIT_CAVEAT, RESPONSE, type ExitHabitsBody, type LeakBody } from "./dashboard/ExitHabits";
import type { ProvingGround, ProvingGroundRow } from "./copilot/DeskProving";
import { LeakBillWeek, type LeakBillWeekBody } from "./LeakBillWeek";

// The two proofs from the October 22 end goal, read from /analytics/exit-habits and /radar/proof, and a secondary read
// (not a third proof), planned against unplanned trades, from /analytics/plan-proof.
// Every verdict defaults to "not enough data" and shows its rule and sample. See app/engine/radar_proof.py and plan_proof.py.
type Verdict = "helping" | "not_helping" | "not_enough_data";
export type RadarProof = { state: string; reason: string | null; rule_version?: string | null; sessions?: number; events?: number;
  alerted?: { events: number; ratings: Record<string, number> };
  /** Events a pre-trade plan names as its origin, and those whose plan was traded. */
  plans?: { planned: number; traded: number };
  stock_events?: number; group_events?: number; ratings?: Record<string, number>; movers?: Record<string, number>;
  median_lead_minutes?: number | null; brief?: Record<string, number>;
  /** Setup cards (radar_setup_paper.scorecard), one row per kind and direction; absent from an older backend. */
  setups?: SetupScore[] | null;
  verdict?: { verdict: Verdict; reason: string; rule: string; rated: number; timed: number; useful_share: number | null; ahead_share: number | null } };

export type SetupScore = { kind: string; direction: "up" | "down"; cards: number; with_contract: number; planned: number;
  paper_closed: number; paper_green: number; paper_pnl: number; unresolved: number };
const SETUP_NAME: Record<string, string> = { "dip_turn up": "Dip turning up", "dip_turn down": "Pop turning down",
  "gap_reversal up": "Gap down turning up", "gap_reversal down": "Gap up turning down" };
export const signedDollars = (v: number) => `${v >= 0 ? "+" : "−"}$${Math.abs(v) >= 1000 ? `${(Math.abs(v) / 1000).toFixed(1)}k` : Math.round(Math.abs(v)).toLocaleString("en-US")}`;
/** "Dip turning up: 6 cards · 2 planned · paper 3 of 4 green, +$210", worded as the setup ping's record line. */
export function setupLine(row: SetupScore): string {
  const name = SETUP_NAME[`${row.kind} ${row.direction}`] ?? `${row.kind.replace(/_/g, " ")} ${row.direction}`;
  const paper = row.paper_closed ? `paper ${row.paper_green} of ${row.paper_closed} green, ${signedDollars(row.paper_pnl)}` : "no paper result yet";
  return `${name}: ${row.cards} card${row.cards === 1 ? "" : "s"} · ${row.planned} planned · ${paper}`;
}

type HabitTally = { n: number; trades: number; pct: number | null };
type PlanGroup = { key: "planned" | "unplanned" | "late"; label: string; in_verdict: boolean; trades: number; pnl: number;
  mean_return_pct: number | null; median_return_pct: number | null; win_rate: number | null; habits: Record<string, HabitTally> };
export type PlanProof = { go_live: string; trades: number; groups: PlanGroup[]; caveat: string;
  verdict: { verdict: Verdict; reason: string; rule: string; planned: number; unplanned: number; caveat: string } };

export const VERDICT: Record<Verdict, { label: string; tone: string }> = {
  helping: { label: "Helping", tone: "bg-secondary text-foreground" },
  not_helping: { label: "Not helping", tone: "bg-primary/15 text-primary" },
  not_enough_data: { label: "Not enough data", tone: "bg-secondary text-muted-foreground" },
};
const RATING: [string, string][] = [["useful", "Useful"], ["already_knew", "Already knew"], ["too_late", "Too late"], ["irrelevant", "Irrelevant"], ["unrated", "Not rated"]];
const MOVERS: [string, string][] = [["radar_first", "Radar first"], ["not_in_movers", "Never in Movers top 10"],
  ["movers_first", "Movers had it first or same minute"], ["unavailable", "Quotes no longer kept"]];
const BRIEF: [string, string][] = [["radar_first", "Radar first"], ["brief_first", "Brief had it first"], ["not_in_brief", "Not in a brief within 5 days"]];
const share = (v: number | null | undefined) => v == null ? "—" : `${Math.round(v * 100)}%`;

export function useJson<T>(path: string) {
  const [body, setBody] = useState<T | null>(null);
  const [error, setError] = useState(false);
  const [checkedAt, setCheckedAt] = useState<number | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    fetch(apiUrl(path), { cache: "no-store", signal: controller.signal })
      .then((r) => r.ok ? r.json() : Promise.reject(new Error(String(r.status))))
      .then(data => { setBody(data); setCheckedAt(Date.now()); })
      .catch(() => { if (!controller.signal.aborted) { setError(true); setCheckedAt(Date.now()); } });
    return () => controller.abort();
  }, [path]);
  return { body, error, checkedAt };
}

// The answer first: chip and verdict sentence large and bright. The sample, rule and caveat (all kept, none hidden)
// follow together in small muted text.
function VerdictHead({ tone, label, reason }: { tone: string; label: string; reason: string }) {
  return <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1.5">
    <span className={`inline-flex h-7 items-center rounded-md px-2.5 text-[13px] font-semibold ${tone}`}>{label}</span>
    <span className="text-base font-semibold leading-snug text-foreground">{reason}</span>
  </div>;
}

function VerdictBlock({ verdict, reason, sample, rule, testId, label, caveat, caveatTestId }: { verdict: Verdict; reason: string; sample: string; rule: string;
  testId: string; label?: string; caveat?: string; caveatTestId?: string }) {
  const v = VERDICT[verdict];
  return <div className="space-y-2" data-testid={testId}>
    <VerdictHead tone={v.tone} label={label ?? v.label} reason={reason} />
    <div className="space-y-1 text-xs text-muted-foreground">
      <p>Sample: {sample}</p>
      <p>Rule: {rule}</p>
      {caveat && <p data-testid={caveatTestId}>{caveat}</p>}
    </div>
  </div>;
}

function Counts({ title, rows, counts }: { title: string; rows: [string, string][]; counts: Record<string, number> }) {
  return <div className="space-y-1">
    <h3 className="text-[13.5px] font-semibold tracking-tight">{title}</h3>
    <ul className="grid grid-cols-1 gap-x-4 gap-y-0.5 sm:grid-cols-2">{rows.map(([key, label]) =>
      <li key={key} className="flex justify-between gap-3 text-xs"><span className="text-muted-foreground">{label}</span><span className="tabular-nums">{counts[key] ?? 0}</span></li>)}</ul>
  </div>;
}

const BEFORE_AFTER_KIND: Record<string, string> = { giveback: "Gave back its gain", hold_hour: "Held an hour", expiry_first: "Expires today (90 min left)" };

function BeforeAfter({ data, goLive }: { data: NonNullable<ExitHabitsBody["before_after"]>; goLive: string }) {
  const cell = (n: number, of: number, pct: number | null) => of ? <><span className="font-medium">{share(pct)}</span> <span className="whitespace-nowrap text-muted-foreground">· {n} of {of}</span></> : <span className="text-muted-foreground">none yet</span>;
  const leftOut = data.rows.reduce((sum, r) => sum + r.since.left_out, 0);
  return <div className="space-y-1.5" data-testid="proof-alert-before-after">
    <h3 className="text-[13.5px] font-semibold tracking-tight">Acted within 15 minutes: before alerts and since</h3>
    <table className="w-full text-xs">
      <thead><tr className="text-left text-muted-foreground"><th className="py-0.5 font-normal">Moment</th><th className="py-0.5 font-normal">Before alerts</th><th className="py-0.5 font-normal">Since {new Date(`${goLive}T12:00:00Z`).toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" })}</th></tr></thead>
      <tbody>{data.rows.map(r => <tr key={r.kind} data-testid={`before-after-${r.kind}`} className="border-t border-border/50">
        <td className="py-1 pr-2 text-muted-foreground">{BEFORE_AFTER_KIND[r.kind] ?? r.kind.replace(/_/g, " ")}</td>
        <td className="py-1 pr-2 tabular-nums">{cell(r.before.n, r.before.of, r.before.pct)}</td>
        <td className="py-1 tabular-nums">{cell(r.since.n, r.since.of, r.since.pct)}</td>
      </tr>)}</tbody>
    </table>
    <p className="text-xs text-muted-foreground">Closed or trimmed within 15 minutes of the moment. Before: every closed option trade from Jul 2025 to Oct 19, 2026
      where that moment came, from a frozen study ({data.source}). Since: alerts actually sent, once the position settled{leftOut ? `; ${leftOut} still open, rolled or unmatched left out` : ""}.
      A difference does not show that the alerts caused it.</p>
  </div>;
}

function Status({ error, what }: { error: boolean; what: string }) {
  return <p role="status" className={`text-sm ${error ? "text-red-400" : "text-muted-foreground"}`}>{error ? `${what} could not load.` : `Loading ${what.toLowerCase()}…`}</p>;
}

const weekDay = (iso: string) => new Date(`${iso}T12:00:00Z`).toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
const lost = (v: number) => v < 0 ? `−$${Math.round(-v).toLocaleString("en-US")}` : "$0";

// Separate from the ping score: dollars lost this week to options left to expire and to gains given back, with twelve weeks
// of the same number behind it (exit_habits.weekly_leak). Lower is better; nothing here is a verdict.
export function LeakHeadline({ leak }: { leak: LeakBody }) {
  const w = leak.this_week;
  const worst = Math.max(1, ...leak.weeks.map(x => -x.total));
  const trend = leak.last_4_avg != null && leak.prior_4_avg != null
    ? ` Last 4 weeks ${lost(leak.last_4_avg)} a week, the 4 before ${lost(leak.prior_4_avg)}.`
    : leak.last_4_avg != null ? ` Last 4 weeks ${lost(leak.last_4_avg)} a week.` : "";
  return <section aria-label="Lost to expiries and give-backs" data-testid="proof-leak" className="rounded-lg border bg-card p-4">
    <p className="text-xs text-muted-foreground">Lost to expiries and give-backs, week of {weekDay(w.week)}</p>
    <p data-testid="proof-leak-number" className={`mt-1 text-2xl font-semibold tabular-nums ${w.total < 0 ? "text-red-400" : "text-foreground"}`}>{lost(w.total)}</p>
    <p className="mt-1 text-sm text-muted-foreground">
      Expired worthless {lost(w.expired)} · gave back a gain {lost(w.giveback)}.{trend}
    </p>
    <div className="mt-3 flex h-16 items-end gap-1" data-testid="proof-leak-weeks" aria-hidden="true">
      {leak.weeks.map((x, i) => <div key={x.week} title={`Week of ${weekDay(x.week)}: ${lost(x.total)}`}
        className={`flex-1 rounded-sm ${x.total < 0 ? (i === leak.weeks.length - 1 ? "bg-red-400" : "bg-red-400/50") : "bg-border"}`}
        style={{ height: `${Math.max(4, Math.round(-x.total / worst * 100))}%` }} />)}
    </div>
    <div className="mt-1 flex justify-between text-[11px] text-muted-foreground"><span>{weekDay(leak.weeks[0].week)}</span><span>this week</span></div>
    <p className="mt-2 text-xs text-muted-foreground">Realized dollars of closed long options that lost money and expired worthless, or were up 10% and $50 then closed red,
      each trade once, by the week it closed. The current week is partial.{w.no_path > 0 && ` ${w.no_path} red trade${w.no_path === 1 ? "" : "s"} this week had no price path, so could not be checked for a give-back.`}</p>
  </section>;
}

function AlertsProof({ body, error }: { body: ExitHabitsBody | null; error: boolean }) {
  return <DashboardCard title="Exit habits and alert follow-up" action={<Link href="/analytics" className={dashboardLink}>Analytics →</Link>}>
    {body ? <div className="space-y-4">
      <VerdictBlock testId="proof-alerts-verdict" label={EXIT_HABIT_VERDICT[body.verdict.verdict].label} verdict={body.verdict.verdict} reason={body.verdict.reason} rule={body.verdict.rule}
        sample={`${body.verdict.sample} of the last ${body.window} trades since ${body.go_live} vs ${body.baseline_trades} before`} caveat={EXIT_HABIT_CAVEAT} />
      {body.feedback && <div className="space-y-2" data-testid="proof-alert-feedback">
        <Counts title="Your alert feedback" rows={[...Object.entries(ALERT_FEEDBACK_LABELS), ["unanswered", "Unanswered"]]}
          counts={{ ...body.feedback.counts, unanswered: body.feedback.unanswered }} />
        <p className="text-xs">{body.feedback.responded} of {body.feedback.total} alerts have feedback.</p>
        <p className="text-xs text-muted-foreground">All recorded sent or delivery-unconfirmed position alerts. Unanswered does not mean unseen or unhelpful.
          Self-reported usefulness, not evidence of higher returns. Open a recent alert below to respond.</p>
      </div>}
      <Counts title={`What you did after ${body.alerts_total} alert${body.alerts_total === 1 ? "" : "s"}`}
        rows={[...Object.entries(RESPONSE), ["unmatched", "Not matched to fills"]]} counts={body.responses} />
      {body.before_after && <BeforeAfter data={body.before_after} goLive={body.go_live} />}
      <div className="border-t pt-3"><ExitHabitsView body={body} alertsShown={5} /></div>
    </div> : <Status error={error} what="Alert follow-up" />}
  </DashboardCard>;
}

function RadarProofCard() {
  const { body, error } = useJson<RadarProof>("/radar/proof");
  return <><RadarVerdictCard body={body} error={error} />{(!body || body.setups !== undefined) && <RadarSetupsCard body={body} error={error} />}</>;
}

// Setup cards have no verdict rule: the chip says so, and the counts follow. Paper results are a record, not proof.
function RadarSetupsCard({ body, error }: { body: RadarProof | null; error: boolean }) {
  const rows = body?.setups ?? [];
  const sum = (key: "paper_closed" | "paper_green" | "paper_pnl" | "cards" | "unresolved") => rows.reduce((n, r) => n + r[key], 0);
  const closed = sum("paper_closed"), cards = sum("cards"), unresolved = sum("unresolved");
  return <DashboardCard title="Radar setup cards">
    {!body ? <Status error={error} what="Setup cards" />
      : body.setups == null ? <p className="text-sm text-muted-foreground">Setup cards could not be read right now.</p>
      : <div className="space-y-3" data-testid="proof-radar-setups">
        <VerdictHead tone={VERDICT.not_enough_data.tone} label="Record only"
          reason={cards ? `${cards} card${cards === 1 ? "" : "s"}; paper ${closed ? `${sum("paper_green")} of ${closed} green, ${signedDollars(sum("paper_pnl"))}` : "has no closed result yet"}.` : "No setup cards yet."} />
        {rows.length > 0 && <ul className="space-y-0.5 text-sm">{rows.map(r => <li key={`${r.kind}-${r.direction}`} data-testid="proof-setup-line" className="break-words">{setupLine(r)}</li>)}</ul>}
        <p className="text-xs text-muted-foreground">Paper: one contract, ask in and bid out, $0.65 a side, out at the invalidation, after 60 minutes or 5 minutes before the close.
          {unresolved > 0 && ` ${unresolved} unresolved (no contract or no fresh quote).`} Not part of the Radar verdict; there is no verdict rule for setups yet.</p>
      </div>}
  </DashboardCard>;
}

function RadarVerdictCard({ body, error }: { body: RadarProof | null; error: boolean }) {
  return <DashboardCard title="Does Radar find what you'd miss, early enough?" action={<Link href="/radar?log=1" className={dashboardLink}>Open Radar →</Link>}>
    {!body ? <Status error={error} what="Radar proof" />
      : !body.verdict ? <div data-testid="proof-radar-verdict">
        <VerdictHead tone={VERDICT.not_enough_data.tone} label={VERDICT.not_enough_data.label} reason={body.reason ?? "Radar is off."} />
      </div>
      : <div className="space-y-4">
        <VerdictBlock testId="proof-radar-verdict" verdict={body.verdict.verdict} reason={body.verdict.reason} rule={body.verdict.rule}
          sample={`${body.verdict.rated} rated (${share(body.verdict.useful_share)} useful) · ${body.verdict.timed} timed stock events (${share(body.verdict.ahead_share)} ahead of Movers)`} />
        <p className="text-xs text-muted-foreground">{body.events} event{body.events === 1 ? "" : "s"} over {body.sessions} session{body.sessions === 1 ? "" : "s"} of {body.rule_version}: {body.stock_events} stock, {body.group_events} group (groups are rated, not timed).</p>
        <Counts title="Your ratings" rows={RATING} counts={body.ratings ?? {}} />
        {body.alerted && <p className="text-xs text-muted-foreground">Sent to your phone as Radar alerts: {body.alerted.events} ({body.alerted.ratings.useful ?? 0} rated useful). Shown apart from events only seen in the feed; not part of the verdict.</p>}
        {body.plans && <p className="text-xs text-muted-foreground">Led to a pre-trade plan: {body.plans.planned}; to a trade: {body.plans.traded}. Not part of the verdict.</p>}
        <Counts title="Stock events vs Movers top 10" rows={MOVERS} counts={body.movers ?? {}} />
        {body.median_lead_minutes != null && <p className="text-xs text-muted-foreground">When Radar was first, it led Movers by a median {body.median_lead_minutes} min.</p>}
        <Counts title="Stock events vs the morning brief" rows={BRIEF} counts={body.brief ?? {}} />
        <p className="text-xs text-muted-foreground">The brief names a handful of stocks a day, so it is shown but not part of the verdict.</p>
      </div>}
  </DashboardCard>;
}

function ProgressBar({ label, name, value, max, detail, graduated }: { label: string; name: string; value: number; max: number; detail?: string; graduated?: boolean }) {
  const pct = max > 0 ? Math.min(100, Math.round((value / max) * 100)) : 0;
  return <div className="space-y-1">
    <div className="flex flex-wrap items-baseline justify-between gap-x-2 text-xs tabular-nums">
      <span className="text-muted-foreground">{label}</span>
      <span>
        <span className="font-medium text-foreground">{value}</span>
        <span className="text-muted-foreground"> / {max}{detail ? ` ${detail}` : ""}</span>
      </span>
    </div>
    <div role="progressbar" aria-label={name} aria-valuenow={Math.min(value, max)} aria-valuemin={0} aria-valuemax={max}
      aria-valuetext={value > max ? `${value} of ${max}` : undefined}
      className="h-1.5 w-full overflow-hidden rounded-full bg-secondary">
      <div className={`h-full rounded-full ${graduated ? "bg-emerald-400" : "bg-foreground/70"}`} style={{ width: `${pct}%` }} />
    </div>
  </div>;
}

export function provingSummary(body: ProvingGround): { label: string; tone: string; reason: string } {
  const graduated = body.board.filter((r) => r.graduated);
  const countedOf = (r: ProvingGroundRow) => r.counted ?? r.closed;
  const closest = [...body.board].sort((a, b) => countedOf(b) - countedOf(a) || b.days - a.days)[0];
  if (graduated.length > 0) return {
    label: "Graduated",
    tone: VERDICT.helping.tone,
    reason: `${graduated.length} of ${body.board.length} source${body.board.length === 1 ? "" : "s"} graduated: ${graduated.map((r) => r.name).join(", ")}.`,
  };
  if (!closest || (countedOf(closest) === 0 && closest.closed === 0)) return {
    label: body.enabled ? "In paper" : "Off",
    tone: VERDICT.not_enough_data.tone,
    reason: body.enabled ? "No closed paper trades yet." : "Proving ground is off; no closed paper trades yet.",
  };
  if (countedOf(closest) >= body.graduate_trades && closest.days >= body.graduate_days) return {
    label: "In paper",
    tone: VERDICT.not_enough_data.tone,
    reason: `0 of ${body.board.length} sources graduated. Most tested: ${closest.name}, not passed after ${countedOf(closest)} trades (${closest.status.replace("PAPER · ", "")}).`,
  };
  return {
    label: "In paper",
    tone: VERDICT.not_enough_data.tone,
    reason: `0 of ${body.board.length} sources graduated. Closest: ${closest.name} (${countedOf(closest)} of ${body.graduate_trades} trades, ${closest.days} of ${body.graduate_days} sessions).`,
  };
}

function ProvingGroundCard() {
  const { body, error } = useJson<ProvingGround>("/copilot/desk/proving-ground");
  return <DashboardCard title="Proving ground graduation">
    {body ? <div className="space-y-3" data-testid="proof-proving">
      <VerdictHead {...provingSummary(body)} />
      <p className="text-xs text-muted-foreground">{`Rule: at least ${body.graduate_trades} closed paper trades across ${body.graduate_days} completed sessions, session-return score ≥ ${body.graduate_score.toFixed(1)} (reviewed every ${body.review_days} sessions), and positive net at 2× spread. Until then, phone pings stay labeled PAPER.${!body.enabled ? " Proving ground is currently off; nothing new is entered." : ""}`}</p>
      <ul className="divide-y divide-border/50" data-testid="proof-proving-board">{body.board.map((r) => {
        const counted = r.counted ?? r.closed;
        const todayClosed = Math.max(0, r.closed - counted);
        return <li key={r.source} data-testid={`proof-proving-${r.source}`} className="space-y-2 py-2.5 first:pt-0 last:pb-0">
          <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
            <div className="flex flex-wrap items-baseline gap-x-2">
              <span className="text-sm font-medium">{r.name}</span>
              <span className={`text-xs ${r.graduated ? "text-emerald-400 font-medium" : "text-muted-foreground"}`}>{r.status}</span>
            </div>
            <div className="flex flex-wrap gap-x-2 text-xs tabular-nums text-muted-foreground">
              {r.closed > 0 ? <>
                <span>{r.green} of {r.closed} green</span>
                <span className={r.pnl > 0 ? "text-emerald-400" : r.pnl < 0 ? "text-red-400" : undefined}>{signedDollars(r.pnl)}</span>
                <span>(2× spread {signedDollars(r.pnl_2x)})</span>
              </> : <span>No closed trades</span>}
              {r.open > 0 && <span>· +{r.open} open</span>}
              {r.unresolved > 0 && <span>· {r.unresolved} unresolved</span>}
            </div>
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <ProgressBar label="Paper trades" name={`${r.name} paper trades`} value={counted} max={body.graduate_trades}
              detail={todayClosed > 0 ? `(+${todayClosed} today)` : undefined} graduated={r.graduated} />
            <ProgressBar label="Completed sessions" name={`${r.name} completed sessions`} value={r.days} max={body.graduate_days}
              detail={r.score != null ? `· score ${r.score.toFixed(1)} / ${body.graduate_score.toFixed(1)}` : undefined} graduated={r.graduated} />
          </div>
        </li>;
      })}</ul>
      <p className="text-xs text-muted-foreground">{`Paper only, one contract per idea: +${Math.round(body.bracket.take_profit * 100)}% target, −${Math.round(body.bracket.stop * 100)}% stop, out after ${body.bracket.hold_minutes} min or ${body.bracket.flat_minutes} min before close. Ask in, bid out, $0.65 a side. A green total alone is not proof of an edge.`}</p>
    </div> : <Status error={error} what="Proving ground" />}
  </DashboardCard>;
}

const points = (v: number | null) => v == null ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(1)}%`;

function PlanningProofCard() {
  const { body, error } = useJson<PlanProof>("/analytics/plan-proof");
  const late = body?.groups.find((g) => g.key === "late")?.trades ?? 0;
  return <DashboardCard title="Do planned trades do better?" action={<Link href="/dashboard" className={dashboardLink}>Dashboard →</Link>}>
    {body ? <div className="space-y-3">
      <p className="text-xs text-muted-foreground">A secondary read, not a third proof.</p>
      <VerdictBlock testId="proof-planning-verdict" verdict={body.verdict.verdict} reason={body.verdict.reason} rule={body.verdict.rule}
        sample={`${body.verdict.planned} planned vs ${body.verdict.unplanned} unplanned closed long options since ${body.go_live}; ${late} with a late plan, not counted`} caveat={body.caveat} caveatTestId="proof-planning-caveat" />
      <ul className="space-y-2">{body.groups.map((g) => <li key={g.key} className="space-y-0.5" data-testid={`plan-group-${g.key}`}>
        <p className="text-sm">{g.label}</p>
        <p className="flex flex-wrap gap-x-3 text-xs tabular-nums text-muted-foreground">
          <span>{g.trades} trade{g.trades === 1 ? "" : "s"}</span><span>{money(g.pnl, { signed: true, cents: false })}</span>
          <span>mean return {points(g.mean_return_pct)}</span><span>median {points(g.median_return_pct)}</span>
          <span>win rate {share(g.win_rate)}</span>
          <span>green to red {g.habits.green_to_red?.trades ? `${g.habits.green_to_red.n} of ${g.habits.green_to_red.trades}` : "—"}</span>
        </p>
      </li>)}</ul>
    </div> : <Status error={error} what="Planning read" />}
  </DashboardCard>;
}

type OutcomeKind = { count: number; complete: number; held: number; median_d1_pct: number | null; d1_measured: number;
  actions: Record<string, number>; alt_usd_total: number | null; alt_usd_n: number };
type Outcomes = { since: string; summary: Record<string, OutcomeKind>; note: string };
const OUTCOME_KINDS: [string, string][] = [["ping", "Phone pings"], ["plan", "Plans"], ["radar_event", "Radar events"],
  ["research", "Jo research"], ["shadow_decision", "Shadow decisions"]];

// What followed each output (app/engine/outcomes.py), per kind: no verdict, only counts and the underlying's path.
function OutcomesCard() {
  const { body, error } = useJson<Outcomes>("/analytics/outcomes");
  const kinds = body ? OUTCOME_KINDS.filter(([key]) => body.summary[key]) : [];
  return <DashboardCard title="Outcomes">
    {body ? <div className="space-y-3">
      <p className="text-sm" data-testid="proof-outcomes-caveat">Counts and price paths, not causation.</p>
      {kinds.length ? <div className="overflow-x-auto"><table className="w-full text-xs tabular-nums" data-testid="proof-outcomes">
        <thead className="border-b text-left text-xs font-medium text-muted-foreground"><tr>
          <th className="py-1 pr-3 font-medium">Since {body.since}</th><th className="py-1 pr-3 font-medium">Count</th>
          <th className="py-1 pr-3 font-medium">Median +1d</th><th className="py-1 pr-3 font-medium">What you did</th>
          <th className="py-1 font-medium">Vs alternative</th></tr></thead>
        <tbody className="divide-y">{kinds.map(([key, label]) => { const k = body.summary[key];
          return <tr key={key} data-testid={`outcome-kind-${key}`}>
            <td className="py-1.5 pr-3">{label}</td>
            <td className="py-1.5 pr-3">{k.count}{k.complete < k.count && <span className="text-muted-foreground"> ({k.count - k.complete} open)</span>}
              {k.held > 0 && <span className="text-muted-foreground"> · {k.held} held</span>}</td>
            <td className="py-1.5 pr-3">{points(k.median_d1_pct)}{k.d1_measured > 0 && <span className="text-muted-foreground"> of {k.d1_measured}</span>}</td>
            <td className="py-1.5 pr-3">{Object.entries(k.actions).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([a, n]) => `${a} ${n}`).join(" · ")}</td>
            <td className="py-1.5">{k.alt_usd_total == null ? "—" : money(k.alt_usd_total, { signed: true, cents: false })}</td>
          </tr>; })}</tbody>
      </table></div> : <p className="text-sm text-muted-foreground">No outcomes recorded yet; the sync pipeline fills them in.</p>}
      <p className="text-xs text-muted-foreground">Median +1d is the underlying&apos;s change to the next session&apos;s close. Vs alternative: pings against
        closing at the alert&apos;s midpoint mark; Radar, one share taken at first sight in its direction, against SPY to the session&apos;s close.</p>
    </div> : <Status error={error} what="Outcomes" />}
  </DashboardCard>;
}

type PingKind = { kind: string; kind_label: string; pings: number; acted: number; ignored: number; ignored_closed: number;
  unscored?: number; same_minute?: number; unmeasured_contracts?: number; ignored_open: number; ignored_better: number; ignored_worse: number; ignored_vs_alert_usd: number };
type PaperCutRow = { contract: string; at: number; pnl_pct: number; contracts: number; paper_usd: number | null; unmeasured_contracts?: number; state: string;
  actual_usd: number | null; how: string | null; why: string | null; paper_minus_actual_usd: number | null };
type PaperCut = { enabled: boolean; rule: { days: number; down_pct: number; minutes: number }; observed: number; closed: number;
  open: number; not_measured: number; unmeasured_contracts?: number; paper_better: number; paper_worse: number; paper_minus_actual_usd: number | null; rows: PaperCutRow[] };
type CutCoverage = { late: number; late_reasons: Record<string, number>; last_trade: number; minute_bar: number; unpriced_minutes: number };
type PingWeek = { act_minutes: number; last_week: { ended: string; kinds: PingKind[]; cut_coverage?: CutCoverage | null }; this_week: { since: string; kinds: PingKind[]; cut_coverage?: CutCoverage | null };
  paper_cut?: PaperCut | null };

const dollars = (v: number) => `$${Math.round(Math.abs(v)).toLocaleString("en-US")}`;
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** "Selling automatically would have made $60 more across 1 closed position": the paper auto-exit against what he did. */
export function paperCutLine(p: PaperCut): string {
  if (!p.observed) return p.enabled ? "On. No position has hit the rule yet." : "Off.";
  const v = p.paper_minus_actual_usd;
  if (v == null && p.not_measured) return `${plural(p.observed, "position")} hit the rule. ${p.not_measured} unmeasured${p.open ? `, ${p.open} still open` : ""}.`;
  if (v == null) return `${plural(p.observed, "position")} hit the rule; none closed yet.`;
  const across = `across ${plural(p.closed, "closed position")}`;
  const head = v > 0 ? `Selling automatically would have made ${dollars(v)} more ${across}`
    : v < 0 ? `Your own exits made ${dollars(v)} more than selling automatically ${across}`
    : `Selling automatically would have come out even ${across}`;
  const rest = [p.open ? `${p.open} still open` : "", p.not_measured ? `${p.not_measured} not measured` : ""].filter(Boolean).join(", ");
  return `${head} (better on ${p.paper_better}, worse on ${p.paper_worse})${rest ? `; ${rest}` : ""}.`;
}

function paperCutRow(r: PaperCutRow): string {
  const day = new Date(r.at * 1000).toLocaleDateString("en-US", { month: "numeric", day: "numeric", timeZone: "America/New_York" });
  const quote = r.paper_usd == null ? "unmeasured" : `paper ${dollars(r.paper_usd)}`;
  const head = `${day} ${r.contract} at ${r.pnl_pct}%: ${quote}`;
  if (r.state === "closed" && r.actual_usd != null)
    return `${head}, you got ${dollars(r.actual_usd)}${r.how === "expired" ? " (expired)" : ""}`;
  return `${head}, ${r.state === "open" ? "still open" : r.why ?? "not measured"}`;
}

// The paper auto-exit (app/engine/paper_cut.py): the audit's leak sold automatically on paper, against what he did.
function PaperCutSection({ p }: { p: PaperCut }) {
  const v = p.paper_minus_actual_usd;
  return <div className="space-y-1 rounded-lg border bg-card p-4" data-testid="paper-cut">
    <h3 className="text-[13.5px] font-semibold tracking-tight">{`Paper auto-exit: ${p.rule.days} days or less to expiry, down ${p.rule.down_pct}% after ${p.rule.minutes} min`}</h3>
    <p className={`text-sm ${v != null && v > 0 ? "text-red-400" : ""}`} data-testid="paper-cut-line">{paperCutLine(p)}</p>
    {!!p.unmeasured_contracts && <p className="text-xs text-muted-foreground">{plural(p.unmeasured_contracts, "rolled contract")} excluded from dollars.</p>}
    {p.rows.length > 0 && <ul className="space-y-0.5 text-xs tabular-nums text-muted-foreground">{p.rows.map(r =>
      <li key={`${r.contract}-${r.at}`}>{paperCutRow(r)}{r.unmeasured_contracts ? ` · ${r.unmeasured_contracts} rolled` : ""}</li>)}</ul>}
    <p className="text-xs text-muted-foreground">Paper only, never sent. The first time a position hits the rule it is &quot;sold&quot; at that
      quote&apos;s bid for the contracts still held, no fees, and compared with what those contracts actually fetched. The live
      one-hour ping and the cut line still use 30%.</p>
  </div>;
}

/** "Ignoring 2 cost $450 (1 still open)": what the ignored pings of one type did against selling at the ping. */
export function ignoredLine(k: PingKind): string {
  if (!k.ignored) return k.unscored ? `${k.unscored} unscored.` : "Acted on every one.";
  const unmeasured = k.ignored - k.ignored_closed - k.ignored_open;
  const detail = [k.ignored_open ? `${k.ignored_open} still open` : "",
    unmeasured ? `${unmeasured} cost unmeasured` : ""].filter(Boolean).join(", ");
  if (!k.ignored_closed) return `${k.ignored} ignored${detail ? `, ${detail}` : ""}.`;
  const v = k.ignored_vs_alert_usd;
  const what = v < 0 ? `cost $${Math.round(-v).toLocaleString("en-US")}` : v > 0 ? `paid $${Math.round(v).toLocaleString("en-US")}` : "came out even";
  return `Ignoring ${k.ignored_closed} ${what}${detail ? ` (${detail})` : ""}.`;
}

function CutReadout({ cut }: { cut: PingKind }) {
  const scored = cut.acted + cut.ignored;
  const unpriced = cut.ignored - cut.ignored_closed - cut.ignored_open;
  const result = cut.ignored_closed ? cut.ignored_vs_alert_usd : null;
  return <div data-testid="cut-readout" className="space-y-3">
    <dl className="grid grid-cols-2 gap-3">
      <div className="min-w-0">
        <dt className="journal-caption">{cut.kind_label ?? "Cut ping"} · acted on</dt>
        <dd className="my-1 break-words text-2xl font-medium tabular-nums sm:text-3xl">{scored ? `${cut.acted} of ${scored}` : "Unscored"}</dd>
        <dd className="text-xs text-muted-foreground">{scored} scored · {cut.unscored ?? 0} unscored</dd>
      </div>
      <div className="min-w-0 border-l pl-3">
        <dt className="journal-caption">Holding vs selling at ping</dt>
        <dd className={`my-1 break-words text-2xl font-medium tabular-nums sm:text-3xl ${pnlTone(result)}`}>
          {money(result, { signed: true, cents: result != null && !Number.isInteger(result) })}
        </dd>
        <dd className="text-xs text-muted-foreground">{cut.ignored_closed ? `${cut.ignored_closed} ignored and closed` : "No closed comparison"}</dd>
      </div>
    </dl>
    {scored > 0 && <div aria-hidden className="flex h-1.5 overflow-hidden rounded-full bg-foreground/15">
      <span className="rounded-full bg-primary" style={{ width: `${100 * cut.acted / scored}%` }} />
    </div>}
    <p className="text-sm leading-snug">
      {cut.ignored} ignored · {cut.ignored_open} still open{unpriced > 0 && ` · ${unpriced} cost unmeasured`}
      {cut.same_minute ? ` · ${cut.same_minute} same-minute sale, order unknown` : ""}
      {cut.unmeasured_contracts ? ` · ${plural(cut.unmeasured_contracts, "rolled contract")} excluded from dollars` : ""}
    </p>
  </div>;
}

// The pings that say sell (position_alerts.CUT_KINDS), in the order they fire. The line-cross ping has been off since
// December 8, 2026, so the hour guard and deep red carry the headline; each gets its own readout.
const CUT_KINDS = ["hold_hour", "deep_red", "cut_cross", "same_day_1pm"];

function PingWeekList({ title, kinds, coverage, testId }: { title: string; kinds: PingKind[]; coverage?: CutCoverage | null; testId: string }) {
  const cuts = CUT_KINDS.flatMap(kind => kinds.filter(k => k.kind === kind));
  const other = kinds.filter(k => !CUT_KINDS.includes(k.kind));
  const activity = coverage && (coverage.late || coverage.last_trade || coverage.minute_bar);
  return <div className="min-w-0 space-y-3" data-testid={testId}>
    <h3 className="flex items-center gap-2 text-base font-semibold tracking-tight">
      <span aria-hidden className={`h-2 w-2 rounded-full ${testId === "ping-week-last" ? "bg-primary" : "border border-muted-foreground"}`} />{title}
    </h3>
    {cuts.length ? cuts.map(cut => <CutReadout key={cut.kind} cut={cut} />) : <p className="text-base font-medium">
      {other.length ? (activity ? "No scored cut pings." : "No cut pings.") : (activity ? "No scored position pings." : "No position pings.")}
    </p>}
    {coverage === null && <p className="text-xs text-muted-foreground">Cut-line coverage unavailable.</p>}
    {coverage && (activity || coverage.unpriced_minutes > 0) ? <div className="border-l-2 pl-3 text-xs leading-5 text-muted-foreground">
      <p>Late cut-line pings: {coverage.late}</p>
      {Object.entries(coverage.late_reasons).map(([reason, count]) => <p key={reason}>{reason} ({count})</p>)}
      <p>Crosses caught by last trade: {coverage.last_trade} · By minute bar: {coverage.minute_bar}</p>
      <p>Minutes without a usable midpoint across positions: {coverage.unpriced_minutes}</p>
    </div> : null}
    {other.length > 0 && <ul className="space-y-1 border-t pt-2 text-sm">{other.map(k => <li key={k.kind} data-testid="ping-week-kind" className="flex flex-wrap gap-x-2">
      <span className="font-medium">{k.kind_label}</span>
      <span>acted on <span className="tabular-nums">{k.acted}</span> of <span className="tabular-nums">{k.pings}</span></span>
      <span className={k.ignored_vs_alert_usd < 0 ? "text-red-400" : "text-muted-foreground"}>{ignoredLine(k)}{k.ignored && k.unscored ? ` ${k.unscored} unscored.` : ""}
        {k.same_minute ? ` ${k.same_minute} same-minute sale, order unknown.` : ""}
        {k.unmeasured_contracts ? ` ${plural(k.unmeasured_contracts, "rolled contract")} excluded from dollars.` : ""}</span>
    </li>)}</ul>}
  </div>;
}

// The weekly ping scorecard (alert_scorecard.week_by_kind): per ping type, acted on or ignored, and what ignoring cost.
function PingWeekCard({ body, error }: { body: PingWeek | null; error: boolean }) {
  return <DashboardCard title="Which pings you acted on">
    {body ? <div className="grid gap-5 xl:grid-cols-2 xl:gap-x-8">
      <PingWeekList title={`Week ending ${weekDay(body.last_week.ended)}`} kinds={body.last_week.kinds} coverage={body.last_week.cut_coverage} testId="ping-week-last" />
      <div className="min-w-0 border-t pt-4 xl:border-l xl:border-t-0 xl:pl-6 xl:pt-0">
        <PingWeekList title="This week so far" kinds={body.this_week.kinds} coverage={body.this_week.cut_coverage} testId="ping-week-this" />
      </div>
      <p className="col-span-full border-t pt-3 text-xs leading-5 text-muted-foreground">Acted means you sold within {body.act_minutes} minutes of the ping or logged Exiting that day.
        A log alone does not confirm a sale. Holding compares proceeds on ignored, closed positions with the ping bid
        (mark if no bid). Each position counts once per ping type. No-exit-order pings are excluded.
        Weeks run Sunday 6 PM to Sunday 6 PM ET.</p>
    </div> : <Status error={error} what="Ping scorecard" />}
  </DashboardCard>;
}

type AltCard = { positions: number; alternative: number; as_traded: number; difference: number;
  difference_per_premium_pct: number | null; alternative_did_better: number };
type AltCards = Record<string, AltCard>;
type ExpressionRow = { ticker: string; option_type: string; strike: number; expiration: string; opened_at: number; held: string;
  premium: number; pnl: Record<string, number> };
export type Expressions = { enabled: boolean; recording: boolean; positions?: number; counted?: number; left_out?: Record<string, number>;
  all?: AltCards; "same session"?: AltCards & { positions: number }; "past the entry session"?: AltCards & { positions: number };
  recent?: ExpressionRow[] };
const ALTS: [string, string][] = [["spread", "Debit spread"], ["deeper", "Deeper (0.70 delta)"], ["later", "3+ weeks later"], ["shares", "Shares"]];

/** "A debit spread would have made $120 more than your contract across 6 closed positions (better on 4)." */
export function spreadLine(e: Expressions): string {
  if (!e.recording) return e.enabled ? "On. Nothing recorded yet." : "Off. Switch: EXPRESSION_RECORDER_ENABLED.";
  const s = e.all?.spread;
  if (!e.counted) return `${plural(e.positions ?? 0, "position")} recorded; none closed and counted yet.`;
  if (!s?.positions) return `${plural(e.counted, "closed position")} counted; no spread could be built for any of them yet.`;
  const across = `across ${plural(s.positions, "closed position")} (better on ${s.alternative_did_better})`;
  const v = s.difference;
  return v > 0 ? `A debit spread would have made ${dollars(v)} more than your contract ${across}.`
    : v < 0 ? `Your contract made ${dollars(v)} more than a debit spread ${across}.`
    : `A debit spread came out even with your contract ${across}.`;
}

const vsYours = (c: AltCard | undefined) => c?.positions ? money(c.difference, { signed: true, cents: false }) : "—";

function expressionRow(r: ExpressionRow): string {
  const day = new Date(r.opened_at * 1000).toLocaleDateString("en-US", { month: "numeric", day: "numeric", timeZone: "America/New_York" });
  const yours = money(r.pnl.as_traded, { signed: true, cents: false });
  const spread = r.pnl.spread == null ? "no spread" : `spread ${money(r.pnl.spread, { signed: true, cents: false })}`;
  return `${day} ${r.ticker} ${r.strike}${r.option_type === "call" ? "C" : "P"}${r.held === "same session" ? "" : " (held)"}: yours ${yours}, ${spread}`;
}

// The expression recorder (app/engine/expression_recorder.py): each long option he buys, priced paired against a debit
// spread and three other contracts for the same idea, closed when he closes.
function ExpressionsCard() {
  const { body, error } = useJson<Expressions>("/analytics/expressions");
  const s = body?.all?.spread;
  const left = body?.left_out ? Object.entries(body.left_out).filter(([, n]) => n > 0).map(([why, n]) => `${n} ${why}`).join(", ") : "";
  return <DashboardCard title="Your contract vs a spread">
    {body ? <div className="space-y-3">
      <p className={`text-base font-semibold leading-snug ${s?.positions ? pnlTone(-s.difference) : "text-muted-foreground"}`} data-testid="expressions-line">{spreadLine(body)}</p>
      {!!body.counted && body.all && <div className="overflow-x-auto"><table className="w-full text-xs tabular-nums" data-testid="expressions-table">
        <thead className="border-b text-left text-xs font-medium text-muted-foreground"><tr>
          <th className="py-1 pr-3 font-medium">Instead of yours</th><th className="py-1 pr-3 font-medium">Positions</th>
          <th className="py-1 pr-3 font-medium">Vs yours</th><th className="py-1 pr-3 font-medium">Same session</th>
          <th className="py-1 pr-3 font-medium">Held</th><th className="py-1 font-medium">Better on</th></tr></thead>
        <tbody className="divide-y">{ALTS.map(([key, label]) => { const c = body.all?.[key];
          return <tr key={key} data-testid={`expressions-${key}`}>
            <td className="py-1.5 pr-3">{label}</td><td className="py-1.5 pr-3">{c?.positions ?? 0}</td>
            <td className={`py-1.5 pr-3 ${c?.positions ? pnlTone(c.difference) : ""}`}>{vsYours(c)}</td>
            <td className="py-1.5 pr-3">{vsYours(body["same session"]?.[key])}</td>
            <td className="py-1.5 pr-3">{vsYours(body["past the entry session"]?.[key])}</td>
            <td className="py-1.5">{c?.positions ? `${c.alternative_did_better} of ${c.positions}` : "—"}</td>
          </tr>; })}</tbody>
      </table></div>}
      {!!body.recent?.length && <ul className="space-y-0.5 text-xs tabular-nums text-muted-foreground" data-testid="expressions-recent">
        {body.recent.map(r => <li key={`${r.ticker}-${r.opened_at}`}>{expressionRow(r)}</li>)}</ul>}
      <p className="text-xs text-muted-foreground">Paper only, from when the recorder is on. Each long option you buy is also bought, at the
        same moment, as a debit spread (yours less the strike one straddle move further out) and three other ways, each sized to your
        delta; your sells close the same share, buys at the ask and sells at the bid, your own contract priced the same way.
        Closed positions only{left ? `; left out: ${left}` : ""}.</p>
    </div> : <Status error={error} what="Spread comparison" />}
  </DashboardCard>;
}

type TicketEnding = "exit" | "stop" | "target" | "you" | "expired";
type TicketTiming = "on_time" | "late" | "unmeasured" | "missed";
type TicketLanding = { n: number; median_pct: number | null; worst_pct: number | null };
export type PaperTicket = { enabled: boolean; target: number; commission: number; late_seconds: number; closed: number; open: number; left_open: number; unsettled: number;
  verdict: "too_few" | "not_clear" | "up" | "down"; net: number | null; average: number | null; error: number | null; wins: number;
  endings: Record<TicketEnding, { trades: number; net: number }>;
  timing: Record<TicketTiming, number> & { slowest_seconds: number | null };
  price_exits: TicketLanding & { usd: number | null }; stock_stops: TicketLanding;
  holding: { compared: number; better: number; worse: number; usd: number | null; not_expired: number; no_close: number };
  recent: { label: string; closed_at: number; net: number; ending: TicketEnding; timing: TicketTiming | null; past_pct: number | null }[] };
const TICKET_ENDING: [TicketEnding, string][] = [["exit", "Sold at your option price"], ["stop", "Sold at your stock stop"],
  ["target", "Sold at your target"], ["you", "You sold first"], ["expired", "Expired"]];
const TICKET_TIMING: Record<TicketTiming, string> = { on_time: "on time", late: "late", unmeasured: "timing unknown", missed: "exit missed" };

/** "Up $140 after costs over 12 trades. Too few to judge yet." */
export function ticketLine(t: PaperTicket): string {
  if (!t.closed) return t.open || t.unsettled ? `${plural(t.open + t.unsettled, "trade")} bought, none finished yet.`
    : t.enabled ? "No ticket trades yet. Buy a call or put on paper and it counts here once it closes." : "Off. Switch: PAPER_TICKET_RULES.";
  const net = t.net ?? 0;
  const head = `${net > 0 ? `Up ${dollars(net)}` : net < 0 ? `Down ${dollars(net)}` : "Even"} after costs over ${plural(t.closed, "trade")}.`;
  if (t.verdict === "too_few") return `${head} Too few to judge yet.`;
  if (t.verdict === "not_clear") return `${head} That could still be luck.`;
  return `${head} ${t.verdict === "up" ? "More than luck would explain so far." : "Worse than bad luck would explain so far."}`;
}

const wait = (seconds: number) => seconds < 90 ? `${seconds} sec` : `${Math.round(seconds / 60).toLocaleString("en-US")} min`;

function ticketTiming(t: PaperTicket): string {
  const { on_time, late, missed, unmeasured, slowest_seconds } = t.timing;
  const known = on_time + late + missed;
  if (!known) return unmeasured ? `${unmeasured} with timing unknown` : "None has come due yet";
  const rest = [late ? `${late} late` : "", missed ? `${missed} missed` : "", unmeasured ? `${unmeasured} unknown` : "",
    slowest_seconds != null ? `slowest ${wait(slowest_seconds)}` : ""].filter(Boolean).join(", ");
  return `${on_time} of ${known} on time${rest ? ` (${rest})` : ""}`;
}

const pastExit = (pct: number) => Math.abs(pct) < 0.05 ? "right at it" : `${Math.abs(pct).toFixed(1)}% ${pct > 0 ? "worse" : "better"}`;
const landed = (l: TicketLanding) => `typically ${pastExit(l.median_pct ?? 0)}${l.n > 1 ? `, at worst ${pastExit(l.worst_pct ?? 0)}` : ""}`;

function ticketHolding(h: PaperTicket["holding"]): string {
  const rest = [h.not_expired ? `${h.not_expired} not expired yet` : "", h.no_close ? `${h.no_close} with no closing price` : ""].filter(Boolean).join(", ");
  if (!h.compared || h.usd == null) return rest || "Nothing to compare yet";
  const head = h.usd > 0 ? `Exits saved ${dollars(h.usd)}` : h.usd < 0 ? `Exits cost ${dollars(h.usd)}` : "Came out even";
  return `${head} over ${plural(h.compared, "trade")} (better on ${h.better})${rest ? `; ${rest}` : ""}`;
}

// The paper order ticket's scorecard (app/engine/paper_ticket_score.py): only trades bought under its rules.
function PaperTicketCard() {
  const { body: t, error } = useJson<PaperTicket>("/analytics/paper-ticket");
  const landings = t ? [t.price_exits.n ? `Option price: ${landed(t.price_exits)} (${money(t.price_exits.usd, { signed: true, cents: false })} in all)` : "",
    t.stock_stops.n ? `Stock stop: stock ${landed(t.stock_stops)}` : ""].filter(Boolean) : [];
  const facts: [string, string, string][] = t ? [["timing", "Exits sold when due", ticketTiming(t)],
    ["landing", "Fill against your exit", landings.join(". ") || "None yet"], ["holding", "Against holding to expiry", ticketHolding(t.holding)]] : [];
  return <DashboardCard title="Paper ticket trades">
    {t ? <div className="space-y-3" data-testid="paper-ticket">
      <p className="text-base font-semibold leading-snug" data-testid="paper-ticket-line">{ticketLine(t)}</p>
      <ProgressBar label="Finished trades" name="Finished paper ticket trades" value={t.closed} max={t.target}
        detail={t.closed && t.open ? `(${t.open} open)` : undefined} />
      {t.closed > 0 && <>
        <dl className="divide-y divide-border/50 text-sm">{facts.map(([key, label, value]) =>
          <div key={key} className="grid gap-x-4 py-1.5 sm:grid-cols-[12rem_1fr]" data-testid={`paper-ticket-${key}`}>
            <dt className="text-muted-foreground">{label}</dt><dd>{value}</dd></div>)}</dl>
        <ul className="grid grid-cols-1 gap-x-8 gap-y-0.5 text-xs tabular-nums sm:grid-cols-2" data-testid="paper-ticket-endings">
          {TICKET_ENDING.filter(([key]) => t.endings[key].trades > 0).map(([key, label]) => <li key={key} className="flex justify-between gap-3">
            <span className="text-muted-foreground">{label}: {t.endings[key].trades}</span>
            <span className={pnlTone(t.endings[key].net)}>{money(t.endings[key].net, { signed: true, cents: false })}</span></li>)}</ul>
        <ul className="space-y-0.5 text-xs text-muted-foreground" data-testid="paper-ticket-recent">{t.recent.map((r, i) =>
          <li key={i}>{new Date(r.closed_at * 1000).toLocaleDateString("en-US", { month: "numeric", day: "numeric", timeZone: "America/New_York" })} {r.label}: {money(r.net, { signed: true, cents: false })}, {TICKET_ENDING.find(([key]) => key === r.ending)?.[1].toLowerCase()}{r.timing && r.timing !== "on_time" ? ` (${TICKET_TIMING[r.timing]})` : ""}</li>)}</ul>
        <p className="text-xs text-muted-foreground">{`Calls and puts bought through the ticket only. Buys at the ask, sells at the bid, less $${t.commission.toFixed(2)} a contract each way.${t.average != null ? ` Average ${money(t.average, { signed: true })} a trade${t.error != null ? `, give or take ${money(2 * t.error)}` : ""}; ${t.wins} of ${t.closed} green.` : ""} On time means within ${Math.round(t.late_seconds / 60)} minutes of the exit coming due; waiting for a live quote counts as late. Missed means it expired past your exit, or you sold it yourself after a stock exit was overdue. Unknown includes trades you sold yourself already at or under your option price. Holding means keeping the contract until it expired.`}</p>
      </>}
      {t.unsettled > 0 && <p className="text-xs text-muted-foreground" data-testid="paper-ticket-unsettled">{`${plural(t.unsettled, "trade")} expired but not settled, so not in these numbers. Opening your paper account settles ${t.unsettled === 1 ? "it" : "them"}.`}</p>}
      {t.left_open > 0 && <p className="text-xs text-muted-foreground">{`${plural(t.left_open, "trade")} left open by a paper account reset, not counted.`}</p>}
    </div> : <Status error={error} what="Paper ticket score" />}
  </DashboardCard>;
}

// The Sunday leak bill's tap opens /proof?week=<Monday>: that week's bill first, as the ping read it.
function LeakBillWeekCard({ week }: { week: string }) {
  const { body, error } = useJson<LeakBillWeekBody>(`/analytics/leak-bill?week=${week}`);
  return body ? <LeakBillWeek body={body} /> : <Status error={error} what="This week's leak bill" />;
}

export default function ProofView({ week }: { week?: string | null }) {
  const habits = useJson<ExitHabitsBody>("/analytics/exit-habits");
  const pings = useJson<PingWeek>("/copilot/desk/ping-week");
  const paperCut = pings.body?.paper_cut;
  return <div className="space-y-4">{week && /^\d{4}-\d{2}-\d{2}$/.test(week) && <LeakBillWeekCard week={week} />}
    <PingWeekCard body={pings.body} error={pings.error} />
    {habits.body?.leak && <LeakHeadline leak={habits.body.leak} />}
    <PaperTicketCard />
    <details>
      <summary className="cursor-pointer rounded-lg border bg-card p-4 text-sm font-semibold">Exit habits and other evidence</summary>
      <div className="mt-3 space-y-4">
        <AlertsProof body={habits.body} error={habits.error} />
        {paperCut && (paperCut.enabled || paperCut.observed > 0) && <PaperCutSection p={paperCut} />}
        <RadarProofCard /><ProvingGroundCard /><ExpressionsCard /><PlanningProofCard /><OutcomesCard />
      </div>
    </details>
  </div>;
}
