"use client";

/**
 * The Position panel (docs/copilot-lab.md § Where a held option stands): one place under the chart for the selected
 * position, with a button for every way he manages it. ``DeskPosition`` is a real position (a book row), ``DeskPaperPosition``
 * a paper one; each takes props only, so the desk shell can place it anywhere (the dock's Position tab, under the chart).
 *
 * It shows the REAL or PAPER mark, the contract and size, the P&L, the price now and the stock's change today, the plan's
 * entry, stop and target, break-even and days left (a real option's full standing, ``OptionStanding``), and any working
 * order. A real position with no plan levels shows what he goes by instead of a prompt to plan: his cut line and how far
 * the price is from it (a short-dated long option, ``book.cut_line``), the time left, and his record in the ticker from
 * closed trades (``YourRecord``). Then one row of buttons:
 * - **Stop / target**: two stock prices in place. Real: the plan's invalidation alert armed again at the new stop from a
 *   fresh quote (the copilot's ``plan_stop`` route) and its target saved on the plan (``savePlanLevels``); with no saved
 *   plan a quiet "Plan it" ends the row (the plan flow). Paper: the position's stop and target after entry
 *   (``setPaperLevels``); a change never fills or closes anything, the close-automatically switch still decides.
 * - **Open in Robinhood** first, where the book has the position's Robinhood address: he sells there.
 * - **Trim** (a count) and **Close** (all): real, only without a Robinhood address, the Ticket's close-now view at the
 *   mark (``panelCloseTicket``), copy only; paper, the paper book's own close row (``CloseRow``).
 * - **Roll** (real only): the Ticket's roll mode. **Note**: paper only, the position's one note (a real position's note
 *   is the book row's pen and the Notes tab).
 * - **Close at target / Close at stop** (real, with those plan levels): the closing tickets priced at the level.
 * - **Breakeven stop** (a real long option once it has armed the give-back watch, ``book.breakeven_floor``): copies a
 *   stop-limit sell of all of it at his cost (``breakevenStopText``), to paste into Robinhood; the chart draws the floor.
 * - **Cut stop** (a real short-dated long option with a cut line, above it, no stop working): copies a stop-limit sell
 *   of all of it at the cut line (``cutStopText``). When his only working sell is a far take-profit (``onlyTakeProfit``)
 *   a line says it does not protect him: nothing sells on the way down, and Robinhood holds the contracts for one sell.
 * - **Cut or add?** (a real long option, while it is not past its cut line or stop, where the desk can ask): asks the
 *   copilot in the desk's conversation, which answers from the fact sheet with his rules first: the cut line, his record
 *   of adding below cost, the breakeven floor (docs/copilot-lab.md § Fact sheet). Past the line Close stands out instead:
 *   the rule has already answered.
 * Nothing here sends anything to Robinhood or tells him what to do.
 *
 * The short card (the owner's pick, Dec 8, 2026): what he acts on and nothing else. The contract and its P&L, the price
 * against his cut line with the time held (or the plan's entry, stop and target), one warning line at most (only a
 * take-profit working, no exit order working, or all of it is time value), Open in Robinhood, and Details. Details
 * holds everything else above (the price and the stock now, the tickets, More, his record, the option's standing) and
 * stays as he left it on this device (``desk.position.details.v1``).
 */

import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { money, signedPct, type DeskThread } from "@/lib/desk";
import { rowNow, tickFor, tickedBook, useDeskTicks } from "@/lib/deskTicks";
import { price as priceText, todayNewYork } from "@/lib/charts";
import { daysLeft } from "@/lib/optionStanding";
import { fetchSymbolJournal, type SymbolJournal } from "@/lib/symbolInfo";
import { CLOSING_LABEL, trimCount } from "@/lib/closingTicket";
import { copyText } from "@/lib/clipboard";
import {
  accountWords, heldContracts, levelsProblem, markNow, onlyTakeProfit, panelCloseTicket, paperBreakEven, planSide, savePlanLevels,
  cutStopText, noExit, stopWorking, type PanelPlan, type PlanSide,
} from "@/lib/deskPosition";
import { heldClock } from "@/lib/guards";
import { useStoredState } from "@/lib/storedState";
import { paperPnl, setPaperLevels, type PaperPosition, type PaperWorkingOrder } from "@/lib/paperBook";
import { openClosingTicket, openRollTicket } from "@/components/copilot/DeskTicket";
import { OptionStanding, useStanding, type PlanLevels } from "@/components/copilot/OptionStanding";
import { OrderLines } from "@/components/copilot/DeskOrders";
import { CloseRow } from "@/components/copilot/DeskPaper";
import ModeMark, { MODE_FRAME } from "@/components/copilot/ModeMark";
import { cn } from "@/lib/utils";

