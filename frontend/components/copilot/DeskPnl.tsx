"use client";

/**
 * Closed P&L for today, this week, this month and this year on the desk's first screen (docs/copilot-lab.md § The desk,
 * closed P&L): under the account value on a phone, in the top bar's empty middle on a wide screen. A tap opens the
 * journal summary on that period. Open positions are not in it: their P&L is the book's and today's account change is
 * beside it. A failed read shows nothing, never a zero.
 */

import { useEffect, useState } from "react";
import { tickedAccount } from "@/components/copilot/DeskAccounts";
import { positionRows, tone } from "@/components/copilot/Cockpit";
import { openJournal } from "@/components/copilot/DeskJournal";
import { getDeskPnl, liveOn, money, signedPct, type DeskLive, type DeskPnlRead, type DeskThread } from "@/lib/desk";
import { everyDeskMinute } from "@/lib/deskMinute";
import { useDeskTicks } from "@/lib/deskTicks";
import { newYorkToday } from "@/lib/format";
import { PNL_LABEL, pnlSum, type PnlPeriod } from "@/lib/pnlPeriods";
import { cn } from "@/lib/utils";

const SHOWN: PnlPeriod[] = ["day", "week", "month", "year"];

/** ``changed``: today's realized P&L and fill count, so a close (or a new day) reads it again; so does coming back to the tab,
 * for a close the journal dated earlier. */
export function useDeskPnl(on: boolean, changed: string): DeskPnlRead | null {
  const [pnl, setPnl] = useState<DeskPnlRead | null>(null);
  useEffect(() => {
    if (!on) return;
    let gone = false;
    let day: string | null = null; // the New York day of the figures shown; null while there are none
    const read = () => getDeskPnl().then(next => {
      if (gone || !Array.isArray(next?.days)) return;
      day = next.today;
      setPnl(next);
    }, () => {
      if (gone) return;
      day = null; // a close may be missing from the last figures: none, rather than old ones
      setPnl(null);
    });
    const back = () => { if (document.visibilityState === "visible") void read(); };
    void read();
    // After a failed read, or once the day turns, the desk's minute beat reads again.
    const stop = everyDeskMinute(() => { if (day !== newYorkToday()) void read(); });
    document.addEventListener("visibilitychange", back);
    return () => { gone = true; stop(); document.removeEventListener("visibilitychange", back); };
  }, [on, changed]);
  return pnl;
}

export function PnlPeriods({ pnl, account = null, bar = false }: {
  pnl: DeskPnlRead | null; account?: string | null;
  /** The top bar's one-line form; else a phone's four cells. */
  bar?: boolean;
}) {
  if (!pnl?.days.length) return null;
  return (
    <div role="group" aria-label="Closed P&L" data-testid="pnl-periods" className={bar ? "flex items-center" : "-mx-1.5 grid grid-cols-4 border-t"}>
      {SHOWN.map(period => {
        const sum = pnlSum(pnl.days, period, pnl.today, account);
        const label = period === "day" ? "Closed today" : PNL_LABEL[period];
        return (
          <button key={period} type="button" data-testid={`pnl-${period}`} onClick={() => openJournal(period, account)}
            title={`Closed trades ${period === "day" ? "today" : `this ${period}`}: ${sum.closed}, ${sum.green} green. Open the summary.`}
            className={cn("min-w-0 rounded-md text-left hover:bg-secondary", bar ? "px-2 py-1" : "min-h-11 px-1.5 py-1")}>
            <span className="block whitespace-nowrap text-[11px] leading-4 text-muted-foreground">{label}</span>
            <span className={cn("block whitespace-nowrap text-[13px] leading-4 tabular-nums", sum.closed ? tone(sum.usd) : "text-muted-foreground")}>{sum.closed ? money(sum.usd) : "$0"}</span>
          </button>
        );
      })}
    </div>
  );
}

/** The wide screen's top bar: what the accounts are worth and made today, then closed P&L by period. */
export function DeskMoney({ pnl, live, rows, account }: { pnl: DeskPnlRead | null; live: DeskLive | null; rows: DeskThread[]; account: string | null }) {
  const ticks = useDeskTicks(positionRows(rows).map(r => r.book?.account ? r.book.tick?.quote : null));
  const figures = liveOn(live) ? (live?.accounts ?? []).filter(a => !account || a.masked === account).map(a => tickedAccount(a, rows, ticks)) : [];
  const sum = (values: (number | null)[]) => values.length && values.every(v => v != null) ? values.reduce<number>((a, b) => a + b!, 0) : null;
  const total = sum(figures.map(f => f.total)), change = sum(figures.map(f => f.change));
  const start = total != null && change != null ? total - change : null;
  if (total == null && !pnl?.days.length) return null;
  return (
    <div data-testid="desk-money" className="hidden items-center gap-2 xl:flex">
      {total != null && (
        <div data-testid="desk-money-total" className={cn("whitespace-nowrap border-r pl-1 pr-3", figures.some(f => f.stale) && "opacity-50")}>
          <span className="block text-[15px] font-semibold leading-5 tabular-nums text-foreground">${total.toLocaleString("en-US", { maximumFractionDigits: 0 })}</span>
          {change != null && <span className={cn("block text-[11px] leading-4 tabular-nums", tone(change))}>{money(change)}{start != null && start > 0 && ` ${signedPct(100 * change / start, 1)}`} today</span>}
        </div>
      )}
      <PnlPeriods pnl={pnl} account={account} bar />
    </div>
  );
}
