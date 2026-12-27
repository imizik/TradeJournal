import Link from "next/link";
import { ArrowLeft, ChevronLeft, ChevronRight } from "lucide-react";
import { requireAccess } from "@/lib/accessServer";
import DayTrades, { EntryPatterns, pnlTone, type DayTrade } from "@/components/DayTrades";
import DayReviewWorkflow from "@/components/DayReviewWorkflow";
import ReviewMyWeek from "@/components/copilot/ReviewMyWeek";
import JoDay from "@/components/JoDay";
import PracticeRoutine from "@/components/PracticeRoutine";
import { api } from "@/lib/serverApi";
import type { FillMarketContext, PositionQuote, Trade } from "@/lib/api";
import { realizedOn } from "@/lib/dashboardSummary";
import { money, newYorkToday } from "@/lib/format";
import { buildOpenPositionMeta, computeUnrealizedPnl } from "@/lib/dashboard";

function dateKey(value: string | null | undefined) {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function formatDate(value: string) {
  return new Date(`${value}T12:00:00`).toLocaleDateString(undefined, {
    weekday: "short",
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

/** The neighbouring weekday, so the arrows skip weekends without a calendar lookup. */
function shiftWeekday(day: string, step: 1 | -1) {
  const date = new Date(`${day}T12:00:00Z`);
  do date.setUTCDate(date.getUTCDate() + step);
  while (date.getUTCDay() === 0 || date.getUTCDay() === 6);
  return date.toISOString().slice(0, 10);
}

/** The week's Monday when ``day`` is a Friday (the week's last trading day), so its review can name the week. */
function fridaysMonday(day: string | null) {
  if (!day) return null;
  const date = new Date(`${day}T12:00:00Z`);
  if (date.getUTCDay() !== 5) return null;
  date.setUTCDate(date.getUTCDate() - 4);
  return date.toISOString().slice(0, 10);
}

/** Trims on a position still open: in Marked P&L, but in no day's realized P&L until the position closes. */
const openTrim = (trade: Trade) => trade.status === "open" ? trade.realized_pnl ?? 0 : 0;

function tradeActivityKeys(trade: Trade) {
  return [dateKey(trade.opened_at), dateKey(trade.closed_at)].filter(Boolean) as string[];
}

export default async function DailyReviewDayPage({ params }: { params: Promise<{ day: string }> }) {
  const access = await requireAccess();
  if (!access.owner && !access.grants.journal_read) return <PracticeRoutine day={(await params).day} />;
  const { day } = await params;
  const [trades, accounts] = await Promise.all([api.trades(), api.accounts()]);
  const selectedDay = dateKey(`${day}T12:00:00`);

  const selectedTrades = selectedDay
    ? trades.filter((trade) => tradeActivityKeys(trade).includes(selectedDay))
    : [];

  const optionPositions = selectedTrades
    .filter((trade) => trade.instrument_type === "option" && trade.expiration && trade.strike != null && trade.option_type)
    .map((trade) => ({
      ticker: trade.ticker,
      expiration: trade.expiration!,
      strike: trade.strike!,
      option_type: trade.option_type!,
    }));

  const stockTickers = [
    ...new Set(selectedTrades.filter((trade) => trade.instrument_type === "stock").map((trade) => trade.ticker)),
  ];

  const [tradeFillEntries, optionQuotes, stockQuotes, savedDailyReview, dayJournal] = await Promise.all([
    Promise.all(selectedTrades.map(async (trade) => [trade.id, await api.tradeFills(trade.id)] as const)),
    optionPositions.length ? api.positionQuotes(optionPositions) : Promise.resolve([] as PositionQuote[]),
    stockTickers.length ? api.stockQuotes(stockTickers) : Promise.resolve({} as Record<string, number | null>),
    selectedDay ? api.dailyReview(selectedDay) : Promise.resolve(null),
    selectedDay && access.owner ? api.dayJournal(selectedDay).catch(() => null) : Promise.resolve(null),
  ]);

  const fillsByTradeId = Object.fromEntries(tradeFillEntries);

  // Fetch Alpaca context for all fills in one batch
  const allFillIds = Object.values(fillsByTradeId).flat().map((f) => f.id);
  const alpacaContexts: Record<string, FillMarketContext> = allFillIds.length
    ? await api.bulkFillMarketContext(allFillIds).catch(() => ({}))
    : {};
  const quotesByTradeId: Record<string, PositionQuote> = {};
  let optionQuoteIndex = 0;
  for (const trade of selectedTrades) {
    if (trade.instrument_type === "option" && trade.expiration && trade.strike != null && trade.option_type) {
      const quote = optionQuotes[optionQuoteIndex];
      if (quote) quotesByTradeId[trade.id] = quote;
      optionQuoteIndex += 1;
    } else if (trade.instrument_type === "stock") {
      quotesByTradeId[trade.id] = {
        ticker: trade.ticker,
        underlying_price: stockQuotes[trade.ticker] ?? null,
        option_last_price: null,
        option_bid: null,
        option_ask: null,
        option_mid: null,
        option_iv: null,
      };
    }
  }

  const activityOn = (trade: Trade) => dateKey(trade.opened_at) === selectedDay ? trade.opened_at : trade.closed_at ?? "";
  // In the order the day happened.
  const rows: DayTrade[] = [...selectedTrades]
    .sort((a, b) => activityOn(a).localeCompare(activityOn(b)) || a.id.localeCompare(b.id))
    .map((trade) => {
      const fills = fillsByTradeId[trade.id] ?? [];
      const meta = buildOpenPositionMeta(trade, fills);
      const quote = quotesByTradeId[trade.id];
      const unrealized = trade.status === "open" && meta.qtyLeft > 0 ? computeUnrealizedPnl(trade, meta, quote) : null;
      return { trade, fills, meta, quote, unrealized };
    });

  const realizedPnl = selectedTrades.reduce((sum, trade) => sum + (realizedOn(trade, selectedDay) ?? 0), 0);
  const openTrimPnl = selectedTrades.reduce((sum, trade) => sum + openTrim(trade), 0);
  const totalUnrealizedPnl = rows.reduce<number | null>(
    (sum, { unrealized }) => unrealized == null ? sum : (sum ?? 0) + unrealized, null);
  const unpriced = rows.filter(({ trade, unrealized }) => trade.status === "open" && unrealized == null).length;
  const totalMarkedPnl = realizedPnl + openTrimPnl + (totalUnrealizedPnl ?? 0);
  const winners = selectedTrades.filter((trade) => (realizedOn(trade, selectedDay) ?? 0) > 0).length;
  const losers = selectedTrades.filter((trade) => (realizedOn(trade, selectedDay) ?? 0) < 0).length;
  const premiumRisked = selectedTrades.reduce((sum, trade) => sum + trade.total_premium_paid, 0);
  const fillCount = rows.reduce((sum, row) => sum + row.fills.length, 0);
  const dayLabel = selectedDay ? formatDate(selectedDay) : "No trade day";
  return (
    <div className="space-y-4">
      <nav aria-label="Daily Review navigation" className="flex flex-wrap items-center justify-between gap-1 text-sm text-muted-foreground">
        <Link href="/daily" className="inline-flex min-h-11 items-center gap-1 hover:text-foreground md:min-h-8">
          <ArrowLeft size={15} aria-hidden />Calendar
        </Link>
        <div className="flex items-center">
          {selectedDay && <a className="journal-action px-3" href={`/daily/${shiftWeekday(selectedDay, -1)}`} aria-label="Previous day">
            <ChevronLeft size={16} aria-hidden />
          </a>}
          {selectedDay && shiftWeekday(selectedDay, 1) <= newYorkToday() && <a className="journal-action px-3"
            href={`/daily/${shiftWeekday(selectedDay, 1)}`} aria-label="Next day">
            <ChevronRight size={16} aria-hidden />
          </a>}
        </div>
      </nav>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="journal-title">Daily Review</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            <span className="max-sm:sr-only">{selectedDay === newYorkToday() ? "Current trading day" : "Trading day"}: </span>{dayLabel}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {fridaysMonday(selectedDay) && <ReviewMyWeek monday={fridaysMonday(selectedDay)!} />}
          <a href="/trades" className="journal-action">All Trades</a>
        </div>
      </div>

      <nav
        aria-label="Sections of this day"
        className="sticky top-[calc(3.0625rem+env(safe-area-inset-top))] z-20 -mx-1 flex gap-1 overflow-x-auto rounded-lg border bg-card/95 p-1 backdrop-blur md:top-0"
      >
        {[
          { href: "#trades", label: `Trades · ${selectedTrades.length}` },
          ...(access.owner ? [{ href: "#thoughts", label: "Your thoughts" }] : []),
          { href: "#ai-review", label: "AI analysis" },
          { href: "#practice", label: "Practice" },
        ].map((section) => (
          <a
            key={section.href}
            href={section.href}
            className="inline-flex min-h-11 shrink-0 items-center rounded-md px-2.5 text-sm text-muted-foreground hover:bg-secondary hover:text-foreground md:min-h-9"
          >
            {section.label}
          </a>
        ))}
      </nav>

      <section id="trades" aria-label="Trades" className="scroll-mt-28 rounded-xl border bg-card md:scroll-mt-16">
        <div className="flex flex-wrap items-end justify-between gap-x-8 gap-y-3 p-4">
          <div>
            <h2 className="sr-only">Trades</h2>
            <p className="text-xs text-muted-foreground">Realized P&amp;L</p>
            <p className={`mt-0.5 text-2xl font-semibold tabular-nums ${pnlTone(realizedPnl)}`}>{money(realizedPnl, { signed: true })}</p>
          </div>
          {selectedTrades.length > 0 && <dl className="flex flex-wrap gap-x-7 gap-y-3">
            {totalUnrealizedPnl != null && <>
              <DayFigure label="Unrealized now" value={money(totalUnrealizedPnl, { signed: true })} valueClass={pnlTone(totalUnrealizedPnl)} />
              <DayFigure label="Marked P&L" value={money(totalMarkedPnl, { signed: true })} valueClass={pnlTone(totalMarkedPnl)} />
            </>}
            <DayFigure label="Winners / Losers" value={`${winners} / ${losers}`} />
            <DayFigure label="Premium Risked" value={money(premiumRisked, { cents: false })} />
            <DayFigure label="Fills" value={String(fillCount)} />
          </dl>}
        </div>
        {(openTrimPnl !== 0 || unpriced > 0) && <p className="-mt-1 px-4 pb-3 text-xs text-muted-foreground">
          {openTrimPnl !== 0 && <>{money(openTrimPnl, { signed: true })} from trims on open positions {totalUnrealizedPnl == null ? "isn’t in realized P&L yet" : "is in marked P&L, not realized"}: it counts the day each one closes. </>}
          {unpriced > 0 && <>{unpriced} open position{unpriced === 1 ? " has" : "s have"} no live P&amp;L, so {unpriced === 1 ? "it isn’t" : "they aren’t"} counted.</>}
        </p>}
        {selectedTrades.length === 0 ? <p className="border-t p-8 text-center text-sm text-muted-foreground">No trades found yet.</p> : <>
          <DayTrades rows={rows} day={selectedDay!} accounts={accounts} contexts={alpacaContexts} />
          <EntryPatterns rows={rows} contexts={alpacaContexts} />
        </>}
      </section>

      {access.owner && selectedDay && <JoDay key={selectedDay} day={selectedDay} live={selectedDay === newYorkToday()} />}

      <DayReviewWorkflow
        key={`${selectedDay ?? "invalid-day"}:${savedDailyReview?.generated_at ?? "no-review"}`}
        tradeCount={selectedTrades.length}
        day={selectedDay ?? null}
        dayLabel={dayLabel}
        tradeIds={selectedTrades.map((trade) => trade.id)}
        initialReview={savedDailyReview?.review ?? null}
        initialGeneratedAt={savedDailyReview?.generated_at ?? null}
        initialJournal={dayJournal}
        canEditJournal={access.owner}
      />

      {/* Practice is separate from the journal day, so it follows the day's own review and trades. */}
      <div id="practice" className="scroll-mt-28 md:scroll-mt-16"><PracticeRoutine day={selectedDay} /></div>
    </div>
  );
}

function DayFigure({ label, value, valueClass = "text-foreground" }: { label: string; value: string; valueClass?: string }) {
  return (
    <div>
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className={`mt-0.5 text-base font-medium tabular-nums ${valueClass}`}>{value}</dd>
    </div>
  );
}