const BUTTON = "inline-flex min-h-11 items-center rounded-md border px-2.5 text-xs font-medium text-foreground hover:bg-secondary disabled:cursor-not-allowed disabled:opacity-45 sm:min-h-7";
const QUIET = "inline-flex min-h-11 items-center rounded-md px-2.5 text-xs text-muted-foreground hover:bg-secondary hover:text-foreground sm:min-h-7";
const INPUT = "min-h-11 w-24 rounded-md border bg-background px-2 text-base tabular-nums sm:min-h-7 sm:text-xs";
const pct = (value: number | null | undefined) => value == null ? null : `${value > 0 ? "+" : value < 0 ? "−" : ""}${Math.abs(value).toFixed(1)}%`;
const level = (value: number | null | undefined) => value == null ? "—" : priceText(value);
/** A typed stock price: a number above zero, null when blank, NaN when not a price. */
const typed = (text: string) => text.trim() === "" ? null : Number(text);

function Fig({ label, children, testId, className }: { label: string; children: ReactNode; testId?: string; className?: string }) {
  return <span data-testid={testId} className={cn("whitespace-nowrap", className)}><span className="text-muted-foreground">{label} </span>{children}</span>;
}

/** The stock now and its change today: "ORCL 247.00 −1.0% today" (greyed when not a live price). */
function StockNow({ symbol, last, change, live }: { symbol: string; last: number; change: number | null; live: boolean }) {
  return (
    <Fig label={symbol} testId="position-stock" className={cn(!live && "opacity-60")}>
      <span className="tabular-nums">{priceText(last)}</span>
      {change != null && <span className={cn("tabular-nums", change > 0 ? "text-emerald-300" : change < 0 ? "text-rose-300" : "text-muted-foreground")}> {pct(change)} today</span>}
    </Fig>
  );
}

/** Two stock prices in place, Save and Cancel. ``needStop``: a stop cannot be cleared here (a real plan's stop is its alert). */
export function LevelsEditor({ symbol, side, last, stop, target, needStop, save, onDone, note }: {
  symbol: string; side: PlanSide; last: number | null; stop: number | null; target: number | null; needStop: boolean;
  save(stop: number | null, target: number | null): Promise<string>; onDone(said: string | null): void; note?: ReactNode;
}) {
  const [stopText, setStopText] = useState(stop != null ? String(stop) : "");
  const [targetText, setTargetText] = useState(target != null ? String(target) : "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const stopN = typed(stopText), targetN = typed(targetText);
  const problem = needStop && stopN === null ? "Name the stop: a stock price."
    : (stopN !== null && Number.isNaN(stopN)) || (targetN !== null && Number.isNaN(targetN)) ? "Prices are numbers."
    : levelsProblem(side, last, stopN, targetN);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (problem || busy) return;
    setBusy(true); setError(null);
    try { onDone(await save(stopN, targetN)); } catch (e) { setError(e instanceof Error ? e.message : "Not saved. Try again."); } finally { setBusy(false); }
  };
  return (
    <form data-testid="position-levels-editor" onSubmit={submit} className="space-y-1.5 rounded-md border border-border/70 p-2 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <label className="flex items-center gap-1.5 text-muted-foreground">Stop
          <input aria-label="Stop (stock price)" inputMode="decimal" value={stopText} onChange={e => setStopText(e.target.value.replace(/[^\d.]/g, ""))} placeholder="stock $" className={INPUT} />
        </label>
        <label className="flex items-center gap-1.5 text-muted-foreground">Target
          <input aria-label="Target (stock price)" inputMode="decimal" value={targetText} onChange={e => setTargetText(e.target.value.replace(/[^\d.]/g, ""))} placeholder="none" className={INPUT} />
        </label>
        <span className="tabular-nums text-muted-foreground">{symbol} {last != null ? priceText(last) : "price unavailable"}</span>
      </div>
      {note}
      {(problem || error) && <p role="alert" data-testid="position-levels-problem" className="text-amber-300">{error ?? problem}</p>}
      <div className="flex flex-wrap gap-2">
        <button type="submit" data-testid="position-levels-save" disabled={busy || !!problem} className={BUTTON}>{busy ? "Saving…" : "Save"}</button>
        <button type="button" onClick={() => onDone(null)} className={QUIET}>Cancel</button>
      </div>
    </form>
  );
}

// ------------------------------------------------------------------------------------------------ real

