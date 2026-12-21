"use client";

import { use, useEffect, useState } from "react";
import { api, type Account, Fill, FillMarketContext, Trade, TradePathMetrics } from "@/lib/api";
import AlpacaContextSection from "@/components/AlpacaContextSection";
import TradePathSection from "@/components/TradePathSection";
import AuditPanel from "@/components/AuditPanel";
import { DashboardCard } from "@/components/dashboard/DashboardCard";
import Link from "next/link";
import { ArrowLeft, ArrowDown, ChartCandlestick, Wallet } from "lucide-react";
import { chartLink, newYorkSeconds } from "@/lib/chartJournal";
import { formatHoldDuration, isEntryFill, recordedSize } from "@/lib/dashboard";
import { wallClockET } from "@/lib/format";
import { accountLabel } from "@/lib/tradeFilters";
import { fetchTradePlans, type Capture } from "@/lib/captures";
import PlanSummary from "@/components/charts/PlanSummary";
import TradeAdvice from "@/components/TradeAdvice";
import TradePhoneAlerts from "@/components/TradePhoneAlerts";
import FillInterruptCard from "@/components/FillInterruptCard";
import WatchDayLink from "@/components/replay/WatchDayLink";
import TradeReplay from "@/components/replay/TradeReplay";
import { useCopilotOn } from "@/components/copilot/useCopilotOn";
import { copilotLabHref } from "@/lib/copilot";
import { redoHref } from "@/lib/paperReplay";

function pnlColor(val: number | null | undefined) {
  if (val == null) return "text-muted-foreground";
  return val >= 0 ? "text-emerald-400" : "text-red-400";
}

function fmt$(val: number | null | undefined) {
  if (val == null) return "-";
  return `${val >= 0 ? "+" : "-"}$${Math.abs(val).toFixed(2)}`;
}

function fmtPct(val: number | null | undefined) {
  if (val == null) return "-";
  return `${val >= 0 ? "+" : ""}${(val * 100).toFixed(1)}%`;
}

function Row({ label, value, valueClass, words }: { label: string; value: string; valueClass?: string; words?: boolean }) {
  return (
    <div className="flex flex-wrap justify-between gap-x-3 gap-y-1 border-b py-2 text-[13px] last:border-0">
      <span className="text-muted-foreground">{label}</span>
      <span className={`ml-auto min-w-0 break-words text-right font-medium ${words ? "" : "tabular-nums"} ${valueClass ?? "text-foreground"}`}>{value}</span>
    </div>
  );
}

function tradeTitle(trade: Trade) {
  if (trade.instrument_type === "stock") {
    return `${trade.ticker} | stock`;
  }
  return `${trade.ticker} $${trade.strike} ${trade.option_type} | ${trade.expiration}`;
}

/** Trade times in New York time, labelled, whatever the viewing device's zone. */
const etTime = (value: string) => wallClockET(value, { year: true, seconds: true });

