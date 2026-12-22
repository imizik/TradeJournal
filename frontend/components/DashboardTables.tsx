"use client";

import { useState } from "react";
import { cn } from "@/lib/utils";
import type { Account, PositionQuote, Trade } from "@/lib/api";
import { computeUnrealizedPnl, formatHoldDuration, getCurrentMark, type OpenPositionRow } from "@/lib/dashboard";
import { contractDetails, money, quantity } from "@/lib/format";
import { accountLabel } from "@/lib/tradeFilters";

export type { OpenPositionMeta, OpenPositionRow } from "@/lib/dashboard";

type SortDir = "asc" | "desc";

type OpenSortKey =
  | "ticker"
  | "account"
  | "instrument_type"
  | "strike"
  | "option_type"
  | "expiration"
  | "qty_left"
  | "avg_cost"
  | "cost_left"
  | "current_price"
  | "underlying"
  | "unrealized_pnl"
  | "realized"
  | "opened_at"
  | "last_activity";

type ClosedSortKey =
  | "ticker"
  | "account"
  | "instrument_type"
  | "strike"
  | "option_type"
  | "expiration"
  | "realized_pnl"
  | "pnl_pct"
  | "hold_duration_mins"
  | "status";

function cmp(a: string | number | null, b: string | number | null, dir: SortDir): number {
  if (a == null && b == null) return 0;
  if (a == null) return 1;
  if (b == null) return -1;

  const result = a < b ? -1 : a > b ? 1 : 0;
  return dir === "asc" ? result : -result;
}

function pnlColor(val: number | null | undefined) {
  if (val == null) return "text-muted-foreground";
  return val >= 0 ? "text-emerald-400" : "text-red-400";
}

const fmt$ = (val: number | null | undefined) => money(val, { signed: true, cents: false });
const fmtMoney = (val: number | null | undefined) => money(val);

function fmtPct(val: number | null | undefined) {
  if (val == null) return "-";
  return `${val >= 0 ? "+" : ""}${(val * 100).toFixed(1)}%`;
}

const fmtQty = quantity;

function fmtDateShort(val: string | null | undefined) {
  if (!val) return "-";
  // Journal timestamps carry New York wall dates; option expirations are
  // calendar dates. Neither date may shift with the server/browser timezone.
  return new Date(`${val.slice(0, 10)}T12:00:00Z`).toLocaleDateString("en-US", { timeZone: "UTC" });
}

function fmtOptionType(val: string | null | undefined) {
  if (!val) return <span className="text-muted-foreground/40">-</span>;
  return <span className="uppercase">{val}</span>;
}

const CHIP = "inline-flex h-[22px] items-center whitespace-nowrap rounded-md bg-secondary px-2 text-[11.5px] font-medium";

function StatusBadge({ status }: { status: Trade["status"] }) {
  return <span className={cn(CHIP, status === "open" ? "text-foreground" : "text-muted-foreground")}>{status}</span>;
}

function AccountBadge({ accountMap, accountId }: { accountMap: Record<string, Account>; accountId: string }) {
  return <span className={cn(CHIP, "text-muted-foreground max-lg:h-auto max-lg:whitespace-normal max-lg:break-words")}>{accountLabel(accountMap[accountId], Object.values(accountMap))}</span>;
}

function SortIcon({ active, dir }: { active: boolean; dir: SortDir }) {
  if (!active) return <span aria-hidden className="ml-1 text-xs text-muted-foreground/60">↕</span>;
  return <span aria-hidden className="ml-1 text-xs">{dir === "asc" ? "↑" : "↓"}</span>;
}

/** One account in the rows: its badge on every row says nothing, so the column goes. */
const oneAccount = (accountIds: string[]) => new Set(accountIds).size <= 1;

function Th<K extends string>({
  children,
  sortKey,
  currentSort,
  dir,
  onSort,
  wide,
}: {
  children: React.ReactNode;
  sortKey: K;
  currentSort: K | null;
  dir: SortDir;
  onSort: (key: K) => void;
  wide?: boolean;
}) {
  return (
    <th
      className={cn(
        "whitespace-nowrap text-left font-medium",
        // Phones keep the few columns worth reading at a glance; the ticker
        // still opens the trade for everything else.
        wide && "hidden lg:table-cell"
      )}
      aria-sort={currentSort === sortKey ? (dir === "asc" ? "ascending" : "descending") : undefined}
    >
      <button type="button" onClick={() => onSort(sortKey)} className="min-h-11 w-full px-2 text-left hover:text-foreground lg:min-h-8 lg:px-4">
        {children}<SortIcon active={currentSort === sortKey} dir={dir} />
      </button>
    </th>
  );
}