/** His closed trades in a ticker, every account (``GET /charts/symbol/{symbol}/you``): read once per ticker, null until
 * it arrives or when it cannot be read (the panel then says nothing rather than a guess). */
function useRecord(symbol: string): SymbolJournal | null {
  const [read, setRead] = useState<{ symbol: string; data: SymbolJournal } | null>(null);
  useEffect(() => {
    if (!symbol) return;
    const stop = new AbortController();
    fetchSymbolJournal(symbol, stop.signal).then(data => setRead({ symbol, data }), () => { /* no record line */ });
    return () => stop.abort();
  }, [symbol]);
  return read?.symbol === symbol ? read.data : null;
}

/** "Your TSLA record 12 closed · 5 won · −$1,240": facts from the journal, nothing when he has no closed trade in it. */
function YourRecord({ symbol, record }: { symbol: string; record: SymbolJournal | null }) {
  if (!record || record.closed_trades < 1) return null;
  const won = record.win_rate != null ? Math.round(record.win_rate * record.closed_trades) : null;
  const pnl = record.realized_pnl;
  return (
    <Fig label={`Your ${symbol} record`} testId="position-record">
      {record.closed_trades} closed{won != null && ` · ${won} won`}
      {pnl != null && <> · <span className={pnl > 0 ? "text-emerald-300" : pnl < 0 ? "text-rose-300" : "text-muted-foreground"}>{money(pnl)}</span></>}
    </Fig>
  );
}

type Open = "levels" | "trim" | "more" | null;

/**
 * A real position: a book row (``row``) with ``rows`` (the desk's book, so an option leg of a structure is told apart),
 * ``fallback`` the stock's last price when the desk's ticker is not running, ``change`` its change today in percent,
 * ``plan`` its saved plan (null: none), ``levels`` the plan lines the chart drew (for the What if…, when there is no
 * ``plan`` to edit), ``earnings`` the next report's date and ``onPlan`` the plan flow for a symbol.
 */
