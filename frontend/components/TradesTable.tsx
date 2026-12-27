"use client";

import Link from "next/link";
import { Fragment, useState } from "react";
import { cn } from "@/lib/utils";
import { Trade, Account } from "@/lib/api";
import { formatHoldDuration } from "@/lib/dashboard";
import { contractDetails, fmtDate, money, quantity } from "@/lib/format";
import { accountLabel } from "@/lib/tradeFilters";

/** Rows shown at first and added by each "Show more": a long history stays quick to open and scroll. */
const PAGE = 50;

type SortKey =
  | "ticker" | "account" | "opened_at" | "closed_at"
  | "contracts" | "avg_entry_premium" | "avg_exit_premium"
  | "realized_pnl" | "pnl_pct" | "hold_duration_mins" | "status";

type SortDir = "asc" | "desc";
const TEXT_KEYS: SortKey[] = ["ticker", "account", "status"];

function cmp(a: string | number | null, b: string | number | null, dir: SortDir): number {
  if (a == null && b == null) return 0;
  if (a == null) return 1;
  if (b == null) return -1;
  const result = a < b ? -1 : a > b ? 1 : 0;
  return dir === "asc" ? result : -result;
}

function getSortVal(trade: Trade, key: SortKey, accountMap: Record<string, Account>): string | number | null {
  switch (key) {
    case "ticker": return trade.ticker;
    case "account": return accountMap[trade.account_id]?.name ?? null;
    case "opened_at": return trade.opened_at;
    case "closed_at": return trade.closed_at;
    case "contracts": return trade.contracts;
    case "avg_entry_premium": return trade.avg_entry_premium;
    case "avg_exit_premium": return trade.avg_exit_premium;
    case "realized_pnl": return trade.realized_pnl;
    case "pnl_pct": return trade.pnl_pct;
    case "hold_duration_mins": return trade.hold_duration_mins;
    case "status": return trade.status;
  }
}

function pnlColor(val: number | null | undefined) {
  if (val == null || Math.abs(val) < 0.005) return "text-muted-foreground";
  return val > 0 ? "text-emerald-400" : "text-red-400";
}

const fmt$ = (val: number | null | undefined) => money(val, { signed: true, cents: false });

function fmtPct(val: number | null | undefined) {
  if (val == null) return "—";
  return `${val >= 0 ? "+" : ""}${(val * 100).toFixed(1)}%`;
}

const CHIP = "inline-flex h-[22px] items-center whitespace-nowrap rounded-md bg-secondary px-2 text-[11.5px] font-medium";

function StatusBadge({ status }: { status: Trade["status"] }) {
  return <span className={cn(CHIP, status === "open" ? "bg-primary/10 text-primary" : "text-muted-foreground")}>{status}</span>;
}

type DayGroup = { key: string; label: string; href?: string; trades: Trade[]; pnl: number | null };

/** The list as it opens: what is still open first, then each day's closes, newest day first, with that day's
 * realized P&L (every trade in the list that closed that day, however many rows are shown). */
function groupByDay(trades: Trade[], thisYear: number): DayGroup[] {
  const open = trades.filter((trade) => trade.status === "open");
  const days = new Map<string, Trade[]>();
  for (const trade of trades) {
    if (trade.status === "open") continue;
    const day = trade.closed_at?.slice(0, 10) ?? "";
    days.set(day, [...(days.get(day) ?? []), trade]);
  }
  const groups: DayGroup[] = [...days].sort(([a], [b]) => b.localeCompare(a)).map(([day, closed]) => ({
    key: day || "undated",
    label: day ? `${WEEKDAYS[new Date(`${day}T12:00:00Z`).getUTCDay()]}, ${fmtDate(day, thisYear)}` : "No close date",
    href: day ? `/daily/${day}` : undefined,
    trades: closed.sort((a, b) => (b.closed_at ?? "").localeCompare(a.closed_at ?? "") || a.id.localeCompare(b.id)),
    pnl: closed.every((trade) => trade.realized_pnl != null) ? closed.reduce((sum, trade) => sum + (trade.realized_pnl ?? 0), 0) : null,
  }));
  return open.length ? [{ key: "open", label: "Open now", trades: open, pnl: null }, ...groups] : groups;
}

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

function SortIcon({ active, dir }: { active: boolean; dir: SortDir }) {
  if (!active) return <span className="ml-0.5 text-muted-foreground/30 text-xs">↕</span>;
  return <span className="ml-0.5 text-xs">{dir === "asc" ? "↑" : "↓"}</span>;
}

