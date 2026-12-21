import Link from "next/link";
import { ArrowUpRight, CalendarDays, ChevronDown } from "lucide-react";
import { Suspense, type ReactNode } from "react";
import type { Account, DecisionRecord, PositionQuote, Stats, Trade } from "@/lib/api";
import type { OpenPositionRow } from "@/lib/dashboard";
import { getPositionMarketValue } from "@/lib/dashboard";
import { closedInPeriod, recentCloses, weekStart } from "@/lib/dashboardSummary";
import { money } from "@/lib/format";
import JournalFilters from "@/components/JournalFilters";
import DashboardActions from "@/components/DashboardActions";
import PlanATrade from "@/components/copilot/PlanATrade";
import ReviewMyWeek from "@/components/copilot/ReviewMyWeek";
import { OpenPositionsTable, RecentClosedTable } from "@/components/DashboardTables";
import PerformanceOverview from "@/components/PerformanceOverview";
import DataFreshness from "./DataFreshness";
import MorningBriefing from "./MorningBriefing";
import AttentionPanel, { AttentionLoading } from "./AttentionPanel";
import JoTodayLine from "./JoTodayLine";
import RadarPreview from "./RadarPreview";
import ExitHabits from "./ExitHabits";
import PlansCard from "./PlansCard";
import ScalpShortlistPanel from "@/components/ScalpShortlistPanel";
import { DashboardCard, SummaryFigure, dashboardLink, pnlTone } from "./DashboardCard";

type Params = { account?: string; type?: string; decision?: string; practice_run?: string };

/** Only the Dashboard route's owner branch mounts this command center. Data and
 * actions remain owned by the existing journal and Practice implementations. */
type OwnerProps = {
  trades: Trade[]; accounts: Account[]; stats: Stats; rows: OpenPositionRow[];
  quotes: Record<string, PositionQuote>; today: string; unrealized: number | null;
  quotedCount: number; grossValue: number | null; netValue: number | null;
  largest: { trade: Trade; marketValue: number | null } | null;
  decisions: DecisionRecord[]; params: Params; quoteError: boolean;
  /** Where the filters link: `/`, or `/dashboard` while the owner's `/` is the desk. */
  base?: "/" | "/dashboard";
};

export function OwnerDashboardShell({ today, journal, attention }: { today: string; journal: ReactNode; attention: ReactNode }) {
  const date = new Date(`${today}T12:00:00Z`).toLocaleDateString("en-US", { timeZone: "UTC", weekday: "short", month: "short", day: "numeric", year: "numeric" });
  return <div className="min-w-0 space-y-4 md:space-y-5" data-testid="owner-dashboard">
    <header className="flex flex-wrap items-center justify-between gap-2">
      <div className="flex flex-col gap-1 sm:flex-row sm:items-center sm:gap-4">
        <h1 className="journal-title">Dashboard</h1>
        <Link href={`/daily/${today}`} className="inline-flex items-center gap-1.5 text-xs text-muted-foreground hover:text-foreground sm:text-sm">
          <CalendarDays size={15} aria-hidden /><time dateTime={today}>{date} ET</time>
        </Link>
      </div>
      <div className="flex flex-wrap items-center gap-2"><PlanATrade origin="dashboard" /><ReviewMyWeek practice /><DashboardActions /></div>
    </header>
    <PlansCard />
    <div className="grid min-w-0 items-start gap-4 xl:grid-cols-[minmax(0,2.2fr)_minmax(19rem,1fr)] xl:gap-5">
      <aside className="min-w-0 space-y-2 xl:col-start-2 xl:row-start-1" aria-label="Attention and data status">
        <Suspense fallback={<AttentionLoading />}>{attention}</Suspense>
        <DataFreshness />
      </aside>
      {/* On a phone the journal follows urgent items. Market context sits beside those items on a wide screen. */}
      <div className="min-w-0 xl:col-start-1 xl:row-start-2">{journal}</div>
      <div className="min-w-0 space-y-3 xl:col-start-1 xl:row-start-1" aria-label="Market and discovery">
        <JoTodayLine today={today} /><ScalpShortlistPanel /><MorningBriefing initialDay={today} compact />
      </div>
      <div className="min-w-0 space-y-4 xl:col-start-2 xl:row-start-2"><RadarPreview /><ExitHabits /></div>
    </div>
  </div>;
}

