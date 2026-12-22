"use client";

/**
 * Right now (docs/copilot-lab.md § The desk, Right now): the copilot's column before a conversation has a word in it.
 * Instead of an empty column with a hint, each open position that needs a look, most urgent first, in one line of what
 * is true now (past its cut line or stop, near its stop, expiring today or tomorrow, giving back) and one question to
 * ask about it. The line opens the position on the desk; the button asks the copilot. With nothing needing him, one
 * quiet line says so; a cut line with no price yet is never called clear. It reads nothing of its own: the thread list's rows and the shared live prices, as the book does.
 * Past a cut line or stop there is no question for Claude (the Nov 27, 2026 leak replay: Claude's cut-or-hold calls lost
 * to always cutting, so the cut stays a plain rule): Robinhood, and Cut it / Holding
 * +15m, each saved as a ``decision`` day-journal entry. Nothing here places an order.
 * The two guards of thesis v2 (lib/guards.ts) speak here as they do on the phone: over the size cap on tomorrow's
 * expiry leads the list with how many to sell and Robinhood beside it, no question for the copilot; the hour guard adds
 * "hour up" to a position past its cut line.
 */

import { needRank, overCut, pastCut, positionRows, useNowMs } from "@/components/copilot/Cockpit";
import { guardsFor, sizeWords } from "@/lib/guards";
import { useState } from "react";
import { daysTo, saveCutDecision, type DeskThread } from "@/lib/desk";
import { rowNow, useDeskTicks } from "@/lib/deskTicks";
import { cn } from "@/lib/utils";