function Th({
  children,
  sortKey,
  currentSort,
  dir,
  onSort,
  wide,
}: {
  children: React.ReactNode;
  sortKey: SortKey;
  currentSort: SortKey | null;
  dir: SortDir;
  onSort: (key: SortKey) => void;
  wide?: boolean;
}) {
  return (
    <th
      aria-sort={currentSort === sortKey ? (dir === "asc" ? "ascending" : "descending") : "none"}
      className={cn(
        "px-1 py-1 lg:py-2 text-left font-medium cursor-pointer select-none whitespace-nowrap hover:text-foreground/80 lg:px-2 xl:px-2.5",
        // Compact rows keep the four sort controls above the list.
        wide && "hidden lg:table-cell"
      )}
    >
      <button type="button" onClick={() => onSort(sortKey)} className="inline-flex min-h-11 items-center gap-0.5 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring lg:min-h-9">
        {children}
        <SortIcon active={currentSort === sortKey} dir={dir} />
      </button>
    </th>
  );
}

function Td({ children, wide, num, className }: { children: React.ReactNode; wide?: boolean; num?: boolean; className?: string }) {
  return <td className={cn("px-2 lg:py-2 xl:px-2.5", wide && "hidden lg:table-cell", num && "tabular-nums", className)}>{children}</td>;
}