function Td({ children, wide, num }: { children: React.ReactNode; wide?: boolean; num?: boolean }) {
  return <td className={cn("px-2 py-3 lg:px-4", wide && "hidden lg:table-cell", num && "tabular-nums")}>{children}</td>;
}

function getOpenSortVal(
  { trade, meta }: OpenPositionRow,
  key: OpenSortKey,
  accountMap: Record<string, Account>,
  quotes: Record<string, PositionQuote>,
): string | number | null {
  switch (key) {
    case "ticker":
      return trade.ticker;
    case "account":
      return accountMap[trade.account_id]?.name ?? null;
    case "instrument_type":
      return trade.instrument_type;
    case "strike":
      return trade.strike;
    case "option_type":
      return trade.option_type;
    case "expiration":
      return trade.expiration;
    case "qty_left":
      return meta.qtyLeft;
    case "avg_cost":
      return meta.avgCostLeft;
    case "cost_left":
      return meta.capitalLeft;
    case "current_price":
      return getCurrentMark(trade, quotes[trade.id]);
    case "underlying":
      return trade.instrument_type === "option" ? quotes[trade.id]?.underlying_price ?? null : null;
    case "unrealized_pnl":
      return computeUnrealizedPnl(trade, meta, quotes[trade.id]);
    case "realized":
      return meta.realizedSoFar;
    case "opened_at":
      return trade.opened_at;
    case "last_activity":
      return meta.lastActivityAt;
  }
}

function getClosedSortVal(
  trade: Trade,
  key: ClosedSortKey,
  accountMap: Record<string, Account>,
): string | number | null {
  switch (key) {
    case "ticker":
      return trade.ticker;
    case "account":
      return accountMap[trade.account_id]?.name ?? null;
    case "instrument_type":
      return trade.instrument_type;
    case "strike":
      return trade.strike;
    case "option_type":
      return trade.option_type;
    case "expiration":
      return trade.expiration;
    case "realized_pnl":
      return trade.realized_pnl;
    case "pnl_pct":
      return trade.pnl_pct;
    case "hold_duration_mins":
      return trade.hold_duration_mins;
    case "status":
      return trade.status;
  }
}

