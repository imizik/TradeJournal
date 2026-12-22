import type { Account, Fill, FillMarketContext, PositionQuote, Trade } from "@/lib/api";
import { formatHoldDuration, getCurrentMark, isEntryFill, type OpenPositionMeta } from "@/lib/dashboard";
import { contractDetails, fmtDate, money, quantity, sideLabel, wallClockET } from "@/lib/format";
import { accountLabel } from "@/lib/tradeFilters";

export type DayTrade = {
  trade: Trade;
  fills: Fill[];
  meta: OpenPositionMeta;
  quote: PositionQuote | undefined;
  unrealized: number | null;
};

const CHIP = "inline-flex h-[22px] items-center whitespace-nowrap rounded-md bg-secondary px-2 text-[11.5px] font-medium text-muted-foreground";
const AMBER_CHIP = "inline-flex h-[22px] items-center whitespace-nowrap rounded-md bg-primary/15 px-2 text-[11.5px] font-medium text-primary";

/** Green up, red down, and plain for zero (a figure that rounds to $0.00 is not a gain). */
export function pnlTone(value: number | null | undefined) {
  if (value == null || Math.abs(value) < 0.005) return "text-muted-foreground";
  return value > 0 ? "text-emerald-400" : "text-red-400";
}

/** One row per trade the day opened or closed, with that trade's fills folded inside it. */
export default function DayTrades({ rows, day, accounts, contexts }: {
  rows: DayTrade[];
  day: string;
  accounts: Account[];
  contexts: Record<string, FillMarketContext>;
}) {
  return (
    <ul className="divide-y divide-border border-t">
      {rows.map((row) => <DayTradeRow key={row.trade.id} row={row} day={day} accounts={accounts} contexts={contexts} />)}
    </ul>
  );
}