const SMALL = "inline-flex min-h-11 shrink-0 items-center rounded-md border px-2.5 text-xs font-medium text-foreground hover:bg-secondary sm:min-h-8";
const premium = (value: number) => `$${value.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

/** ``cut``: past its cut line or plan stop, answered by the plain rule (no question for the copilot). */
type Item = { row: DeskThread; rank: number; risk: boolean; cut: boolean; what: string; ask: string; button: string;
  /** Over the size guard's cap: Robinhood beside it, no question for the copilot. */
  guard?: boolean };

const clock = (at: number) => new Date(at).toLocaleTimeString("en-US", { timeZone: "America/New_York", hour: "numeric", minute: "2-digit" });

/** What is true now about one position, in words, and the question it raises; null when nothing about it needs a look. */
export function rightNowItem(row: DeskThread, day: string, ticks: ReturnType<typeof useDeskTicks>, nowMs: number = Date.now()): Item | null {
  const book = row.book;
  if (!book) return null;
  const contract = row.title;
  const option = row.instrument !== "stock" && !!book.expiry;
  const left = option ? daysTo(book.expiry!, day) : null;
  const expiring = left === 0 ? "expires today" : left === 1 ? "expires tomorrow" : null;
  const now = rowNow(book, ticks).price;
  const parts: string[] = [];
  let risk = false;
  let cut = false;
  let ask: string;
  const button = "Ask";
  const past = pastCut(book, ticks);
  const guard = guardsFor(book, row.instrument, nowMs, past);
  if (guard.size) {
    parts.push(sizeWords(guard.size));
    if (past) parts.push(`past cut ${premium(book.cut_line! / 100)}`);
    if (guard.hour?.state === "under") parts.push("hour up");
    if (!past && book.state === "past_stop") parts.push("past its stop");
    // Past a cut line or stop as well: its I cut it / Holding +15m stay, under the size words.
    const cutToo = past || book.state === "past_stop";
    return { row, rank: -1, risk: true, cut: cutToo, guard: !cutToo, what: parts.join(" · "),
      ask: cutToo ? (past ? `Past cut line ${premium(book.cut_line! / 100)} on the desk` : "Past its plan's stop on the desk") : "", button };
  }
  if (past) {
    risk = cut = true;
    parts.push(`past cut ${premium(book.cut_line! / 100)}${now != null ? ` · now ${premium(now)}` : ""}`);
    if (guard.hour?.state === "under") parts.push(guard.hour.at ? `hour up at ${guard.hour.at}` : "held past the hour");
    ask = `Past cut line ${premium(book.cut_line! / 100)}${now != null ? ` at ${premium(now)}` : ""} on the desk`;
  } else if (book.state === "past_stop") {
    risk = cut = true;
    parts.push("past its stop");
    ask = "Past its plan's stop on the desk";
  } else if (book.state === "near_stop") {
    risk = true;
    parts.push(book.stop_pct != null ? `${Math.abs(book.stop_pct).toFixed(1)}% to stop` : "near its stop");
    ask = `${contract} is near its stop. What would make me cut it?`;
  } else if (book.state === "giving_back") {
    const over = overCut(book, ticks);
    parts.push(over != null ? `giving back · ${Math.round(over)}% over cut ${premium(book.cut_line! / 100)}` : "giving back");
    ask = `${contract} is giving back its gain. Why, and what would make me cut it?`;
  } else if (expiring) {
    ask = `${contract} ${expiring}. What are my choices before the close?`;
  } else return null;
  if (expiring) parts.push(expiring);
  return { row, rank: needRank(row, day, ticks), risk, cut, what: parts.join(" · "), ask, button };
}

export function DeskRightNow({ rows, day, onOpen, onAsk, onlyNeeds = false, bell = false, onSaid }: {
  rows: DeskThread[]; day: string; onOpen(row: DeskThread): void; onAsk(text: string): void;
  /** Beside the Feed: nothing at all unless something needs a look. */
  onlyNeeds?: boolean;
  /** In the bell's Needs you now (DeskBell.tsx): only the guards' lines (past a cut line or stop, over the size cap),
   * with no box, heading or all-clear of its own. */
  bell?: boolean;
  /** He answered a cut line (I cut it, or Holding): the bell stops counting that position until this time. */
  onSaid?(key: string, until: number): void;
}) {
  const open = positionRows(rows).filter(r => !r.hidden && r.book);
  // His answer to a cut line stands until its check-again time; then the buttons come back if it is still under.
  const [said, setSaid] = useState<Record<string, { text: string; until: number }>>({});
  const [failed, setFailed] = useState<Record<string, boolean>>({});
  const decide = async (item: Item, choice: "Exiting" | "Holding") => {
    const at = Date.now() + 15 * 60_000;
    const what = choice === "Exiting" ? `${item.ask}; said Cut it` : `${item.ask}; holding, check again at ${clock(at)}`;
    setFailed(f => ({ ...f, [item.row.key]: false }));
    try {
      await saveCutDecision(item.row.symbol!, choice, what);
      onSaid?.(item.row.key, at);
      setSaid(s => ({ ...s, [item.row.key]: { until: at, text: choice === "Exiting" ? "Saved: cutting it. Sell it in Robinhood." : `Holding. Check again at ${clock(at)}.` } }));
    } catch {
      setFailed(f => ({ ...f, [item.row.key]: true }));  // the buttons stay, to try again
    }
  };
  const ticks = useDeskTicks(open.flatMap(r => [r.book?.tick?.quote, r.symbol]));
  const nowMs = useNowMs(30_000);
  if (!open.length) return null;
  const items = open.flatMap(r => rightNowItem(r, day, ticks, nowMs) ?? []).filter(item => !bell || item.cut || item.guard)
    .sort((a, b) => a.rank - b.rank || Number(b.risk) - Number(a.risk));
  // A cut line with no price to hold it against cannot be checked: never an all-clear for it.
  const listed = new Set(items.map(i => i.row.key));
  const unchecked = open.filter(r => !listed.has(r.key) && r.book!.cut_line != null && !r.book!.planned && rowNow(r.book, ticks).price == null).length;
  const uncheckedLine = unchecked > 0 && (
    <p data-testid="right-now-unchecked" className="border-t px-3 py-2 text-xs text-muted-foreground">
      No price yet for {unchecked === 1 ? "1 position" : `${unchecked} positions`} with a cut line: not checked against it.
    </p>
  );
  if ((onlyNeeds || bell) && !items.length) return bell ? uncheckedLine || null : null;
  return (
    <section aria-label={bell ? "Guards" : "Right now"} data-testid="right-now" className={cn(!bell && "rounded-lg border bg-card", onlyNeeds && "mb-2", bell && "[&_li]:px-4 [&_p]:px-4")}>
      {!bell && <h2 className="px-3 pb-1 pt-2.5 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">Right now</h2>}
      {items.length ? (
        <ul>
          {items.map(item => (
            <li key={item.row.key} data-testid="right-now-item" className={cn("flex items-center gap-2 border-t px-3 py-2", item.cut && "flex-wrap")}>
              {/* Past a cut line or stop: its actions on their own line, under the whole contract and what is true. */}
              <button type="button" onClick={() => onOpen(item.row)} aria-label={`Open ${item.row.title}`}
                className={cn("min-w-0 flex-1 text-left hover:underline", item.cut && "basis-full")}>
                <span className="block truncate text-sm font-semibold text-foreground">{item.row.title}</span>
                <span data-testid="right-now-what" className={cn("block text-xs tabular-nums", item.guard ? "font-semibold text-amber-300" : item.risk ? "text-rose-300" : "text-muted-foreground")}>{item.what}</span>
              </button>
              {(item.cut || item.guard) && item.row.book?.robinhood_url && (
                <a href={item.row.book.robinhood_url} target="_blank" rel="noreferrer" data-testid="right-now-robinhood"
                  className={SMALL}>Robinhood</a>
              )}
              {item.guard ? null : item.cut ? (said[item.row.key]?.until > nowMs ? (
                <span role="status" data-testid="right-now-said" className="shrink-0 text-xs text-emerald-300">{said[item.row.key].text}</span>
              ) : item.row.symbol ? <>
                <button type="button" data-testid="right-now-cut" onClick={() => void decide(item, "Exiting")} className={SMALL}>I cut it</button>
                <button type="button" data-testid="right-now-hold" onClick={() => void decide(item, "Holding")} className={SMALL}>Holding +15m</button>
                {failed[item.row.key] && <span role="alert" data-testid="right-now-not-saved" className="shrink-0 text-xs text-amber-300">Not saved. Try again.</span>}
              </> : null) : (
                <button type="button" data-testid="right-now-ask" onClick={() => onAsk(item.ask)} className={SMALL}>
                  {item.button}
                </button>
              )}
            </li>
          ))}
        </ul>
      ) : unchecked > 0 ? null : (
        <p data-testid="right-now-calm" className="border-t px-3 py-2 text-sm text-muted-foreground">
          Nothing needs you · {open.length} open, none past a cut line or stop.
        </p>
      )}
      {uncheckedLine}
    </section>
  );
}