export function OpenPositionsTable({
  rows,
  accountMap,
  quotes = {},
  today,
  compact = false,
}: {
  rows: OpenPositionRow[];
  accountMap: Record<string, Account>;
  quotes?: Record<string, PositionQuote>;
  /** New York's date (YYYY-MM-DD): an option expiring on it is flagged. */
  today?: string;
  compact?: boolean;
}) {
  // Biggest unrealized losers first: the positions that need a decision.
  const [sort, setSort] = useState<{ key: OpenSortKey; dir: SortDir } | null>({ key: "unrealized_pnl", dir: "asc" });
  const showAccount = !oneAccount(rows.map(({ trade }) => trade.account_id));

  function handleSort(key: OpenSortKey) {
    setSort((prev) =>
      prev?.key === key
        ? { key, dir: prev.dir === "asc" ? "desc" : "asc" }
        : { key, dir: "asc" },
    );
  }

  const sorted =
    sort == null
      ? rows
      : [...rows].sort((a, b) =>
          cmp(
            getOpenSortVal(a, sort.key, accountMap, quotes),
            getOpenSortVal(b, sort.key, accountMap, quotes),
            sort.dir,
          ),
        );

  function thProps(key: OpenSortKey, wide = false) {
    return {
      sortKey: key,
      currentSort: sort?.key ?? null,
      dir: sort?.dir ?? "asc",
      onSort: handleSort,
      wide,
    };
  }

  return (
    <div className={cn("overflow-x-auto rounded-lg border bg-card", compact && "lg:[&_td]:px-1.5 lg:[&_th_button]:px-1.5 lg:[&_tr>:first-child]:pl-3 lg:[&_tr>:last-child]:pr-3")}>
      <table className={cn("w-full text-sm tabular-nums max-lg:table-fixed", !compact && "lg:min-w-[1280px]")}>
        <thead className="border-b bg-secondary/60 text-xs font-medium text-muted-foreground">
          <tr className="max-lg:flex max-lg:justify-around max-lg:[&_button]:px-1 max-lg:[&_th]:whitespace-normal">
            <Th {...thProps("ticker")}>Ticker</Th>
            {showAccount && <Th {...thProps("account", true)}>Account</Th>}
            {!compact && <Th {...thProps("instrument_type", true)}>Instrument</Th>}
            <Th {...thProps("strike", true)}>Strike</Th>
            <Th {...thProps("option_type", true)}>Type</Th>
            <Th {...thProps("expiration", true)}>Expiry</Th>
            <Th {...thProps("qty_left")}>Qty Left</Th>
            {!compact && <Th {...thProps("avg_cost", true)}>Remaining Avg Cost</Th>}
            {!compact && <Th {...thProps("cost_left", true)}>Entry Value Left</Th>}
            <Th {...thProps("current_price")}>Mark</Th>
            {!compact && <Th {...thProps("underlying", true)}>Stock</Th>}
            <Th {...thProps("unrealized_pnl")}>Unreal. P&amp;L</Th>
            {!compact && <Th {...thProps("realized", true)}>Realized</Th>}
            {!compact && <Th {...thProps("opened_at", true)}>Opened</Th>}
            {!compact && <Th {...thProps("last_activity", true)}>Last Activity</Th>}
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {sorted.map(({ trade, meta }) => {
            const quote = quotes[trade.id];
            const currentMark = getCurrentMark(trade, quote);
            const unrealizedPnl = computeUnrealizedPnl(trade, meta, quote);
            const expiresToday = trade.instrument_type === "option" && !!today && trade.expiration?.slice(0, 10) === today;

            return (
              <tr key={trade.id} className="hover:bg-muted/50 max-lg:grid max-lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] max-lg:break-words max-lg:gap-y-1 max-lg:p-3">
                <td className="lg:px-4 lg:py-3">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <a href={`/trades/${trade.id}`} className="text-base font-semibold hover:underline relative after:absolute after:-inset-y-3.5 after:-inset-x-1 after:content-[''] lg:after:hidden">
                      {trade.ticker}
                    </a>
                    {expiresToday && (
                      <span className="inline-flex h-[22px] items-center whitespace-nowrap rounded-md bg-primary/15 px-2 text-[11.5px] font-medium text-primary">
                        Expires today
                      </span>
                    )}
                  </div>
                  {trade.instrument_type === "option" && <p className="text-xs text-muted-foreground lg:hidden">
                    {contractDetails(trade)}
                  </p>}
                </td>
                <td className={cn("col-start-1 row-start-2 text-xs lg:px-4 lg:py-3", !showAccount && "lg:hidden")}>
                  <AccountBadge accountMap={accountMap} accountId={trade.account_id} />
                </td>
                {!compact && <Td wide>
                  <span className="capitalize">{trade.instrument_type}</span>
                </Td>}
                <Td wide num>
                  {trade.strike != null ? fmtMoney(trade.strike) : <span className="text-muted-foreground/40">-</span>}
                </Td>
                <Td wide>{fmtOptionType(trade.option_type)}</Td>
                <Td wide num>
                  {trade.expiration ? fmtDateShort(trade.expiration) : <span className="text-muted-foreground/40">-</span>}
                </Td>
                <td className="col-span-2 row-start-3 lg:px-4 lg:py-3">
                  {meta.avgCostLeft != null ? <>
                    <span className="font-medium">{fmtQty(meta.qtyLeft)}<span className="lg:hidden"> left</span></span>
                    <span className="text-xs text-muted-foreground lg:block lg:whitespace-nowrap">
                      <span className="lg:hidden"> · </span>{fmtQty(meta.openedQty)} opened{meta.exitedQty > 0 && ` · ${fmtQty(meta.exitedQty)} trimmed`}
                    </span>
                  </> : "Remaining unavailable"}
                </td>
                {!compact && <Td wide num>{fmtMoney(meta.avgCostLeft)}</Td>}
                {!compact && <Td wide num>{fmtMoney(meta.capitalLeft)}</Td>}
                <td className="col-start-2 row-start-2 max-lg:text-right max-lg:text-xs max-lg:text-muted-foreground lg:px-4 lg:py-3">
                  <span className="lg:hidden">Mark </span>{fmtMoney(currentMark)}
                </td>
                {!compact && <Td wide num>
                  {trade.instrument_type === "option" && quote?.underlying_price != null
                    ? <span className="text-muted-foreground">{fmtMoney(quote.underlying_price)}</span>
                    : <span className="text-muted-foreground/40">—</span>}
                </Td>}
                <td className="col-start-2 row-start-1 max-lg:text-right lg:px-4 lg:py-3">
                  <div className="text-xs text-muted-foreground lg:hidden">Unrealized P&amp;L</div>
                  {unrealizedPnl != null ? (
                    <span className={cn("text-base font-medium tabular-nums", pnlColor(unrealizedPnl))}>{fmt$(unrealizedPnl)}</span>
                  ) : (
                    <span className="text-muted-foreground/40">—</span>
                  )}
                </td>
                {!compact && <Td wide num>
                  <span className={pnlColor(meta.realizedSoFar)}>{fmt$(meta.realizedSoFar)}</span>
                </Td>}
                {!compact && <Td wide num>{fmtDateShort(trade.opened_at)}</Td>}
                {!compact && <Td wide num>{fmtDateShort(meta.lastActivityAt)}</Td>}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function RecentClosedTable({
  trades,
  accountMap,
}: {
  trades: Trade[];
  accountMap: Record<string, Account>;
}) {
  const [sort, setSort] = useState<{ key: ClosedSortKey; dir: SortDir } | null>(null);
  const showAccount = !oneAccount(trades.map((trade) => trade.account_id));

  function handleSort(key: ClosedSortKey) {
    setSort((prev) =>
      prev?.key === key
        ? { key, dir: prev.dir === "asc" ? "desc" : "asc" }
        : { key, dir: "asc" },
    );
  }

  const sorted =
    sort == null
      ? trades
      : [...trades].sort((a, b) =>
          cmp(getClosedSortVal(a, sort.key, accountMap), getClosedSortVal(b, sort.key, accountMap), sort.dir),
        );

  function thProps(key: ClosedSortKey, wide = false) {
    return {
      sortKey: key,
      currentSort: sort?.key ?? null,
      dir: sort?.dir ?? "asc",
      onSort: handleSort,
      wide,
    };
  }

  return (
    <div className="overflow-x-auto rounded-lg border bg-card">
      <table className="w-full text-sm">
        <thead className="border-b text-xs font-medium text-muted-foreground">
          <tr>
            <Th {...thProps("ticker")}>Ticker</Th>
            {showAccount && <Th {...thProps("account", true)}>Account</Th>}
            <Th {...thProps("instrument_type", true)}>Instrument</Th>
            <Th {...thProps("strike", true)}>Strike</Th>
            <Th {...thProps("option_type", true)}>Type</Th>
            <Th {...thProps("expiration", true)}>Expiry</Th>
            <Th {...thProps("realized_pnl")}>P&amp;L</Th>
            <Th {...thProps("pnl_pct", true)}>P&amp;L %</Th>
            <Th {...thProps("hold_duration_mins", true)}>Hold</Th>
            <Th {...thProps("status")}>Status</Th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {sorted.length === 0 && (
            <tr>
              <td colSpan={showAccount ? 10 : 9} className="px-4 py-8 text-center text-muted-foreground">
                No closed trades yet.
              </td>
            </tr>
          )}
          {sorted.map((trade) => (
            <tr key={trade.id} className="hover:bg-muted/50">
              <Td>
                <a href={`/trades/${trade.id}`} className="font-semibold hover:underline relative after:absolute after:-inset-y-3.5 after:-inset-x-1 after:content-[''] lg:after:hidden">
                  {trade.ticker}
                </a>
                <div className="text-xs text-muted-foreground lg:hidden">
                  {trade.instrument_type === "option" && <p>{contractDetails(trade)}</p>}
                  {accountLabel(accountMap[trade.account_id], Object.values(accountMap))}
                </div>
              </Td>
              {showAccount && (
                <Td wide>
                  <AccountBadge accountMap={accountMap} accountId={trade.account_id} />
                </Td>
              )}
              <Td wide>
                <span className="capitalize">{trade.instrument_type}</span>
              </Td>
              <Td wide num>
                {trade.strike != null ? fmtMoney(trade.strike) : <span className="text-muted-foreground/40">-</span>}
              </Td>
              <Td wide>{fmtOptionType(trade.option_type)}</Td>
              <Td wide num>
                {trade.expiration ? fmtDateShort(trade.expiration) : <span className="text-muted-foreground/40">-</span>}
              </Td>
              <Td num>
                <span className={pnlColor(trade.realized_pnl)}>{fmt$(trade.realized_pnl)}</span>
              </Td>
              <Td wide num>
                <span className={pnlColor(trade.pnl_pct)}>{fmtPct(trade.pnl_pct)}</span>
              </Td>
              <Td wide num>{formatHoldDuration(trade.hold_duration_mins)}</Td>
              <Td>
                <StatusBadge status={trade.status} />
              </Td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