export default function TradeDetailPage({ params, searchParams }: { params: Promise<{ id: string }>; searchParams: Promise<{ returnTo?: string; alert?: string; answer?: string; interrupt?: string; noted?: string }> }) {
  const { id } = use(params);
  // Back returns to the page that opened the trade (e.g. a Daily Review day); only same-site paths are followed.
  const { returnTo: from, alert, answer, interrupt, noted } = use(searchParams);
  const requestedLabel = from?.startsWith("/analytics") ? new URL(from, "http://localhost").searchParams.get("returnLabel")?.slice(0, 80) : null;
  const back = from && from.startsWith("/") && !from.startsWith("//") ? { href: from, label: requestedLabel || (from.startsWith("/daily") ? "Back to Daily Review" : "Back") } : { href: "/trades", label: "Back to Trades" };
  const [tradeError, setTradeError] = useState(false);
  const [trade, setTrade] = useState<Trade | null>(null);
  // null while loading; false when the accounts could not be read (the label then says so instead of "Unknown account").
  const [accounts, setAccounts] = useState<Account[] | false | null>(null);
  const [fills, setFills] = useState<Fill[] | null>(null);
  const [alpacaContexts, setAlpacaContexts] = useState<Record<string, FillMarketContext>>({});
  const [pathMetrics, setPathMetrics] = useState<TradePathMetrics | null>(null);
  const [reviewLoading, setReviewLoading] = useState(false);
  const [reviewError, setReviewError] = useState<string | null>(null);
  // Pre-trade plans linked to this trade (Charts C3.6); null while loading or unreadable.
  const [plans, setPlans] = useState<Capture[] | null>(null);
  // Owner-only, and only while Copilot Lab is on.
  const copilotOn = useCopilotOn();

  useEffect(() => {
    api.accounts().then(setAccounts).catch(() => setAccounts(false));
    Promise.all([api.trade(id), api.tradeFills(id).catch(() => [])])
      .then(([t, f]) => {
        setTrade(t);
        setFills(f);
        // Fetch Alpaca context for all fills in one batch call
        if (f.length > 0) {
          api.bulkFillMarketContext(f.map((fill) => fill.id))
            .then(setAlpacaContexts)
            .catch(() => {});
        }
        api.tradePathMetrics(id)
          .then(setPathMetrics)
          .catch(() => {});
        fetchTradePlans(id)
          .then((data) => setPlans(data.captures))
          .catch(() => {});
      })
      .catch(() => {
        setTrade(null);
        setFills(null);
        setTradeError(true);
      });
  }, [id]);

  useEffect(() => {
    if (trade && fills && window.location.hash === "#fills") document.getElementById("fills")?.scrollIntoView();
  }, [trade, fills]);

  if (tradeError) return <div role="alert" className="space-y-3"><p>This position could not be loaded. It may no longer be in the journal.</p><Link href="/trades" className="underline">Back to Trades</Link><p>Reload the page to try again.</p></div>;

  if (!trade || !fills) {
    return <div className="text-center text-muted-foreground">Loading...</div>;
  }

  // Owner-only, lab on, open positions: the lab prefilled to talk through the decision now.
  const askHref = copilotOn && trade.status === "open" ? copilotLabHref(trade.ticker, `Review this position: ${trade.id}`) : undefined;

  const handleReviewClick = async () => {
    setReviewLoading(true);
    setReviewError(null);
    try {
      const updated = await api.reviewTrade(id);
      setTrade(updated);
    } catch (err) {
      setReviewError(err instanceof Error ? err.message : "Failed to generate review");
    } finally {
      setReviewLoading(false);
    }
  };

  const stock = trade.instrument_type === "stock";
  const size = recordedSize(trade, fills);
  const account = accounts ? accountLabel(accounts.find(a => a.id === trade.account_id), accounts) : accounts === false ? "Account unavailable" : null;
  const returnTo = `/trades?ticker=${encodeURIComponent(trade.ticker)}`;
  const planSection = plans && plans.length > 0 && <DashboardCard title="Pre-trade plan">
    <div className="space-y-3">{plans.map((capture) => <PlanSummary key={capture.id} capture={capture} />)}</div>
  </DashboardCard>;

  return (
    <div className="flex flex-col gap-6 lg:flex-row lg:items-start">
    {/* Left column — main content */}
    <div className="flex-1 min-w-0 space-y-4">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <div className="flex w-full flex-wrap items-center gap-x-3 gap-y-1">
          <a href={back.href} className="-mt-1 inline-flex min-h-9 w-full items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground">
            <ArrowLeft size={15} aria-hidden />{back.label}
          </a>
          <h1 className="journal-title min-w-0 break-words max-sm:text-[22px]">{tradeTitle(trade)}</h1>
          <span className={`inline-flex h-[22px] items-center rounded-md bg-secondary px-2 text-[11.5px] font-medium ${trade.status === "open" ? "text-primary" : "text-muted-foreground"}`}>
            {trade.status}
          </span>
        </div>
        {account && <p className="flex min-w-0 items-center gap-1.5 break-words text-sm text-muted-foreground" data-testid="trade-account"><Wallet size={15} aria-hidden />{account}</p>}
        {newYorkSeconds(trade.opened_at) !== null && <Link href={chartLink({ symbol: trade.ticker, from: newYorkSeconds(trade.opened_at)!, to: newYorkSeconds(trade.closed_at) ?? newYorkSeconds(trade.opened_at), trade: trade.id })}
          className="journal-action ml-auto"><ChartCandlestick aria-hidden size={16} className="text-primary" />Open on chart</Link>}
        {trade.opened_at && <WatchDayLink from={trade.opened_at.slice(0, 10)} to={trade.closed_at?.slice(0, 10) ?? new Date().toLocaleDateString("en-CA", { timeZone: "America/New_York" })}
          symbol={trade.ticker} label="Watch the day" />}
        {copilotOn && trade.status !== "open" && <Link href={copilotLabHref(trade.ticker, `Review this trade: ${trade.id}`)}
          className="inline-flex items-center rounded-md border px-2.5 py-1 text-xs text-foreground hover:bg-muted">Review with copilot</Link>}
        {copilotOn && trade.status !== "open" && <Link href={redoHref(trade.id)} data-testid="redo-in-replay"
          title="Paper trade this day again on the desk's Replay, without seeing what you did, then compare"
          className="inline-flex items-center rounded-md border border-violet-400/60 px-2.5 py-1 text-xs text-foreground hover:bg-muted">Redo in replay</Link>}
        {/* From a position alert the selected alert carries this as its primary action instead. */}
        {askHref && !alert && <Link href={askHref}
          className="inline-flex items-center rounded-md border px-2.5 py-1 text-xs text-foreground hover:bg-muted">Ask copilot about this position</Link>}
      </div>

      {interrupt && <FillInterruptCard key={`${id}:${interrupt}`} tradeId={id} interruptId={interrupt} noted={noted === "1"} />}
      {alert && <TradePhoneAlerts key={id} tradeId={id} alertId={alert} answer={answer} symbol={trade.ticker} status={trade.status} askHref={askHref} />}
      {/* An alert asks you to review your exit plan, so the plan follows it rather than the summary. */}
      {alert && planSection}

      <DashboardCard title="Trade Summary" action={<a className="inline-flex min-h-11 items-center gap-1 text-xs font-medium text-primary hover:underline md:min-h-8" href="#fills">Fill timeline <ArrowDown size={14} aria-hidden /></a>}>
        <div className="grid min-w-0 grid-cols-[minmax(0,1fr)_minmax(0,1.16fr)] gap-x-3 gap-y-2 border-b pb-4">
          <div className="min-w-0">
            <p className="journal-caption">Realized P&amp;L</p>
            <p className={`mt-1 break-words text-xl font-medium tabular-nums sm:text-3xl ${pnlColor(trade.realized_pnl)}`}>{fmt$(trade.realized_pnl)}</p>
            <p className="mt-1 text-xs text-muted-foreground"><span className="sr-only">P&amp;L % </span><span className={`font-medium tabular-nums ${pnlColor(trade.pnl_pct)}`}>{fmtPct(trade.pnl_pct)}</span></p>
          </div>
          {trade.status === "open" ? <div className="min-w-0 break-words border-l pl-3 sm:pl-6" data-testid="trade-size">
            <p className="journal-caption">Position size</p>
            <p className="mt-1 text-lg font-semibold leading-tight tracking-tight sm:text-2xl">{size ? `${size.left} ${stock ? "share" : "contract"}${size.left === 1 ? "" : "s"} left` : "Remaining size unavailable"}</p>
            {size && size.opened > 0 && <div aria-hidden className="mt-2 h-1.5 max-w-xs overflow-hidden rounded-full bg-foreground/15">
              <div className="h-full rounded-full bg-primary" style={{ width: `${size.left / size.opened * 100}%` }} />
            </div>}
            <p className="mt-1 text-xs text-muted-foreground">{size ? `${size.opened} opened · ${size.trimmed} trimmed` : `Peak size ${trade.contracts}`}</p>
          </div> : <div className="min-w-0 border-l pl-3 sm:pl-6">
            <p className="journal-caption">{stock ? "Peak shares" : "Peak contracts"}</p>
            <p className="mt-1 break-words text-xl font-medium tabular-nums sm:text-3xl">{trade.contracts}</p>
          </div>}
          {trade.status === "open" && <p className="col-span-full text-xs text-muted-foreground">Journal fills may lag the broker.</p>}
        </div>
        <dl className="grid grid-cols-3 gap-x-3 border-b py-4">
          {[
            ["Avg Entry", `$${trade.avg_entry_premium}`],
            ["Avg Exit", trade.avg_exit_premium != null ? `$${trade.avg_exit_premium}` : "—"],
            [stock ? "Entry cost" : "Entry premium", `$${trade.total_premium_paid}`],
          ].map(([label, value]) =>
            <div key={label} className="min-w-0"><dt className="journal-caption">{label}</dt><dd className="mt-1 break-words text-sm font-medium tabular-nums sm:text-base">{value}</dd></div>)}
        </dl>
        <div className="mt-2 grid grid-cols-1 gap-x-8 xl:grid-cols-2">
          <div>
            <Row
              label="Hold Duration"
              value={trade.hold_duration_mins != null ? formatHoldDuration(trade.hold_duration_mins) : "-"}
            />
            <Row label="Entry Bucket" value={trade.entry_time_bucket ?? "-"} words />
          </div>
          <div>
            <Row label="Opened" value={etTime(trade.opened_at)} />
            <Row label="Closed" value={trade.closed_at ? etTime(trade.closed_at) : "-"} />
            {!stock && <Row label="Expired Worthless" value={trade.expired_worthless ? "Yes" : "No"} words />}
          </div>
        </div>
      </DashboardCard>

      {trade.status !== "open" && <TradeReplay tradeId={id} />}

      {!alert && planSection}

      {!alert && <TradePhoneAlerts key={id} tradeId={id} symbol={trade.ticker} status={trade.status} />}

      <TradeAdvice tradeId={id} />

      <DashboardCard id="fills" title="Fill Timeline" action={<p className="text-xs text-muted-foreground">
            Edit a fill to correct the position history. Saving rebuilds trades and returns you to the ticker view.
          </p>}>
        <div className="space-y-2">
          {!fills.length && <p role="status" className="text-sm text-muted-foreground">Fill history unavailable. Reload to try again.</p>}
          {fills.map((fill) => {
            const chips: { label: string; value: string }[] = [];
            if (fill.underlying_price_at_fill != null) chips.push({ label: "Underlying", value: `$${fill.underlying_price_at_fill.toFixed(2)}` });
            if (fill.vwap_at_fill != null) chips.push({ label: "VWAP", value: `$${fill.vwap_at_fill.toFixed(2)}` });
            if (fill.iv_at_fill != null) chips.push({ label: "IV", value: `${(fill.iv_at_fill * 100).toFixed(1)}%` });
            if (fill.delta_at_fill != null) chips.push({ label: "Δ", value: fill.delta_at_fill.toFixed(2) });
            if (fill.gamma_at_fill != null) chips.push({ label: "Γ", value: fill.gamma_at_fill.toFixed(4) });
            if (fill.theta_at_fill != null) chips.push({ label: "Θ", value: fill.theta_at_fill.toFixed(4) });
            if (fill.vega_at_fill != null) chips.push({ label: "V", value: fill.vega_at_fill.toFixed(4) });
            if (fill.rsi_14_at_fill != null) chips.push({ label: "RSI", value: fill.rsi_14_at_fill.toFixed(1) });
            if (fill.macd_at_fill != null) chips.push({ label: "MACD", value: fill.macd_at_fill.toFixed(3) });
            if (fill.macd_signal_at_fill != null) chips.push({ label: "Sig", value: fill.macd_signal_at_fill.toFixed(3) });
            if (fill.ema_9h_at_fill != null) chips.push({ label: "EMA9h", value: `$${fill.ema_9h_at_fill.toFixed(2)}` });
            if (fill.ema_9_at_fill != null) chips.push({ label: "EMA9d", value: `$${fill.ema_9_at_fill.toFixed(2)}` });
            if (fill.ema_20_at_fill != null) chips.push({ label: "EMA20d", value: `$${fill.ema_20_at_fill.toFixed(2)}` });
            if (fill.sma_20_at_fill != null) chips.push({ label: "SMA20d", value: `$${fill.sma_20_at_fill.toFixed(2)}` });
            if (fill.sma_50_at_fill != null) chips.push({ label: "SMA50d", value: `$${fill.sma_50_at_fill.toFixed(2)}` });
            return (
              <a
                key={fill.id}
                href={`/fills/${fill.id}?returnTo=${encodeURIComponent(returnTo)}`}
                className="block rounded-r-lg border-l-2 border-primary/50 bg-secondary/60 px-3 py-3 text-sm transition-colors hover:bg-secondary"
              >
                {/* Wraps on a phone: five fixed cells clipped the Edit fill link. */}
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                  <span
                    className={`inline-flex h-[22px] w-16 shrink-0 items-center justify-center rounded-md bg-background px-2 text-[11.5px] font-medium ${
                      isEntryFill(fill) ? "text-foreground" : "text-muted-foreground"
                    }`}
                  >
                    {isEntryFill(fill) ? "ENTRY" : "EXIT"}
                  </span>
                  <span className="text-xs tabular-nums text-muted-foreground">{etTime(fill.executed_at)}</span>
                  <span className="font-medium tabular-nums">{fill.contracts}x @ ${fill.price}</span>
                  <span className="tabular-nums text-muted-foreground">${(fill.contracts * fill.price).toFixed(2)} total</span>
                  <span className="text-xs font-medium text-foreground/80 sm:ml-auto">Edit fill</span>
                </div>
                {chips.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {chips.map(({ label, value }) => (
                      <span key={label} className="rounded bg-background px-1.5 py-0.5 text-xs">
                        <span className="text-muted-foreground">{label}</span> <span className="tabular-nums text-foreground">{value}</span>
                      </span>
                    ))}
                  </div>
                )}
              </a>
            );
          })}
        </div>
      </DashboardCard>

      {fills && Object.keys(alpacaContexts).length > 0 && (
        <AlpacaContextSection fills={fills} contexts={alpacaContexts} />
      )}

      {pathMetrics && <TradePathSection metrics={pathMetrics} />}

      <DashboardCard title="AI Review" action={(trade.ai_review || reviewLoading) && (
            <button
              onClick={handleReviewClick}
              disabled={reviewLoading}
              className="text-xs font-medium text-muted-foreground hover:text-foreground disabled:opacity-70"
            >
              {reviewLoading ? "Generating..." : "Regenerate"}
            </button>
          )}>
        {reviewError && <p className="mb-2 text-sm text-red-400">{reviewError}</p>}
        {trade.ai_review ? (
          <AiReview raw={trade.ai_review} />
        ) : reviewLoading ? (
          <p className="text-sm text-muted-foreground">Generating review (usually under a minute)...</p>
        ) : (
          <button
            onClick={handleReviewClick}
            disabled={reviewLoading}
            className="rounded-md border px-3 py-2 text-sm font-medium text-foreground hover:bg-secondary disabled:text-muted-foreground"
          >
            Generate Review
          </button>
        )}
      </DashboardCard>
    </div>

    {/* Right column — sticky audit panel (below the trade on small screens) */}
    <div className="lg:sticky lg:top-6 lg:self-start">
      <AuditPanel tradeId={id} />
    </div>
    </div>
  );
}

