import Link from "next/link";
import { api } from "@/lib/serverApi";
import type { Account } from "@/lib/api";
import TradesTable from "@/components/TradesTable";
import TradesTickerInput from "@/components/TradesTickerInput";
import { newYorkToday } from "@/lib/format";
import { accountLabel, filterTradesByAccount } from "@/lib/tradeFilters";
import { recordedSize } from "@/lib/dashboard";

export default async function TradesPage({
  searchParams,
}: {
  searchParams: Promise<{ status?: string; ticker?: string | string[]; account?: string; account_id?: string; type?: string }>;
}) {
  const p = await searchParams;
  const qp = new URLSearchParams();
  if (p.status) qp.set("status", p.status);
  const rawTicker = Array.isArray(p.ticker) ? p.ticker[0] : p.ticker;
  const ticker = rawTicker?.trim().toUpperCase();
  if (ticker) qp.set("ticker", ticker);

  const [allTrades, accounts] = await Promise.all([
    api.trades(qp.toString()),
    api.accounts(),
  ]);
  const accountMap = Object.fromEntries(accounts.map((a: Account) => [a.id, a]));

  // Client-side type + account filters (not in API yet — filter here)
  const scopedTrades = filterTradesByAccount(allTrades, accountMap, p.account_id, p.account);
  const trades = p.type && p.type !== "all" ? scopedTrades.filter((t) => t.instrument_type === p.type) : scopedTrades;
  const open = trades.filter(t => t.status === "open");
  const fills = open.length ? await api.bulkTradeFills(open.map(t => t.id)).catch(() => null) : null;
  const remaining = Object.fromEntries(open.map(t => [t.id, recordedSize(t, fills?.[t.id] ?? [])?.left ?? null]));

  function filterUrl(overrides: Record<string, string>) {
    const sp = new URLSearchParams({
      status: p.status ?? "all",
      account: p.account ?? "all",
      type: p.type ?? "all",
      ...(p.account_id ? { account_id: p.account_id } : {}),
      ...overrides,
    });
    // Clean "all" values to keep URLs tidy
    ["status", "account", "type"].forEach((k) => { if (sp.get(k) === "all") sp.delete(k); });
    if (sp.get("account_id")) sp.delete("account");
    if (sp.get("account") === "") sp.delete("account");
    if (!sp.get("account_id")) sp.delete("account_id");
    if (ticker && overrides.ticker !== "") sp.set("ticker", ticker);
    const s = sp.toString();
    return `/trades${s ? `?${s}` : ""}`;
  }

  return (
    <div className="min-w-0 space-y-3 md:space-y-5">
      <form action="/trades" method="get" className="space-y-3" aria-label="Search trades">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <h1 className="journal-title">Trades</h1>
            <span className="rounded-md border bg-card px-2 py-0.5 text-sm tabular-nums text-muted-foreground">{trades.length.toLocaleString("en-US")}</span>
          </div>
          <TradesTickerInput initial={ticker ?? ""} />
        </div>
        {p.status && <input type="hidden" name="status" value={p.status} />}
        {p.account && <input type="hidden" name="account" value={p.account} />}
        {p.account_id && <input type="hidden" name="account_id" value={p.account_id} />}
        {p.type && <input type="hidden" name="type" value={p.type} />}
        <div role="group" aria-label="Status" className="flex gap-3 border-b md:gap-7">
          {["all", "open", "closed", "expired"].map((s) => (
            <a key={s} href={filterUrl({ status: s })} aria-current={(p.status ?? "all") === s ? "true" : undefined}
              className="inline-flex min-h-11 items-center justify-center border-b-2 border-transparent px-1 text-sm font-medium capitalize text-muted-foreground hover:text-foreground aria-[current=true]:border-primary aria-[current=true]:text-primary max-sm:flex-1">{s}</a>
          ))}
          {filterUrl({}) !== "/trades" && <Link href="/trades" className="ml-auto inline-flex min-h-11 items-center text-xs text-muted-foreground hover:text-foreground">Reset</Link>}
        </div>
        <div className="flex flex-wrap gap-x-5 gap-y-0.5">
          <FilterGroup label="Account">
            <FilterPill href={filterUrl({ account: "all", account_id: "" })} active={!p.account_id && (!p.account || p.account === "all")}>All</FilterPill>
            {accounts.map((a) => (
              <FilterPill key={a.id} href={filterUrl({ account: "", account_id: a.id })}
                active={p.account_id ? p.account_id === a.id : p.account === a.type}>{accountLabel(a, accounts)}</FilterPill>
            ))}
          </FilterGroup>
          <FilterGroup label="Type">
            {["all", "option", "stock"].map((t) => (
              <FilterPill key={t} href={filterUrl({ type: t })}
                active={(p.type ?? "all") === t}>{t}</FilterPill>
            ))}
          </FilterGroup>
        </div>
      </form>

      <TradesTable returnTo={filterUrl({}) === "/trades" ? undefined : filterUrl({})} trades={trades} accountMap={accountMap}
        remaining={remaining} thisYear={Number(newYorkToday().slice(0, 4))} />
    </div>
  );
}

function FilterGroup({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div role="group" aria-label={label} className="flex max-w-full flex-wrap items-center gap-1">
      <span className="journal-caption mr-1 w-14 sm:w-auto">{label}</span>
      {children}
    </div>
  );
}

/** A filter chip; the link is taller than the chip so it stays easy to tap. */
function FilterPill({ href, active, children }: { href: string; active: boolean; children: React.ReactNode }) {
  return (
    <a href={href} aria-current={active ? "true" : undefined} className="group inline-flex min-h-11 min-w-0 items-center sm:min-h-9">
      <span className={`min-w-0 break-words rounded-lg px-2.5 py-1.5 text-[13px] font-medium capitalize transition-colors ${
        active ? "bg-secondary text-foreground ring-1 ring-inset ring-foreground/10" : "text-muted-foreground group-hover:bg-card group-hover:text-foreground"
      }`}>{children}</span>
    </a>
  );
}
