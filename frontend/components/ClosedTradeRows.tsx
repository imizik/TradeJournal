import Link from "next/link";
import { pnlTone } from "@/components/dashboard/DashboardCard";
import type { ClosedTrade } from "@/lib/pnlPeriods";
import { contractDetails, fmtDate, money, quantity } from "@/lib/format";
import { formatHoldDuration } from "@/lib/dashboard";

/** A journal wall clock's time ("9:41 AM"), as written. */
export function wallTime(value: string) {
  const [hour, minute] = value.slice(11, 16).split(":").map(Number);
  return `${hour % 12 || 12}:${String(minute).padStart(2, "0")} ${hour < 12 ? "AM" : "PM"}`;
}

/** Closed trades, one line each: the contract, when and how long it was held, and what it made. Opens the trade. */
export default function ClosedTradeRows({ trades, thisYear, account }: { trades: ClosedTrade[]; thisYear: number; account?: (trade: ClosedTrade) => string | null }) {
  return <ul className="divide-y">
    {trades.map(trade => {
      const who = account?.(trade);
      return <li key={trade.id}>
        <Link href={`/trades/${trade.id}`} className="grid min-h-12 grid-cols-[minmax(0,1fr)_auto] items-center gap-3 px-4 py-2 hover:bg-secondary/60">
          <span className="min-w-0">
            <span className="flex items-baseline gap-1.5">
              <span className="text-sm font-semibold">{trade.ticker}</span>
              <span className="truncate text-xs text-muted-foreground">{trade.instrument_type === "option" ? contractDetails(trade) : "stock"} ×{quantity(trade.contracts)}</span>
            </span>
            <span className="block truncate text-xs text-muted-foreground">
              {fmtDate(trade.closed_at, thisYear)} · {trade.expired_worthless ? "expired worthless" : wallTime(trade.closed_at)}
              {trade.hold_duration_mins != null && ` · held ${formatHoldDuration(trade.hold_duration_mins)}`}{who && ` · ${who}`}
            </span>
          </span>
          <span className={`text-right text-sm tabular-nums ${pnlTone(trade.realized_pnl)}`}>{money(trade.realized_pnl, { signed: true, cents: false })}
            {trade.pnl_pct != null && <span className="block text-xs">{trade.pnl_pct > 0 ? "+" : ""}{(100 * trade.pnl_pct).toFixed(0)}%</span>}</span>
        </Link>
      </li>;
    })}
  </ul>;
}
