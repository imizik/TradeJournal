"use client";

import { useMemo } from "react";
import { useKeptState } from "@/components/copilot/DeskMemory";
import { cn } from "@/lib/utils";
import type { ChatterState, FeedItem } from "@/components/copilot/DeskFeed";

/** One crowd row (``app/engine/crowd.py`` ``view``): a Feed item marked ``chatter`` with its outlet (``crowd``), the
 * StockTwits author's own Bullish/Bearish tag (``mood``), the known tickers it names (``symbols``), and ``mine`` when one
 * of them is held or planned. */
export type CrowdItem = FeedItem & { crowd?: "stocktwits" | "biz" | "bluesky" | "telegram"; mood?: "Bullish" | "Bearish" | null; symbols?: string[] };
/** The Feed's Market › Crowd pick: each source's state and the rows newest first. */
export type DeskCrowd = { state: ChatterState; sources: Record<string, ChatterState>; items: CrowdItem[] };

const PICKS = [["all", "All"], ["stocktwits", "StockTwits"], ["biz", "/biz/"], ["bluesky", "Bluesky"], ["telegram", "Telegram"]] as const;
type Pick = (typeof PICKS)[number][0];
const SHOWN = 80;

const clock = (at: number) => new Date(at * 1000).toLocaleTimeString("en-US", { timeZone: "America/New_York", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

/** The crowd tape: what StockTwits, /biz/, Bluesky and Telegram channels are saying, newest first, one dense row per post. Source picks and a
 * "My tickers" switch narrow it. A row opens the post at its source; its only other action is Ask the copilot. Never
 * counted as new, never Plan it, never in Mine or All. */
export function CrowdTape({ crowd, onAsk }: { crowd: DeskCrowd; onAsk(item: FeedItem): void }) {
  const [pick, setPick] = useKeptState<Pick>("desk.feed.crowd", "all");
  const [mineOnly, setMineOnly] = useKeptState<boolean>("desk.feed.crowd.mine", false);
  const counts = useMemo(() => {
    const n: Record<string, number> = { all: crowd.items.length };
    for (const item of crowd.items) n[item.crowd ?? ""] = (n[item.crowd ?? ""] ?? 0) + 1;
    return n;
  }, [crowd.items]);
  const mineCount = crowd.items.filter(i => i.mine).length;
  // A kept pick whose source has nothing this minute (or My tickers with none) falls back, so the tape never sits empty
  // behind a button that is not shown.
  const shown: Pick = pick === "all" || counts[pick] ? pick : "all";
  const mine = mineOnly && mineCount > 0;
  const rows = crowd.items.filter(i => (shown === "all" || i.crowd === shown) && (!mine || i.mine)).slice(0, SHOWN);
  const down = Object.entries(crowd.sources).filter(([, s]) => s === "unavailable").map(([name]) => name);
  const stale = Object.entries(crowd.sources).filter(([, s]) => s === "stale").map(([name]) => name);
  return (
    <div data-testid="feed-crowd" className="space-y-1.5">
      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
        <div role="group" aria-label="Crowd source" className="inline-flex flex-wrap gap-x-2.5">
          {PICKS.filter(([id]) => id === "all" || counts[id]).map(([id, label]) => (
            <button key={id} type="button" aria-pressed={shown === id} onClick={() => setPick(id)}
              className={cn("min-h-11 border-b text-xs sm:min-h-7", shown === id ? "border-foreground font-medium text-foreground" : "border-transparent text-muted-foreground hover:text-foreground")}>
              {label} <span className="tabular-nums text-muted-foreground">{counts[id] ?? 0}</span>
            </button>
          ))}
        </div>
        {mineCount > 0 && (
          <button type="button" aria-pressed={mine} onClick={() => setMineOnly(!mine)} data-testid="crowd-mine"
            className={cn("ml-auto min-h-11 rounded-full border px-2 text-xs sm:min-h-6", mine ? "border-foreground text-foreground" : "text-muted-foreground hover:text-foreground")}>
            My tickers <span className="tabular-nums">{mineCount}</span>
          </button>
        )}
      </div>
      {rows.length === 0 ? (
        <p className="rounded-md border bg-card px-3 py-2.5 text-xs text-muted-foreground">Nothing here right now.</p>
      ) : (
        <ol aria-label="Crowd tape" className="max-h-[70vh] divide-y overflow-y-auto rounded-lg border bg-card">
          {rows.map(item => <CrowdRow key={item.id} item={item} onAsk={onAsk} />)}
        </ol>
      )}
      <p data-testid="feed-crowd-note" className="px-1 text-[11px] text-muted-foreground">
        {down.length > 0 && `${down.join(", ")} could not be read; showing the last rows. `}
        {stale.length > 0 && `${stale.join(", ")} not updated in 10 min. `}
        Read every minute from free public feeds. Posts are other people&apos;s, not advice.
      </p>
    </div>
  );
}

function CrowdRow({ item, onAsk }: { item: CrowdItem; onAsk(item: FeedItem): void }) {
  const author = item.detail?.split(" · ").find(p => p.startsWith("@")) ?? null;
  return (
    <li data-testid="crowd-item" data-mine={item.mine || undefined} className={cn("group/crowd min-w-0 px-3 py-1.5", item.mine && "border-l-2 border-l-foreground")}>
      <p className="flex min-w-0 items-center gap-1.5 text-[11px] text-muted-foreground">
        <span data-testid="crowd-source" className="whitespace-nowrap rounded border px-1 py-px">{item.source}</span>
        <span className="tabular-nums">{clock(item.at)}</span>
        {author && <span className="truncate">{author}</span>}
        {item.mood && (
          <span data-testid="crowd-mood" className={item.mood === "Bullish" ? "text-emerald-600 dark:text-emerald-400" : "text-red-600 dark:text-red-400"}>{item.mood}</span>
        )}
        <span className="ml-auto flex shrink-0 gap-1">
          {(item.symbols ?? []).slice(0, 3).map(s => <span key={s} className="font-semibold text-foreground">{s}</span>)}
        </span>
      </p>
      <p className="line-clamp-4 break-words text-[13px] leading-snug text-foreground">{item.text}</p>
      <span className="flex gap-3 text-[11px] text-muted-foreground md:[@media(hover:hover)]:hidden md:[@media(hover:hover)]:group-hover/crowd:flex md:[@media(hover:hover)]:group-focus-within/crowd:flex">
        {item.url && <a href={item.url} target="_blank" rel="noopener noreferrer nofollow" className="hover:text-foreground hover:underline">Open</a>}
        <button type="button" onClick={() => onAsk(item)} className="hover:text-foreground hover:underline">Ask the copilot</button>
      </span>
    </li>
  );
}
