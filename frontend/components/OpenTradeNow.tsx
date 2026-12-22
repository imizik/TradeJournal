"use client";

import dynamic from "next/dynamic";
import { useEffect, useMemo, useState } from "react";
import { heldContract, useContractView } from "@/components/copilot/DeskContract";
import { pnlTone } from "@/components/dashboard/DashboardCard";
import { getDeskThreads, money, signedPct, type DeskThread } from "@/lib/desk";
import { everyDeskMinute } from "@/lib/deskMinute";
import { rowNow, tickedBook, useDeskTicks } from "@/lib/deskTicks";
import { heldClock } from "@/lib/guards";
import { cn } from "@/lib/utils";

/*
 * An open position on its trade page: the desk's own row for it (``GET /copilot/desk/threads``), so the P&L now, today's
 * move and the cut line are the numbers the desk shows. Owner-only and only while the desk is on; the page keeps its
 * journal figures without it.
 */

const ContractChart = dynamic(() => import("@/components/copilot/DeskContractChart").then(m => m.ContractChart),
  { ssr: false, loading: () => <div className="h-[380px] sm:h-[480px]" /> });

export type OpenTrade = { row: DeskThread; rows: DeskThread[] } | null;

/** The desk's row for an open trade, read again on the desk's minute beat: undefined until the first read answers, null
 * when the desk has none to show. */
export function useOpenTrade(tradeId: string, on: boolean): OpenTrade | undefined {
  const [found, setFound] = useState<OpenTrade>();
  useEffect(() => {
    if (!on) return;
    let gone = false;
    const read = () => getDeskThreads().then(({ threads }) => {
      const row = threads.find(t => t.tradeId === tradeId && t.book);
      if (!gone) setFound(row ? { row, rows: threads } : null);
    }, () => { if (!gone) setFound(null); }); // an old price is never left standing as the price now
    void read();
    const stop = everyDeskMinute(() => void read());
    return () => { gone = true; stop(); };
  }, [tradeId, on]);
  return on ? found : undefined;
}

const price = (value: number) => `$${value.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

/** The headline of an open position: P&L now, today's move, the price against the cut line and the way to sell it. */
export function OpenTradeFigures({ row }: { row: DeskThread }) {
  const book = row.book!;
  const ticks = useDeskTicks([book.tick?.quote]);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => { const timer = setInterval(() => setNow(Date.now()), 30_000); return () => clearInterval(timer); }, []);
  const pnl = tickedBook(book, ticks);
  const { price: last, today, stale } = rowNow(book, ticks);
  const cut = book.cut_line ? book.cut_line / 100 : null;
  const past = last != null && cut != null && last <= cut;
  const held = heldClock(book.opened_at, now) ?? (book.days_held ? `${book.days_held}d` : null);
  return (
    <div data-testid="trade-now" className="min-w-0">
      <p className="journal-caption">P&amp;L now</p>
      <p className={cn("mt-1 whitespace-nowrap text-2xl font-medium tabular-nums sm:text-3xl", pnlTone(pnl.usd), stale && "opacity-60")}>
        {pnl.usd == null ? "—" : money(pnl.usd)}</p>
      <p className="mt-1 flex flex-wrap gap-x-2 text-xs tabular-nums text-muted-foreground">
        {pnl.pct != null && <span className={pnlTone(pnl.pct)}>{signedPct(pnl.pct, 1)}</span>}
        {today != null && today !== pnl.usd && <span>today <span className={pnlTone(today)}>{money(today)}</span></span>}
        {held && <span>held {held}</span>}
      </p>
      {(last != null || cut != null) && <p className="mt-2 text-sm tabular-nums">{last != null && <>Now {price(last)}{cut != null && " · "}</>}
        {cut != null && <span className={past ? "font-medium text-red-400" : "text-muted-foreground"}>{past ? "past your cut" : last == null ? "Cut" : "cut"} {price(cut)}</span>}</p>}
      {book.live === "not_on_robinhood" && <p className="mt-1 text-xs text-primary">Not on Robinhood: it may already be sold there.</p>}
      {book.robinhood_url && <a href={book.robinhood_url} target="_blank" rel="noreferrer" data-testid="trade-robinhood"
        className={cn("mt-3 inline-flex min-h-11 items-center rounded-md border px-3 text-sm font-medium sm:min-h-9",
          past ? "border-red-500 bg-red-500 text-white hover:bg-red-500/90" : "hover:bg-secondary")}>Open in Robinhood</a>}
    </div>
  );
}

/** The option's own chart with the fills and the cut line on it, as the desk's Contract view draws it. Nothing for a
 * stock, one leg of a spread, or a contract with no trades to draw. */
export function OpenTradeChart({ row, rows }: { row: DeskThread; rows: DeskThread[] }) {
  const held = useMemo(() => heldContract(row, rows), [row, rows]);
  const { data } = useContractView(held, true);
  if (!held || !data) return null;
  return <section aria-label="Contract chart" data-testid="trade-chart" className="min-w-0 rounded-lg border bg-card p-3">
    <ContractChart held={held} data={data} /></section>;
}