export function DeskPosition({ row, rows, fallback = null, change = null, plan, levels = {}, earnings = null, ordersLive = false, hideCut = false }: {
  row: DeskThread; rows: readonly DeskThread[]; fallback?: { last: number; at: number } | null; change?: number | null;
  plan: PanelPlan | null; levels?: PlanLevels; earnings?: string | null; onPlan?(symbol: string): void;
  onAsk?(text: string): void;
  /** The Robinhood feed is live: its working orders on this position show (none from a stale or signed-out read). */
  ordersLive?: boolean; hideCut?: boolean;
}) {
  const book = row.book;
  const symbol = row.symbol ?? "";
  const ticks = useDeskTicks([row.symbol, book?.tick?.quote]);
  const read = useStanding(row, rows, fallback);
  const record = useRecord(symbol);
  const [open, setOpen] = useState<Open>(null);
  const [said, setSaid] = useState<string | null>(null);
  const [trimText, setTrimText] = useState("");
  // What was just saved shows until the desk's next read of the plan says otherwise.
  const [saved, setSaved] = useState<{ stop: number | null; target: number | null } | null>(null);
  const planKey = plan ? `${plan.investigationId}|${plan.stop}|${plan.target}` : "";
  const [seen, setSeen] = useState(planKey);
  const [details, setDetails] = useStoredState<boolean>("desk.position.details.v1", false);
  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => { const timer = window.setInterval(() => setNowMs(Date.now()), 30_000); return () => window.clearInterval(timer); }, []);
  if (seen !== planKey) { setSeen(planKey); setSaved(null); }
  if (!book || !row.symbol) return null;

  const current = plan && saved ? { ...plan, ...saved } : plan;
  // What the plan line shows: the plan he can edit, else the book's own plan levels (read only).
  const booked = book.plan_levels;
  const shown = current ?? (booked && (booked.stop != null || booked.target != null) ? { entry: levels.entry ?? null, stop: booked.stop, target: booked.target } : null);
  const pnl = tickedBook(book, ticks);
  const today = rowNow(book, ticks).today;
  const mark = markNow(book, ticks);
  const live = tickFor(ticks, row.symbol);
  const stock = live ? { last: live.last, change: live.change_pct ?? change, live: !live.stale } : fallback ? { last: fallback.last, change, live: false } : null;
  const held = heldContracts(book);
  const contract = row.instrument && row.instrument !== row.symbol ? row.instrument : row.title;
  const standing = read && read !== "unknown" && read !== "incomplete" ? read : null;
  // Close and Trim: a single long call or put the book reads as one leg, priced at the mark now.
  const closeAll = standing && book.option?.direction === "long" && held ? panelCloseTicket(row, ticks, held) : null;
  // With a Robinhood link he sells there: the copied Close/Trim tickets stay on the Ticket tab's own path, not here.
  const ticketButtons = !!closeAll && !book.robinhood_url;
  const half = held ? trimCount(held, { half: true }) : null;
  const roll = standing?.roll ?? null;
  const closing = standing?.closing ?? [];
  const side = planSide({ entry: current?.entry, stop: current?.stop }, { option: book.option, sign: book.tick?.sign });
  const working = ordersLive ? (book.orders ?? []).filter(o => o.working) : [];
  // His cut line (dollars a contract; shown a share, as the quote reads) and how far the price now is above it.
  const cut = book.cut_line != null ? book.cut_line / 100 : null;
  const overCut = cut != null && cut > 0 && mark ? (mark.share - cut) / cut * 100 : null;
  // Past his cut line (or the plan's stop): Close is the button that stands out. Still only a ticket to copy.
  const pastLine = (!shown && overCut != null && overCut <= 0) || book.state === "past_stop";
  // His breakeven floor once the winner has armed the give-back watch, and the stop at it to copy.
  const floor = book.option?.direction === "long" && book.breakeven_floor != null && book.breakeven_floor > 0 ? book.breakeven_floor / 100 : null;
  // Only where Close is offered (a single long leg: a spread's long leg alone could leave its short leg naked) and while
  // the price is above the floor: a stop above the market is not a protective exit.
  const floorStop = floor != null && held && closeAll && mark && mark.share > floor ? breakevenStopText(symbol, contract, held, floor) : null;
  // A short-dated long option's stop at its cut line, while above it and with no stop already working; and whether his only
  // working sell is a take-profit far over the price (it looks like protection and is not).
  // Under the cut line a stop there would be above the market: the cut line itself says what to do.
  const takeProfit = book.option?.direction === "long" && mark && !(cut != null && mark.share <= cut) ? onlyTakeProfit(working, mark.share) : null;
  const cutStop = cut != null && cut > 0 && held && closeAll && mark && mark.share > cut && !stopWorking(working)
    ? cutStopText(symbol, contract, held, cut, takeProfit != null) : null;
  // Time left where the option's standing below does not already say it.
  const days = !standing && book.option && book.expiry ? daysLeft(book.expiry, todayNewYork()) : null;

  // How long he has held it: the clock inside a session, else days.
  const heldFor = book.option ? heldClock(book.opened_at, nowMs) ?? (book.days_held == null ? null : book.days_held === 0 ? "today" : `${book.days_held}d`) : null;
  // One warning at most, the worst first: a take-profit that looks like protection, no exit order at all, then an option
  // whose whole value is time (worth nothing at expiry if the stock stays here).
  const exitMissing = takeProfit == null && noExit(row, ordersLive);
  const allTime = standing && book.option?.direction === "long" && standing.standing.atExpiry === 0 && (standing.standing.worth ?? 0) > 0;
  const toggle = (next: Open) => { setSaid(null); setOpen(open === next ? null : next); };
  const hasMore = Boolean((current && side) || floorStop || roll || closing.length > 0);
  const openTrim = () => { setTrimText(half ? String(half) : ""); toggle("trim"); };
  const trimN = /^\d+$/.test(trimText.trim()) ? Number(trimText) : null;
  const trimTicket = held && trimN !== null && trimN >= 1 && trimN < held ? panelCloseTicket(row, ticks, trimN) : null;

  return (
    <section aria-label={`Position: ${symbol} ${contract}`} data-testid="desk-position" data-mode="real" data-use="position"
      className={cn("space-y-2 rounded-md bg-card/40 py-1.5 pr-2 text-xs", MODE_FRAME.real)}>
      <div data-testid="position-head" className="flex flex-wrap items-baseline gap-x-3 gap-y-1 tabular-nums">
        <ModeMark mode="real" detail={accountWords(book)} className="self-center" />
        <span><span className="text-sm font-semibold text-foreground">{symbol}</span> <span className="text-muted-foreground">{contract}{held != null ? ` ×${held.toLocaleString("en-US", { maximumFractionDigits: 4 })}` : ""}</span></span>
        <Fig label="P&L" testId="position-pnl" className={cn(pnl.stale && "opacity-60")}>
          <span className={pnl.usd == null ? "text-muted-foreground" : pnl.usd > 0 ? "text-emerald-300" : pnl.usd < 0 ? "text-rose-300" : "text-muted-foreground"}>
            {pnl.usd != null ? money(pnl.usd) : "—"}{pnl.pct != null && ` (${signedPct(pnl.pct, 1)})`}
          </span>
        </Fig>
        {/* Its move today; left out when unknown, or when it is the whole P&L (bought today). */}
        {today != null && today !== pnl.usd && (
          <Fig label="Today" testId="position-today" className={cn(pnl.stale && "opacity-60")}>
            <span className={today > 0 ? "text-emerald-300" : today < 0 ? "text-rose-300" : "text-muted-foreground"}>{money(today)}</span>
          </Fig>
        )}
        {details && mark && (shown || cut == null) && <Fig label="Now" testId="position-mark" className={cn(!mark.live && "opacity-60")}>{priceText(mark.share)}{book.option ? " a share" : ""}</Fig>}
        {details && stock && book.option && <StockNow symbol={symbol} last={stock.last} change={stock.change} live={stock.live} />}
        {heldFor && (hideCut || shown || cut == null) && <Fig label="Held" testId="position-held">{heldFor}</Fig>}
      </div>
      {/* The line he goes by, in one bold line: the price now against his cut line (a short-dated long option with no plan). */}
      {!hideCut && !shown && cut != null && (
        <p data-testid="position-cut" className={cn("text-sm font-semibold tabular-nums text-foreground md:text-base", pastLine && "text-rose-100")}>
          {mark && <>Now ${priceText(mark.share)} · </>}<span className={pastLine ? "text-rose-300" : "text-muted-foreground"}>Cut</span> ${priceText(cut)}
          {overCut != null && (overCut <= 0
            ? <span className="text-rose-300"> · past it</span>
            : <span className="font-normal text-muted-foreground"> · {overCut.toFixed(0)}% over it</span>)}
          {heldFor && <span data-testid="position-held" className="font-normal text-muted-foreground"> · held {heldFor}</span>}
        </p>
      )}
      {exitMissing && (
        <p data-testid="position-no-exit" className="tabular-nums text-amber-300">No exit order working: nothing sells if it drops.</p>
      )}
      {takeProfit == null && !exitMissing && allTime && (
        <p data-testid="position-all-time" className="tabular-nums text-amber-300">Worth $0 at expiry if {symbol} stays here.</p>
      )}
      {takeProfit != null && (
        <p data-testid="position-no-stop" className="tabular-nums text-amber-300">
          Only a take-profit at ${priceText(takeProfit)} is set: nothing sells if it drops.
          <span className="text-muted-foreground"> Robinhood holds your contracts for one sell, so swap it for a stop{cut != null ? ` at your cut line $${priceText(cut)}` : ""}{held && held >= 2 ? ", or split them" : ""}.</span>
        </p>
      )}
      {(details || shown) && <div data-testid="position-plan" className="flex flex-wrap items-baseline gap-x-3 gap-y-1 tabular-nums">
        {shown ? <>
          <Fig label="Entry">{level(shown.entry)}</Fig>
          <Fig label="Stop" testId="position-stop">{level(shown.stop)}</Fig>
          <Fig label="Target" testId="position-target">{level(shown.target)}</Fig>
        </> : book.planned ? <span className="text-muted-foreground">Planned with a time stop only: no stop or target price.</span> : null}
        {!shown && days != null && <Fig label="Expiry" testId="position-expiry"><span className={cn(days <= 2 && "text-amber-300")}>{days < 0 ? "Expired" : days === 0 ? "today" : `${days}d left`}</span></Fig>}
        {floor != null && <Fig label="Cost floor" testId="position-breakeven"><span className="text-emerald-300">{priceText(floor)}</span>
          {mark && (mark.share > floor
            ? <span className="text-muted-foreground"> · {((mark.share - floor) / floor * 100).toFixed(0)}% over it</span>
            : <span className="text-rose-300"> · under it: too late for a stop here</span>)}</Fig>}
        {working.length > 0 && <span data-testid="position-orders" className="min-w-0"><OrderLines orders={working} /></span>}
      </div>}
      <div role="group" aria-label="Manage this position" data-testid="position-actions" className="flex flex-wrap items-center gap-1.5">
        {book.robinhood_url && (
          <a href={book.robinhood_url} target="_blank" rel="noreferrer" data-testid="position-robinhood"
            title="Sell it in Robinhood, where your contracts are. Nothing is sent from here."
            className={cn(BUTTON, pastLine && "border-rose-400 bg-rose-500 px-6 text-sm font-semibold text-white hover:bg-rose-500/90 sm:min-h-9")}>Open in Robinhood</a>
        )}
        {details && ticketButtons && (
          <button type="button" data-testid="position-close" onClick={() => { setOpen(null); openClosingTicket(closeAll); }}
            title={`Close all ${held}: a closing ticket at the mark now, to copy into Robinhood. Nothing is sent.`}
            className={cn(BUTTON, pastLine && !book.robinhood_url && "border-rose-400 bg-rose-500 px-6 text-sm font-semibold text-white hover:bg-rose-500/90 sm:min-h-9")}>Close ticket</button>
        )}
        {cutStop && (details || takeProfit != null || exitMissing) && (
          <button type="button" data-testid="position-cut-stop"
            onClick={async () => { setOpen(null); setSaid(await copyText(cutStop.text) ? cutStop.said : `The clipboard refused the copy: stop ${cutStop.stop}, limit ${cutStop.limit}.`); }}
            title={`Copy a stop-limit sell of all ${held} at your cut line (stop ${cutStop.stop}), to paste into Robinhood. Nothing is sent.`}
            className={cn(BUTTON, takeProfit != null && "border-amber-400/70 text-amber-200")}>Copy cut stop</button>
        )}
        {details && ticketButtons && held! >= 2 && (
          <button type="button" data-testid="position-trim" aria-expanded={open === "trim"} onClick={openTrim}
            title="Sell part of it: a closing ticket at the mark now, to copy into Robinhood. Nothing is sent." className={cn(BUTTON, pastLine && !book.robinhood_url && "px-5 text-sm sm:min-h-9")}>Trim ticket</button>
        )}
        {details && hasMore && (
          <button type="button" data-testid="position-more" aria-expanded={open === "more"} onClick={() => toggle("more")}
            className={BUTTON}>More</button>
        )}
        {details && open === "more" && <>
          {current && side ? (
            <button type="button" data-testid="position-levels" aria-expanded={false} onClick={() => toggle("levels")}
              title="Move the plan's stop or target (stock prices). The stop's alert is armed again at the new price. Nothing is sent." className={BUTTON}>Alert lines</button>
          ) : null}
          {floorStop && (
            <button type="button" data-testid="position-breakeven-stop"
              onClick={async () => { setOpen(null); setSaid(await copyText(floorStop.text) ? floorStop.said : `The clipboard refused the copy: stop ${floorStop.stop}, limit ${floorStop.limit}.`); }}
              title={`Copy a stop-limit sell of all ${held} at your cost (stop ${floorStop.stop}), to paste into Robinhood. Nothing is sent.`} className={BUTTON}>Copy breakeven stop</button>
          )}
          {roll && (
            <button type="button" data-testid="roll-open" onClick={() => { setOpen(null); openRollTicket(roll); }}
              title={`Close your ${roll.held} contract${roll.held === 1 ? "" : "s"} and open another (a later expiry or another strike), as one order on the Ticket. Nothing is sent.`}
              className={BUTTON}>Roll ticket</button>
          )}
          {closing.length > 0 && (
            <span data-testid="close-from-plan" className="inline-flex flex-wrap gap-1.5">
              {closing.map(t => (
                <button key={t.at} type="button" onClick={() => { setOpen(null); openClosingTicket(t); }}
                  title={`A closing sell of your ${t.contracts} contract${t.contracts === 1 ? "" : "s"} on the Ticket, priced for ${t.symbol} at ${priceText(t.level)}. Nothing is sent.`}
                  className={cn(BUTTON, "text-muted-foreground hover:text-foreground")}>
                  {CLOSING_LABEL[t.at]}
                </button>
              ))}
            </span>
          )}
        </>}
        <button type="button" data-testid="position-details" aria-expanded={details} onClick={() => { setOpen(null); setDetails(!details); }}
          title="The price and the stock now, tickets, your record here and the option's standing" className={QUIET}>{details ? "Hide details" : "Details"}</button>
      </div>
      {open === "levels" && current && side && (
        <LevelsEditor symbol={symbol} side={side} last={stock?.last ?? null} stop={current.stop} target={current.target} needStop={current.stop !== null}
          save={async (stop, target) => {
            const done = await savePlanLevels({ symbol, plan: current, side, stop, target });
            setSaved({ stop: done.stop, target: done.target });
            return done.text;
          }}
          onDone={words => { setOpen(null); setSaid(words); }}
          note={<p className="text-[11px] text-muted-foreground">The stop is the plan&apos;s phone alert, armed again at the new price from a live quote; the target is a line. Nothing is sent to Robinhood.</p>} />
      )}
      {open === "trim" && closeAll && held && (
        <div data-testid="position-trim-pick" className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-1.5 text-muted-foreground">Sell
            <input aria-label="Contracts to trim" inputMode="numeric" value={trimText} onChange={e => setTrimText(e.target.value.replace(/[^\d]/g, "").slice(0, 4))} className={cn(INPUT, "w-16")} />
            of {held}
          </label>
          <button type="button" data-testid="position-trim-open" disabled={!trimTicket} onClick={() => { if (trimTicket) { setOpen(null); openClosingTicket(trimTicket); } }} className={BUTTON}>Open ticket</button>
          <button type="button" onClick={() => setOpen(null)} className={QUIET}>Cancel</button>
          {!trimTicket && <span className="text-amber-300">{`A trim sells 1 to ${held - 1}; Close sells all ${held}.`}</span>}
        </div>
      )}
      {said && <p role="status" data-testid="position-said" className="text-emerald-300">{said}</p>}
      {details && !shown && <p className="tabular-nums"><YourRecord symbol={symbol} record={record} /></p>}
      {/* The details (break-even, what it is worth at expiry, Greeks, What if) come after what he acts on. */}
      {details && book.option && <OptionStanding row={row} rows={rows} fallback={fallback}
        levels={current ? { entry: current.entry ?? levels.entry, stop: current.stop, target: current.target } : levels} earnings={earnings} />}
    </section>
  );
}