function DayTradeRow({ row: { trade, fills, meta, quote, unrealized }, day, accounts, contexts }: {
  row: DayTrade; day: string; accounts: Account[]; contexts: Record<string, FillMarketContext>;
}) {
  const returnTo = encodeURIComponent(`/daily/${day}`);
  const open = trade.status === "open";
  const openedBefore = trade.opened_at.slice(0, 10) !== day;
  const closedLater = !open && trade.closed_at?.slice(0, 10) !== day;
  const thisYear = Number(day.slice(0, 4));
  const unit = trade.instrument_type === "stock" ? "share" : "contract";
  const count = (value: number) => `${quantity(value)} ${unit}${value === 1 ? "" : "s"}`;
  const mark = getCurrentMark(trade, quote);
  // A stored option price is per contract; a quote is per share.
  const markPrice = mark == null ? null : trade.instrument_type === "option" ? mark * 100 : mark;

  const size = !open ? count(trade.contracts)
    : meta.avgCostLeft == null ? "Remaining size unavailable"
    : meta.exitedQty > 0 ? `${quantity(meta.qtyLeft)} left · ${quantity(meta.openedQty)} opened · ${quantity(meta.exitedQty)} trimmed`
    : count(meta.qtyLeft);
  const prices = [
    `in ${money(trade.avg_entry_premium)}`,
    trade.avg_exit_premium != null && `out ${money(trade.avg_exit_premium)}`,
    open && markPrice != null && `now ${money(markPrice)}`,
    open && trade.instrument_type === "option" && quote?.underlying_price != null && `${trade.ticker} at ${money(quote.underlying_price)}`,
  ].filter(Boolean).join(", ");
  const when = [
    openedBefore && `opened ${fmtDate(trade.opened_at, thisYear)}`,
    closedLater && trade.closed_at && `${trade.status} ${fmtDate(trade.closed_at, thisYear)}`,
    !open && trade.hold_duration_mins != null && `held ${formatHoldDuration(trade.hold_duration_mins)}`,
  ].filter(Boolean).join(" · ");

  return (
    <li className="px-3.5 pt-3">
      <div className="relative flex items-start justify-between gap-3">
        <div className="min-w-0">
          <a href={`/trades/${trade.id}?returnTo=${returnTo}`} className="font-semibold hover:underline after:absolute after:inset-0">{trade.ticker}</a>
          <span className="ml-2 text-sm text-muted-foreground">{trade.instrument_type === "stock" ? "Stock" : contractDetails(trade)}</span>
          <p className="mt-0.5 text-xs text-muted-foreground">
            <span>{accountLabel(accounts.find((account) => account.id === trade.account_id), accounts)}</span>
            {trade.status !== "closed" && <span className={open ? "text-primary" : ""}> · {trade.status}</span>}
            {" · "}<span>{size}</span>
            <span className="max-md:hidden"> · </span>
            <span className="max-md:mt-0.5 max-md:block">{prices}{when && ` · ${when}`}</span>
          </p>
        </div>
        <div className="shrink-0 text-right tabular-nums">
          {open ? <>
            {unrealized != null && <>
              <p className={`font-medium ${pnlTone(unrealized)}`}>{money(unrealized, { signed: true })}</p>
              <p className="text-xs text-muted-foreground">Unrealized now</p>
            </>}
            {trade.realized_pnl != null && <p className="text-xs text-muted-foreground">
              Trimmed <span className={pnlTone(trade.realized_pnl)}>{money(trade.realized_pnl, { signed: true })}</span>
            </p>}
            {unrealized == null && trade.realized_pnl == null && <p className="text-xs text-muted-foreground">{mark == null ? "No live price" : "Cost unknown"}</p>}
          </> : <>
            <p className={`font-medium ${closedLater ? "text-muted-foreground" : pnlTone(trade.realized_pnl)}`}>{money(trade.realized_pnl, { signed: true })}</p>
            {closedLater ? trade.closed_at && <p className="text-xs text-muted-foreground">counts {fmtDate(trade.closed_at, thisYear)}</p> : trade.pnl_pct != null && <p className={`text-xs ${pnlTone(trade.realized_pnl)}`}>
              {trade.pnl_pct > 0 ? "+" : ""}{(trade.pnl_pct * 100).toFixed(1)}%
            </p>}
          </>}
        </div>
      </div>
      {fills.length === 0 ? <div className="pb-3" /> : <details className="group">
        <summary className="flex min-h-11 cursor-pointer items-center text-xs text-muted-foreground hover:text-foreground md:min-h-9">
          <span aria-hidden className="mr-1.5 inline-block transition-transform group-open:rotate-90">›</span>
          {fills.length} fill{fills.length === 1 ? "" : "s"}
        </summary>
        <ul className="mb-3 divide-y divide-border rounded-lg border bg-background/40">
          {fills.map((fill) => <li key={fill.id}><FillLine fill={fill} context={contexts[fill.id] ?? null} returnTo={returnTo} /></li>)}
        </ul>
      </details>}
    </li>
  );
}

function FillLine({ fill, context, returnTo }: { fill: Fill; context: FillMarketContext | null; returnTo: string }) {
  const flags = context ? activeFlags(context) : [];
  const chips = [...fillChips(fill), ...contextChips(context)];
  return (
    <a href={`/fills/${fill.id}?returnTo=${returnTo}`} className="block px-3 py-2.5 transition-colors hover:bg-muted/50">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
        <span className="font-medium tabular-nums">
          <span className={isEntryFill(fill) ? "" : "text-muted-foreground"}>{sideLabel(fill.side)}</span> {quantity(fill.contracts)} @ {money(fill.price)}
        </span>
        <span className="text-xs tabular-nums text-muted-foreground">{money(fill.contracts * fill.price)} total</span>
        <span className="text-xs tabular-nums text-muted-foreground">{wallClockET(fill.executed_at, { year: true, seconds: true })}</span>
        {flags.map((flag) => <span key={flag.label} className={flag.warn ? AMBER_CHIP : CHIP}>{flag.label}</span>)}
      </div>
      {chips.length > 0 && <div className="mt-2 flex flex-wrap gap-1.5">
        {chips.map((chip) => <span key={chip.label} className={CHIP}>{chip.label}<span className="ml-1 tabular-nums text-foreground">{chip.value}</span></span>)}
      </div>}
    </a>
  );
}