function AiReview({ raw }: { raw: string }) {
  try {
    const review = JSON.parse(raw);
    return (
      <div className="space-y-3 text-sm">
        {review.source_data_stale && (
          <p className="rounded border border-amber-500/50 bg-amber-950/30 p-3 text-amber-200">
            This saved analysis used older fill times or market context. Regenerate it after enrichment finishes.
          </p>
        )}
        {review.strategy && (
          <div><span className="inline-flex min-h-[22px] items-center rounded-md bg-secondary px-2 text-[11.5px] font-medium text-foreground">{review.strategy}</span></div>
        )}
        {review.flags?.length > 0 && (
          <div className="flex flex-wrap gap-2">
            {review.flags.map((flag: string) => (
              <span key={flag} className="inline-flex min-h-[22px] items-center rounded-md bg-primary/15 px-2 text-[11.5px] font-medium text-primary">
                {flag}
              </span>
            ))}
          </div>
        )}
        <p className="text-foreground/80">{review.summary}</p>
        <div className="space-y-1 text-xs">
          <p>
            <span className="text-muted-foreground">Entry: </span><span className="font-medium">{review.entry_quality}</span>
          </p>
          <p>
            <span className="text-muted-foreground">Exit: </span><span className="font-medium">{review.exit_quality}</span>
          </p>
        </div>
        {review.market_read && (
          <p className="text-xs"><span className="text-muted-foreground">Market: </span>{review.market_read}</p>
        )}
        {review.plan_check && (
          <p className="text-xs"><span className="text-muted-foreground">Plan vs trade: </span>{review.plan_check}</p>
        )}
        {review.suggestions?.length > 0 && (
          <ul className="list-inside list-disc space-y-1 text-foreground/70">
            {review.suggestions.map((suggestion: string, index: number) => (
              <li key={index}>{suggestion}</li>
            ))}
          </ul>
        )}
        {review.data_gaps?.length > 0 && (
          <p className="text-xs text-amber-300/80">Missing: {review.data_gaps.join(" · ")}</p>
        )}
        {review.generated_by && <p className="text-[11px] text-muted-foreground">Written by {review.generated_by}</p>}
      </div>
    );
  } catch {
    return <p className="text-sm text-muted-foreground">{raw}</p>;
  }
}