/** Everything the owner dashboard shows except journal statistics, which load separately. */
export type AttentionProps = Omit<OwnerProps, "stats">;

export function OwnerAttention({ accounts, rows, quotes, quoteError, today, decisions, params }: AttentionProps) {
  return <AttentionPanel accounts={accounts} rows={rows} quotes={quotes} quoteError={quoteError} today={today} decisions={decisions}
    scope={[params.account && params.account !== "all" ? accounts.find((a) => a.type === params.account)?.name ?? params.account : null,
      params.type === "option" ? "options" : params.type === "stock" ? "stocks" : null].filter(Boolean).join(" · ") || null} />;
}

export default function OwnerDashboard({ trades, accounts, stats, rows, quotes, today,
  unrealized, quotedCount, grossValue, netValue, largest, params, quoteError, base = "/" }: OwnerProps) {
  const accountMap = Object.fromEntries(accounts.map((a) => [a.id, a]));
  const accountOptions = Array.from(new Map(accounts.map((a) => [a.type, a])).values());
  const todayClosed = closedInPeriod(trades, today, today);
  const weekClosed = closedInPeriod(trades, weekStart(today), today);
  const openedToday = trades.filter((trade) => trade.opened_at.slice(0, 10) === today).length;
  const options = rows.filter(({ trade }) => trade.instrument_type === "option");
  const stocks = rows.filter(({ trade }) => trade.instrument_type !== "option");
  const coverage = (positions: OpenPositionRow[]) => `${positions.filter(({ trade, meta }) => getPositionMarketValue(trade, meta, quotes[trade.id]) != null).length} of ${positions.length} quoted`;
  const scopes = new URLSearchParams();
  if (params.account && params.account !== "all") scopes.set("account", params.account);
  if (params.type && params.type !== "all") scopes.set("type", params.type);
  const tradesHref = `/trades${scopes.size ? `?${scopes}` : ""}`;
  const analyticsScope = new URLSearchParams();
  // Analytics filters by account ID, while Dashboard scopes by account type.
  // Map only when the type identifies exactly one account; otherwise retain
  // scope on the Dashboard rather than imply a narrower analytics scope.
  const selectedAccounts = accounts.filter((account) => account.type === params.account);
  if (selectedAccounts.length === 1) analyticsScope.set("account_id", selectedAccounts[0].id);
  if (params.type && params.type !== "all") analyticsScope.set("instrument_type", params.type);
  const analyticsHref = `/analytics${analyticsScope.size ? `?${analyticsScope}` : ""}`;
  function filterHref(name: "account" | "type", value: string) {
    const search = new URLSearchParams(scopes);
    if (value === "all") search.delete(name); else search.set(name, value);
    if (params.decision) search.set("decision", params.decision);
    if (params.practice_run) search.set("practice_run", params.practice_run);
    // Bare /dashboard opens the desk while it is home, so a cleared filter keeps a parameter that means "all".
    return `${base}${search.size ? `?${search}` : base === "/dashboard" ? "?account=all" : ""}`;
  }

  const filters = [
    { name: "account", label: "Account", choices: [{ value: "all", label: "All accounts" }, ...accountOptions.map((a) => ({ value: a.type, label: a.name }))] },
    { name: "type", label: "Type", choices: [{ value: "all", label: "All types" }, { value: "option", label: "Options" }, { value: "stock", label: "Stocks" }] },
  ] as const;
  const scope = filters.map(({ name, choices }) => choices.find(choice => choice.value === (params[name] ?? "all"))?.label ?? "Unknown filter").join(" · ");

  return <div className="min-w-0 space-y-4">
    {quoteError && <p role="alert" className="rounded-md border border-amber-500/30 px-4 py-3 text-sm text-amber-300">Some position quotes could not load. Unavailable marks are shown as —. Reload to retry.</p>}
    <section className="min-w-0 space-y-2 md:space-y-3" aria-label="Your journal">
      <JournalFilters key={scopes.toString()} scope={scope} title={<h2 className="text-lg font-semibold tracking-tight">Your journal</h2>}
        action={<Link className="inline-flex shrink-0 items-center justify-end gap-1 text-sm font-medium text-primary hover:underline" href={tradesHref}>View trades <ArrowUpRight size={15} aria-hidden /></Link>}>
        <div className="flex flex-wrap items-center gap-x-5 gap-y-1" aria-label="Dashboard filters">
          {filters.map(({ name, label, choices }) =>
            <div key={name} className="flex max-w-full flex-wrap items-center rounded-lg bg-card p-0.5 ring-1 ring-border max-sm:w-full" role="group" aria-label={label}>
              <span className="sr-only">{label}</span>
              {choices.map((choice) => <Link key={choice.value} href={filterHref(name, choice.value)} aria-current={(params[name] ?? "all") === choice.value ? "true" : undefined}
                className={`inline-flex min-h-11 min-w-0 flex-auto items-center justify-center break-words rounded-md px-2.5 text-[13px] font-medium sm:min-h-8 ${(params[name] ?? "all") === choice.value ? "bg-secondary text-foreground ring-1 ring-inset ring-foreground/10" : "text-muted-foreground hover:text-foreground"}`}>{choice.label}</Link>)}
            </div>)}
        </div>
      </JournalFilters>
      <div className="grid grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)] items-stretch divide-x rounded-xl border bg-card py-3 sm:py-4">
        <div className="min-w-0 px-3 sm:px-5">
          <p className="journal-caption">Unrealized P&amp;L</p>
          <p className={`my-1 break-words text-[22px] font-medium leading-tight tabular-nums sm:text-3xl ${pnlTone(unrealized)}`}>{money(unrealized, { signed: true })}</p>
          <p className="text-xs text-muted-foreground">{quotedCount} of {rows.length} quoted · marks not labeled live</p>
        </div>
        <div className="flex min-w-0 flex-col justify-center gap-1.5 px-3 sm:px-5">
          <p className="text-sm font-medium">{rows.length} open position{rows.length === 1 ? "" : "s"}</p>
          {rows.length > 0 && <>
            <div aria-hidden className="flex h-1.5 gap-0.5 overflow-hidden rounded-full">
              {!!options.length && <span className="bg-primary" style={{ flex: options.length }} />}
              {!!stocks.length && <span className="bg-muted-foreground" style={{ flex: stocks.length }} />}
            </div>
            <p className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground">
              <span><i className="mr-1 inline-block h-2 w-2 rounded-sm bg-primary" />{options.length} option{options.length === 1 ? "" : "s"}</span>
              <span><i className="mr-1 inline-block h-2 w-2 rounded-sm bg-muted-foreground" />{stocks.length} stock{stocks.length === 1 ? "" : "s"}</span>
            </p>
          </>}
        </div>
      </div>
      <DashboardCard title="Active Options" flush={options.length > 0} className="overflow-hidden [&>div:last-child]:rounded-none [&>div:last-child]:border-0" action={<span className="text-xs text-muted-foreground" title="Position quote timestamps unavailable; marks are not labeled live.">{options.length} positions · {coverage(options)} · marks not labeled live</span>}>
        {options.length ? <OpenPositionsTable rows={options} accountMap={accountMap} quotes={quotes} today={today} compact /> : <p className="text-sm text-muted-foreground">No open options in this scope.</p>}
      </DashboardCard>
      <details className="group/journal min-w-0 rounded-lg border bg-card" data-testid="journal-details">
        <summary className="flex min-h-11 cursor-pointer flex-wrap items-center justify-between gap-2 px-4 py-3 text-sm font-semibold">
          <span className="inline-flex items-center gap-2"><ChevronDown aria-hidden size={16} className="group-open/journal:rotate-180" />Journal &amp; performance</span>
          <span className="text-xs font-normal text-muted-foreground">P&amp;L, stocks &amp; trade history · <span className="group-open/journal:hidden">Expand</span><span className="hidden group-open/journal:inline">Collapse</span></span>
        </summary>
        <div className="min-w-0 space-y-4 border-t p-3 sm:p-4">
          <div aria-label="Journal summary" className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,13rem),1fr))] gap-px overflow-hidden rounded-lg border bg-border">
            <SummaryFigure label="Today's Closed P&L" value={money(todayClosed.pnl, { signed: true })} tone={pnlTone(todayClosed.pnl)} detail={`${todayClosed.count} closed trades · ET`} />
            <SummaryFigure label="This Week's Closed P&L" value={money(weekClosed.pnl, { signed: true })} tone={pnlTone(weekClosed.pnl)} detail={`${weekClosed.count} closed · Mon–today ET`} />
            <SummaryFigure label="Unrealized P&L" value={money(unrealized, { signed: true })} tone={pnlTone(unrealized)} detail={`${quotedCount} of ${rows.length} positions quoted`} />
            <SummaryFigure label="Open Positions" value={String(rows.length)} detail={`${options.length} options · ${stocks.length} stock${stocks.length === 1 ? "" : "s"}`} />
            <SummaryFigure label="All-Time Closed P&L" value={money(stats.total_pnl, { signed: true })} tone={pnlTone(stats.total_pnl)} detail={`${stats.closed_trades} closed trades`} />
          </div>
          <DashboardCard title="Today's Session" action={<Link className={dashboardLink} href={`/daily/${today}`}>Review today →</Link>}>
            <div className="grid grid-cols-2 gap-4 sm:grid-cols-4 text-xs text-muted-foreground">
              <div>Trades opened<p className="mt-1 text-lg font-semibold tabular-nums text-foreground">{openedToday}</p></div>
              <div>Trades closed<p className="mt-1 text-lg font-semibold tabular-nums text-foreground">{todayClosed.count}</p></div>
              <div className="col-span-2"><p>{openedToday || todayClosed.count ? "Journal activity for this ET date." : "No trades opened or closed today."}</p>
                <p className="mt-1">Closed P&amp;L excludes trims of positions still open.</p>
              </div>
            </div>
          </DashboardCard>
          <details className="group min-w-0 rounded-lg border bg-card" data-testid="stock-holdings">
            <summary className="flex min-h-11 cursor-pointer flex-wrap items-center justify-between gap-2 px-4 py-3 text-sm font-semibold">
              <span>Stock Holdings <span className="ml-1 text-muted-foreground">({stocks.length})</span></span>
              <span className="text-xs font-normal text-muted-foreground">{coverage(stocks)} · <span className="group-open:hidden">Expand</span><span className="hidden group-open:inline">Collapse</span></span>
            </summary>
            <div className="border-t p-4">{stocks.length ? <OpenPositionsTable rows={stocks} accountMap={accountMap} quotes={quotes} today={today} compact /> : <p className="text-sm text-muted-foreground">No open stocks in this scope.</p>}</div>
          </details>
          {rows.length > 0 && <details className="min-w-0 rounded-lg border bg-card">
            <summary className="min-h-11 cursor-pointer px-4 py-3 text-xs text-muted-foreground">Exposure &amp; full position details</summary>
            <div className="min-w-0 space-y-3 border-t p-4">
              <p className="text-xs text-muted-foreground">Quoted market value; option values use premium × 100. Excludes cash; not account equity or maximum loss. {quotedCount} of {rows.length} positions marked.</p>
              <dl className="grid gap-3 sm:grid-cols-3 text-xs text-muted-foreground">
                <div><dt>Gross Marked Value</dt><dd className="mt-1 font-medium tabular-nums text-foreground">{money(grossValue)}</dd></div>
                <div><dt>Net Marked Value</dt><dd className="mt-1 font-medium tabular-nums text-foreground">{money(netValue, { signed: true })}</dd></div>
                <div><dt>Largest Quoted Position</dt><dd className="mt-1 font-medium tabular-nums text-foreground">{largest ? `${largest.trade.ticker} · ${money(largest.marketValue)}` : "—"}</dd></div>
              </dl>
              <OpenPositionsTable rows={rows} accountMap={accountMap} quotes={quotes} today={today} />
        </div>
      </details>}
      <PerformanceOverview trades={trades} compact analyticsHref={analyticsHref} />
      <DashboardCard title="Recent Closed Trades" action={<Link className={dashboardLink} href={tradesHref}>All trades →</Link>}>
        <RecentClosedTable trades={recentCloses(trades)} accountMap={accountMap} />
      </DashboardCard>
        </div>
      </details>
    </section>
  </div>;
}