/** The breakeven stop to copy: sell to close all ``held`` with a stop at his cost a share (``floor``) and a limit 5% under
 * it (at least $0.01), so a fast drop through the stop still has a price that fills. */
export function breakevenStopText(symbol: string, contract: string, held: number, floor: number) {
  const stop = `$${floor.toFixed(2)}`, limit = `$${Math.max(0.01, Math.floor(floor * 95) / 100).toFixed(2)}`;
  const what = contract.startsWith(`${symbol} `) ? contract : `${symbol} ${contract}`;
  return { stop, limit, text: `Sell to close ${held} ${what}\nStop limit: stop ${stop}, limit ${limit}`,
    said: `Copied: stop ${stop} (your cost), limit ${limit}. Paste it into Robinhood; nothing was sent.` };
}

// ------------------------------------------------------------------------------------------------ paper

/** A paper position: the same panel, on paper (no Roll). ``orders`` are the paper book's working orders. */
export function DeskPaperPosition({ position: p, orders = [] }: { position: PaperPosition; orders?: PaperWorkingOrder[] }) {
  const ticks = useDeskTicks([...p.legs.map(l => l.quote), p.symbol]);
  const [open, setOpen] = useState<"levels" | "trim" | "close" | "note" | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  const [noteText, setNoteText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pnl = paperPnl(p, ticks);
  const free = p.remaining - (p.held ?? 0);
  const stockTick = tickFor(ticks, p.symbol);
  const legTick = p.legs.length === 1 ? tickFor(ticks, p.legs[0].quote) : null;
  const breakEven = paperBreakEven(p);
  const days = p.expiry ? daysLeft(p.expiry, todayNewYork()) : null;
  const working = orders.filter(o => o.position === p.id);
  const toggle = (next: typeof open) => { setSaid(null); setError(null); setOpen(open === next ? null : next); };
  const saveNote = async (event: FormEvent) => {
    event.preventDefault();
    if (busy) return;
    setBusy(true); setError(null);
    try {
      await setPaperLevels(p.id, { note: noteText.trim() || null });
      setOpen(null); setSaid(noteText.trim() ? "Paper note saved." : "Paper note cleared.");
    } catch (e) { setError(e instanceof Error ? e.message : "Not saved."); } finally { setBusy(false); }
  };
  return (
    <section aria-label={`Paper position: ${p.label}`} data-testid="desk-paper-position" data-mode="paper" data-use="position"
      className={cn("space-y-2 rounded-md px-2.5 py-1.5 text-xs", MODE_FRAME.paper)}>
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 tabular-nums">
        <ModeMark mode="paper" className="self-center" />
        <span><span className="text-sm font-semibold text-foreground">{p.label}</span> <span className="text-muted-foreground">×{p.remaining.toLocaleString("en-US")}</span></span>
        <Fig label="P&L" testId="paper-position-pnl" className={cn(pnl?.stale && "opacity-60")}>
          {pnl ? <span className={pnl.pnl > 0 ? "text-emerald-300" : pnl.pnl < 0 ? "text-rose-300" : "text-muted-foreground"}>
            {pnl.pnl > 0 ? "+" : pnl.pnl < 0 ? "−" : ""}${Math.abs(pnl.pnl).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}{pnl.pct != null && ` (${pct(pnl.pct)})`}
          </span> : <span className="text-muted-foreground">no price yet</span>}
        </Fig>
        {legTick && p.instrument !== "stock" && <Fig label="Now" className={cn(legTick.stale && "opacity-60")}>{priceText(legTick.last)} a share</Fig>}
        {stockTick && <StockNow symbol={p.symbol} last={stockTick.last} change={stockTick.change_pct} live={!stockTick.stale} />}
      </div>
      <div data-testid="paper-position-plan" className="flex flex-wrap items-baseline gap-x-3 gap-y-1 tabular-nums">
        <Fig label="Entry">{p.stock != null ? priceText(p.stock) : "—"}</Fig>
        {p.exit_price != null && <Fig label="Exit" testId="paper-position-exit">option at {priceText(p.exit_price)}{p.exit_after_hour && " after 1h"}</Fig>}
        <Fig label="Stop" testId="paper-position-stop">{level(p.stop)}</Fig>
        <Fig label="Target" testId="paper-position-target">{level(p.target)}</Fig>
        {breakEven != null && <Fig label="Break-even">{priceText(breakEven)}</Fig>}
        {days != null && <Fig label="Expiry"><span className={cn(days <= 2 && "text-amber-300")}>{days < 0 ? "Expired" : `${days}d left`}</span></Fig>}
        {(p.stop != null || p.target != null) && <span className="text-muted-foreground">Close automatically {p.auto ? "on" : "off"}</span>}
        {working.map(o => <span key={o.id} data-testid="paper-position-order" className="text-muted-foreground">Working: {o.side === "close" ? "sell" : "buy"} {o.quantity} at {priceText(o.limit)}</span>)}
        {p.note && <span data-testid="paper-position-note" className="min-w-0 truncate text-muted-foreground">“{p.note}”</span>}
      </div>
      <div role="group" aria-label="Manage this paper position" data-testid="paper-position-actions" className="flex flex-wrap items-center gap-1.5">
        <button type="button" data-testid="paper-position-levels" aria-expanded={open === "levels"} onClick={() => toggle("levels")}
          title="Change this paper position's stop or target (stock prices). It never fills or closes by itself." className={BUTTON}>Stop / target</button>
        {free > 1 && <button type="button" data-testid="paper-position-trim" aria-expanded={open === "trim"} onClick={() => toggle("trim")} className={BUTTON}>Trim</button>}
        <button type="button" data-testid="paper-position-close" disabled={free <= 0} aria-expanded={open === "close"} onClick={() => toggle("close")}
          title={p.held ? `${p.held} held for a working sell limit` : "Close it on paper at the live bid, or with a limit"} className={BUTTON}>Close</button>
        <button type="button" data-testid="paper-position-note-button" aria-expanded={open === "note"} onClick={() => { setNoteText(p.note ?? ""); toggle("note"); }} className={BUTTON}>Note</button>
      </div>
      {open === "levels" && (
        <LevelsEditor symbol={p.symbol} side={p.bias} last={stockTick?.last ?? null} stop={p.stop} target={p.target} needStop={false}
          save={async (stop, target) => {
            const change: { stop?: number | null; target?: number | null } = {};
            if (stop !== p.stop) change.stop = stop;
            if (target !== p.target) change.target = target;
            if (!Object.keys(change).length) return "Nothing changed.";
            const saved = await setPaperLevels(p.id, change);
            return `Paper: stop ${level(saved.stop)}, target ${level(saved.target)}. Nothing was closed; Close automatically is ${p.auto ? "on" : "off"}.`;
          }}
          onDone={words => { setOpen(null); setSaid(words); }}
          note={<p className="text-[11px] text-muted-foreground">Stock prices. A change never fills or closes anything; with Close automatically on, the first bar past a level after this change sells.</p>} />
      )}
      {(open === "trim" || open === "close") && <CloseRow key={`${p.id}|${open}`} position={p} trim={open === "trim"} onDone={() => setOpen(null)} />}
      {open === "note" && (
        <form onSubmit={saveNote} className="flex flex-wrap items-center gap-2">
          <input autoFocus aria-label="Paper note" maxLength={280} value={noteText} onChange={e => setNoteText(e.target.value)} placeholder="Why you're in (one line)"
            className="min-h-11 min-w-0 flex-1 rounded-md border bg-background px-2 text-base sm:min-h-7 sm:text-xs" />
          <button type="submit" data-testid="paper-position-note-save" disabled={busy} className={BUTTON}>Save</button>
          <button type="button" onClick={() => setOpen(null)} className={QUIET}>Cancel</button>
        </form>
      )}
      {error && <p role="alert" className="text-amber-300">{error}</p>}
      {said && <p role="status" data-testid="paper-position-said" className="text-emerald-300">{said}</p>}
    </section>
  );
}