function fillChips(fill: Fill) {
  const chips: { label: string; value: string }[] = [];
  const add = (label: string, value: number | null | undefined, show: (value: number) => string) => {
    if (value != null) chips.push({ label, value: show(value) });
  };
  const usd = (value: number) => money(value);
  add("Underlying", fill.underlying_price_at_fill, usd);
  add("VWAP", fill.vwap_at_fill, usd);
  add("IV", fill.iv_at_fill, (value) => `${(value * 100).toFixed(1)}%`);
  add("Delta", fill.delta_at_fill, (value) => value.toFixed(2));
  add("Gamma", fill.gamma_at_fill, (value) => value.toFixed(4));
  add("Theta", fill.theta_at_fill, (value) => value.toFixed(4));
  add("Vega", fill.vega_at_fill, (value) => value.toFixed(4));
  add("RSI", fill.rsi_14_at_fill, (value) => value.toFixed(1));
  add("MACD", fill.macd_at_fill, (value) => value.toFixed(3));
  add("Signal", fill.macd_signal_at_fill, (value) => value.toFixed(3));
  add("EMA 9h", fill.ema_9h_at_fill, usd);
  add("EMA 9d", fill.ema_9_at_fill, usd);
  add("EMA 20d", fill.ema_20_at_fill, usd);
  add("SMA 20d", fill.sma_20_at_fill, usd);
  add("SMA 50d", fill.sma_50_at_fill, usd);
  return chips;
}

function contextChips(ctx: FillMarketContext | null) {
  if (!ctx) return [];
  const chips: { label: string; value: string }[] = [];
  const pct = (value: number) => `${value >= 0 ? "+" : ""}${value.toFixed(2)}%`;
  if (ctx.entry_vs_vwap_pct != null) chips.push({ label: "vs VWAP", value: pct(ctx.entry_vs_vwap_pct) });
  if (ctx.simple_relative_volume != null) chips.push({ label: "RVOL", value: `${ctx.simple_relative_volume.toFixed(2)}x` });
  if (ctx.entry_rsi_14 != null) chips.push({ label: "RSI (minute bars)", value: ctx.entry_rsi_14.toFixed(1) });
  if (ctx.entry_gap_pct != null) chips.push({ label: "Gap", value: pct(ctx.entry_gap_pct) });
  if (ctx.entry_day_range_used_pct != null) chips.push({ label: "Range used", value: `${ctx.entry_day_range_used_pct.toFixed(1)}%` });
  return chips;
}

/** Entry patterns worth a tag, the ones to watch out for first. */
const FLAGS: { key: keyof FillMarketContext; label: string; warn?: boolean }[] = [
  { key: "is_chase_entry", label: "Chase", warn: true },
  { key: "is_late_move", label: "Late move", warn: true },
  { key: "is_near_resistance_on_call_entry", label: "Near resistance", warn: true },
  { key: "is_near_support_on_put_entry", label: "Near support", warn: true },
  { key: "is_trend_aligned", label: "Trend aligned" },
  { key: "is_vwap_reclaim", label: "VWAP reclaim" },
  { key: "is_opening_range_breakout", label: "Opening range breakout" },
  { key: "is_premarket_breakout", label: "Pre-market breakout" },
];

function activeFlags(ctx: FillMarketContext): { label: string; warn?: boolean }[] {
  return [
    ...FLAGS.filter((flag) => ctx[flag.key] === 1),
    ...(ctx.is_overnight === 1 ? [{ label: "Outside regular hours" }] : []),
  ];
}

/** How the day's entries looked together: only the patterns that happened, as "2 of 5". Nothing when none did. */
export function EntryPatterns({ rows, contexts }: { rows: DayTrade[]; contexts: Record<string, FillMarketContext> }) {
  const entries = rows.flatMap((row) => row.fills).filter(isEntryFill)
    .map((fill) => contexts[fill.id]).filter(Boolean) as FillMarketContext[];
  const seen = FLAGS.map((flag) => ({ ...flag, count: entries.filter((ctx) => ctx[flag.key] === 1).length })).filter((flag) => flag.count > 0);
  if (!seen.length) return null;
  return (
    <div className="flex flex-wrap items-center gap-1.5 border-t px-3.5 py-3">
      <span className="mr-1 text-xs text-muted-foreground">Entries</span>
      {seen.map((flag) => <span key={flag.label} className={flag.warn ? AMBER_CHIP : CHIP}>
        {flag.label}<span className="ml-1.5 tabular-nums">{flag.count} of {entries.length}</span>
      </span>)}
    </div>
  );
}