export default function TradesTable({
  trades,
  accountMap,
  remaining,
  thisYear,
  returnTo,
}: {
  trades: Trade[];
  accountMap: Record<string, Account>;
  remaining: Record<string, number | null>;
  /** New York's year, from the server, so the server and browser label expiries alike. */
  thisYear: number;
  /** Filtered list to restore after inspecting a trade. */
  returnTo?: string;
}) {
  const [sort, setSort] = useState<{ key: SortKey; dir: SortDir } | null>(null);
  const [shown, setShown] = useState(PAGE);
  const accounts = Object.values(accountMap);
  const showAccount = accounts.length > 1;
  const columns = showAccount ? 11 : 10;

  function handleSort(key: SortKey) {
    // Largest or latest first, then the other way, then back to the day-by-day list.
    setSort((prev) => {
      const first: SortDir = TEXT_KEYS.includes(key) ? "asc" : "desc";
      if (prev?.key !== key) return { key, dir: first };
      return prev.dir === first ? { key, dir: first === "asc" ? "desc" : "asc" } : null;
    });
  }

  const groups = sort == null ? groupByDay(trades, thisYear) : [];
  const groupOf = new Map(groups.map((group) => [group.trades[0].id, group]));
  const sorted =
    sort == null
      ? groups.flatMap((group) => group.trades)
      : [...trades].sort((a, b) =>
          cmp(getSortVal(a, sort.key, accountMap), getSortVal(b, sort.key, accountMap), sort.dir)
        );

  function thProps(key: SortKey, wide = false) {
    return { sortKey: key, currentSort: sort?.key ?? null, dir: sort?.dir ?? "asc", onSort: handleSort, wide };
  }

  return (
    <div className="scroll-shadow-x overflow-x-auto rounded-xl border bg-card">
      <table className="w-full text-sm max-lg:table-fixed">
        <thead className="border-b bg-secondary/60 text-xs font-medium text-muted-foreground">
          <tr className="max-lg:flex max-lg:justify-around max-lg:[&_button]:text-[11px] min-[375px]:max-lg:[&_button]:text-xs">
            <Th {...thProps("ticker")}>Ticker</Th>
            <Th {...thProps("realized_pnl")}><span><span className="max-lg:sr-only">Realized </span>P&amp;L</span></Th>
            {showAccount && <Th {...thProps("account", true)}>Account</Th>}
            <Th {...thProps("opened_at")}>Opened</Th>
            <Th {...thProps("closed_at", true)}>Closed</Th>
            <Th {...thProps("contracts")}>Size</Th>
            <Th {...thProps("avg_entry_premium", true)}>Entry</Th>
            <Th {...thProps("avg_exit_premium", true)}>Exit</Th>
            <Th {...thProps("pnl_pct", true)}>P&amp;L %</Th>
            <Th {...thProps("hold_duration_mins", true)}>Hold</Th>
            <Th {...thProps("status", true)}>Status</Th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {sorted.length === 0 && (
            <tr>
              <td colSpan={columns} className="px-4 py-8 text-center text-muted-foreground">
                No trades found. {returnTo && <Link className="ml-1 text-primary hover:underline" href="/trades">Clear filters</Link>}
              </td>
            </tr>
          )}
          {sorted.slice(0, shown).map((t) => {
            const group = groupOf.get(t.id);
            const account = accountLabel(accountMap[t.account_id], accounts);
            const unit = t.instrument_type === "stock" ? "share" : "contract";
            const left = remaining[t.id];
            const size = t.status === "open"
              ? left == null ? "Remaining unavailable" : `${quantity(left)} left`
              : `${quantity(t.contracts)} ${unit}${t.contracts === 1 ? "" : "s"}`;
            const held = t.hold_duration_mins != null ? formatHoldDuration(t.hold_duration_mins) : null;
            return (
            <Fragment key={t.id}>
            {group && (
              <tr className="bg-secondary/40 max-lg:flex max-lg:items-center max-lg:justify-between max-lg:gap-3 max-lg:px-3">
                <th scope="rowgroup" className="text-left text-xs font-medium lg:px-2 xl:px-2.5">
                  {group.href ? <Link prefetch={false} href={group.href} className="inline-flex min-h-11 items-center hover:underline lg:min-h-9">{group.label}</Link>
                    : <span className="inline-flex min-h-11 items-center lg:min-h-9">{group.label}</span>}
                  <span className="ml-2 font-normal text-muted-foreground">{group.trades.length} trade{group.trades.length === 1 ? "" : "s"}</span>
                </th>
                <td colSpan={columns - 1} className={cn("font-medium tabular-nums lg:px-2 xl:px-2.5", pnlColor(group.pnl))}>
                  {group.key !== "open" && <><span className="sr-only">Realized </span>{fmt$(group.pnl)}</>}
                </td>
              </tr>
            )}
            <tr className="relative transition-colors hover:bg-muted/50 focus-within:bg-muted/50 max-lg:grid max-lg:grid-cols-[minmax(0,1fr)_auto] max-lg:gap-x-3 max-lg:px-3 max-lg:py-2.5">
              <Td className="max-lg:min-w-0 max-lg:px-0">
                <a href={`/trades/${t.id}${returnTo ? `?returnTo=${encodeURIComponent(returnTo)}` : ""}`} className="text-base font-semibold hover:underline after:absolute after:inset-0 after:content-[''] lg:after:hidden">
                  {t.ticker}
                </a>{" "}
                <span className="ml-1 text-xs text-muted-foreground lg:whitespace-nowrap">{t.instrument_type === "option" ? contractDetails(t) : "Stock"}</span>
                <p className="mt-0.5 text-xs text-muted-foreground lg:hidden">
                  <span>{account}</span> · <span className={cn(t.status === "open" && "text-foreground")}>{size}</span>
                  {t.status === "expired" ? " · expired" : held && t.status !== "open" ? ` · held ${held}` : ""}
                  {(t.status === "open" || sort != null) && ` · opened ${fmtDate(t.opened_at, thisYear)}`}
                </p>
              </Td>
              <Td num className="max-lg:px-0 max-lg:text-right">
                {t.realized_pnl == null && t.status === "open" ? <>
                  <span className="text-sm lg:hidden">{money(t.avg_entry_premium)}</span>
                  <span className="hidden text-muted-foreground/40 lg:inline">—</span>
                  <p className="text-xs text-muted-foreground lg:hidden">average cost</p>
                </> : <>
                  <span className={cn("text-base font-medium lg:whitespace-nowrap", pnlColor(t.realized_pnl))}>{fmt$(t.realized_pnl)}</span>
                  <p className={cn("text-xs lg:hidden", t.status === "open" ? "text-muted-foreground" : pnlColor(t.realized_pnl))}>
                    {t.status === "open" ? "from trims" : fmtPct(t.pnl_pct)}
                  </p>
                </>}
              </Td>
              {showAccount && (
                <Td wide>
                  <span className={cn(CHIP, "text-muted-foreground")}>{account}</span>
                </Td>
              )}
              <Td wide num><span className="whitespace-nowrap">{fmtDate(t.opened_at, thisYear)}</span></Td>
              <Td wide num><span className="whitespace-nowrap">{t.closed_at ? fmtDate(t.closed_at, thisYear) : <span className="text-muted-foreground/40">—</span>}</span></Td>
              <Td wide num>
                <span className="whitespace-nowrap">{size}{t.status === "open" && left != null && left !== t.contracts && <span className="text-xs text-muted-foreground"> of {quantity(t.contracts)}</span>}</span>
              </Td>
              <Td wide num>{money(t.avg_entry_premium)}</Td>
              <Td wide num>{t.avg_exit_premium != null ? money(t.avg_exit_premium) : <span className="text-muted-foreground/40">—</span>}</Td>
              <Td wide num><span className={pnlColor(t.pnl_pct)}>{fmtPct(t.pnl_pct)}</span></Td>
              <Td wide num><span className="whitespace-nowrap">{held ?? "—"}</span></Td>
              <Td wide><StatusBadge status={t.status} /></Td>
            </tr>
            </Fragment>
            );
          })}
        </tbody>
      </table>
      {sorted.length > shown && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-t px-4 py-3 text-xs text-muted-foreground">
          <span>Showing {shown.toLocaleString("en-US")} of {sorted.length.toLocaleString("en-US")} trades</span>
          <div className="flex gap-2">
            <button type="button" onClick={() => setShown((count) => count + PAGE)} className="rounded-md border px-3 py-1.5 font-medium text-foreground hover:bg-secondary">Show {Math.min(PAGE, sorted.length - shown)} more</button>
            <button type="button" onClick={() => setShown(sorted.length)} className="rounded-md px-3 py-1.5 hover:bg-secondary hover:text-foreground">Show all</button>
          </div>
        </div>
      )}
    </div>
  );
}
