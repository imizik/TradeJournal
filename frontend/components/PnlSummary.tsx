"use client";

import Link from "next/link";
import { useState } from "react";
import ClosedTradeRows from "@/components/ClosedTradeRows";
import { pnlTone } from "@/components/dashboard/DashboardCard";
import type { Account, Trade } from "@/lib/api";
import { accountLabel } from "@/lib/tradeFilters";
import { money } from "@/lib/format";
import { PNL_LABEL, PNL_PERIODS, closedTrades, pnlBars, pnlStart, pnlStats, type PnlBar, type PnlPeriod } from "@/lib/pnlPeriods";
import { cn } from "@/lib/utils";

const FIRST = 8;
const whole = (value: number | null) => money(value, { signed: true, cents: false });

/** A bar a day or month, green up and red down from one zero line. The picked bar's figures sit above the chart. */
function Bars({ bars }: { bars: PnlBar[] }) {
  const [at, setAt] = useState<number | null>(null);
  const top = Math.max(0, ...bars.map(b => b.usd)), low = Math.min(0, ...bars.map(b => b.usd));
  const span = top - low || 1;
  const zero = 100 * top / span;
  const picked = at == null ? null : bars[at];
  const every = Math.ceil(bars.length / 12);
  return (
    <figure className="px-4 pb-3" onMouseLeave={() => setAt(null)}>
      <figcaption className="flex h-6 items-center gap-2 text-xs text-muted-foreground" aria-live="polite">
        {picked ? <><span className="text-foreground">{picked.title}</span><span className={cn("tabular-nums", pnlTone(picked.usd))}>{whole(picked.usd)}</span><span>{picked.closed} closed</span>
          {picked.href && <Link href={picked.href} className="inline-flex min-h-11 items-center underline sm:min-h-0">Open the day</Link>}</>
          : <span>Closed P&amp;L by {bars[0]?.key.length === 7 ? "month" : "day"}</span>}
      </figcaption>
      <div className="relative flex h-32 items-stretch gap-[3px]">
        <span aria-hidden className="absolute inset-x-0 border-t border-border" style={{ top: `${zero}%` }} />
        {bars.map((bar, i) => (
          <button key={bar.key} type="button" aria-label={`${bar.title}: ${whole(bar.usd)}, ${bar.closed} closed`} onMouseEnter={() => setAt(i)} onFocus={() => setAt(i)} onClick={() => setAt(i)}
            className={cn("relative min-w-0 flex-1 rounded-sm hover:bg-secondary/60", at === i && "bg-secondary/60")}>
            {bar.usd !== 0 && <span className={cn("absolute inset-x-0 mx-auto max-w-10 rounded-[3px]", bar.usd > 0 ? "bg-emerald-400" : "bg-red-400")}
              style={{ top: `${bar.usd > 0 ? 100 * (top - bar.usd) / span : zero}%`, height: `max(2px, ${100 * Math.abs(bar.usd) / span}%)` }} />}
          </button>
        ))}
      </div>
      <div aria-hidden className="mt-1 flex gap-[3px] text-center text-[11px] text-muted-foreground">
        {bars.map((bar, i) => <span key={bar.key} className="min-w-0 flex-1 overflow-visible whitespace-nowrap">{i % every === 0 ? bar.label : ""}</span>)}
      </div>
    </figure>
  );
}

/** Closed P&L for today, this week, month, year or all time: the figure, its bars, the few numbers that explain it and
 * the trades behind it. A trade counts whole on the day it closed; open positions are not in it. */
export default function PnlSummary({ trades, accounts, today, start = "week" }: { trades: Trade[]; accounts: Account[]; today: string; start?: PnlPeriod }) {
  const [period, setPeriod] = useState<PnlPeriod>(start);
  const [all, setAll] = useState(false);
  const closed = closedTrades(trades);
  const within = (p: PnlPeriod) => { const first = pnlStart(p, today); return closed.filter(t => t.closed_at.slice(0, 10) >= first && t.closed_at.slice(0, 10) <= today); };
  const mine = within(period).sort((a, b) => b.closed_at.localeCompare(a.closed_at) || a.id.localeCompare(b.id));
  const stats = pnlStats(mine);
  const bars = pnlBars(mine, period, today);
  const names = new Map(accounts.map(a => [a.id, accountLabel(a, accounts)]));
  const mixed = new Set(mine.map(t => t.account_id)).size > 1;
  const facts: [string, string, string?][] = [
    ["Win rate", stats.winRate == null ? "—" : `${stats.winRate.toFixed(0)}%`],
    ["Average green", whole(stats.avgGreen), pnlTone(stats.avgGreen)],
    ["Average red", whole(stats.avgRed), pnlTone(stats.avgRed)],
    ["Profit factor", stats.factor == null ? "—" : stats.factor.toFixed(2)],
  ];
  return (
    <section aria-label="Closed P&L" className="overflow-hidden rounded-lg border bg-card">
      <div role="tablist" aria-label="Period" className="grid grid-cols-5 border-b">
        {PNL_PERIODS.map(p => {
          const usd = pnlStats(within(p)).usd;
          return <button key={p} type="button" role="tab" aria-selected={p === period} data-testid={`summary-${p}`} onClick={() => { setPeriod(p); setAll(false); }}
            className={cn("min-h-14 min-w-0 border-b-2 px-1.5 py-2 text-left sm:px-4", p === period ? "border-primary bg-secondary/50" : "border-transparent hover:bg-secondary/40")}>
            <span className="block text-xs text-muted-foreground">{PNL_LABEL[p]}</span>
            <span className={cn("block whitespace-nowrap text-xs font-medium tabular-nums sm:text-base", pnlTone(usd))}>{whole(usd)}</span>
          </button>;
        })}
      </div>
      <p className="px-4 pb-1 pt-3 text-sm">{stats.closed ? <>{stats.closed} closed · {stats.green} green</> : `Nothing closed ${period === "day" ? "today" : period === "all" ? "yet" : `this ${period}`}.`}</p>
      {stats.closed > 0 && <>
        {bars.length > 0 && <Bars key={period} bars={bars} />}
        <dl className="grid grid-cols-2 border-t sm:grid-cols-4">
          {facts.map(([label, value, tone]) => <div key={label} className="min-w-0 px-4 py-2.5">
            <dt className="text-xs text-muted-foreground">{label}</dt><dd className={cn("mt-0.5 text-sm font-medium tabular-nums", tone)}>{value}</dd></div>)}
        </dl>
        <section aria-label="Closed trades" className="border-t">
          <ClosedTradeRows trades={all ? mine : mine.slice(0, FIRST)} thisYear={Number(today.slice(0, 4))} account={mixed ? t => names.get(t.account_id) ?? null : undefined} />
          {!all && mine.length > FIRST && (mine.length <= 60
            ? <button type="button" onClick={() => setAll(true)} className="min-h-11 w-full border-t text-xs text-muted-foreground hover:bg-secondary/60 hover:text-foreground">Show all {mine.length}</button>
            : <Link href="/trades?status=closed" className="flex min-h-11 items-center justify-center border-t text-xs text-muted-foreground hover:bg-secondary/60 hover:text-foreground">All closed trades →</Link>)}
        </section>
      </>}
    </section>
  );
}
