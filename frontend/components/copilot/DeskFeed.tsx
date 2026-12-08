"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type MutableRefObject } from "react";
import Link from "next/link";
import { ArrowLeft, ExternalLink } from "lucide-react";
import { deskGet, everyDeskMinute } from "@/lib/deskMinute";
import { useKeptState } from "@/components/copilot/DeskMemory";
import { cn } from "@/lib/utils";
import type { ChainPick } from "@/components/copilot/DeskChain";
import { UnusualList, type UnusualReply } from "@/components/copilot/DeskUnusual";
import { FOCUSED, ScannerList, useInView, type DeskScannerReply, type DeskScannerRow } from "@/components/copilot/DeskScanner";
import { RadarPaperIt } from "@/components/copilot/RadarDecision";
import { todayNewYork } from "@/lib/charts";
import type { FeedLink } from "@/lib/copilot";
import { FoldMore, useFolds } from "@/components/copilot/DeskUse";
import { recordVisit } from "@/lib/radar";
import { CrowdTape, type DeskCrowd } from "@/components/copilot/DeskCrowd";

export type FeedSource = "Alert" | "Plan" | "Radar" | "Radar setup" | "News" | "Calendar" | "Copilot note" | "TradingView" | "r/wallstreetbets" | "NYT" | "Macro" | "WSB" | "StockTwits" | "/biz/";
/** One feed row (``app/engine/desk_feed.py``). ``plan``: "setup" (a Radar setup card's own Plan it) or "own" (his own
 * position or plan); never on news, calendar or Radar events. */
export type FeedItem = {
  id: string; source: FeedSource; at: number; has_time: boolean; symbol: string | null; text: string; detail: string | null;
  publisher: string | null; url: string | null; href: string | null; investigation_id: string | null; radar_event_id: string | null;
  setup: { id: string; event_id: string; words: string; levels_line: string; contract_line: string | null; record: string | null;
    paper_record: string | null; plan_state: string; investigation_id: string | null;
    /** For Paper it: which way, the stop (the invalidation) and the candidate contract. */
    direction?: "up" | "down"; invalidation?: number; contract?: { option_type: "call" | "put"; expiry: string; strike: number } | null } | null;
  plan: "setup" | "own" | null; mine: boolean; upcoming: boolean; chatter?: boolean;
  /** A chatter buzz row whose counts are not current: shown grey. */
  stale?: boolean;
};
/** One buzz chip (``app/engine/chatter.py`` ``buzz``): ApeWisdom's r/wallstreetbets mentions in the last 24h against
 * the 24h before (``multiple`` null when none were counted then) and the rank change. ``stale``: counts not updated
 * since ``as_of``, shown grey with that time. */
export type ChatterBuzz = { symbol: string; count: number; before: number | null; multiple: number | null; rank: number | null;
  rank_before: number | null; climbed: number | null; held: boolean; as_of: number; stale: boolean };
export type ChatterState = "on" | "stale" | "not set up" | "unavailable";
/** The Feed's chatter block: shown only behind its own Chatter filter, never in ``items``. */
export type DeskChatter = { sources: Record<string, ChatterState>; buzz: ChatterBuzz[]; items: FeedItem[] };
/** The Feed's Market › Macro pick (``app/engine/macro_news.py``): the curated market and macro wire, one story per event
 * with its outlets in ``detail``; rows marked ``chatter`` (never new, never Plan it). ``down``: feeds not read last pass. */
export type DeskMacro = { state: ChatterState; down: string[]; as_of?: number; items: FeedItem[] };
/** ``tradingview.last_at``: when his newest stored TradingView alert (on a ticker he follows) came in, or null. */
export type DeskFeedBody = { as_of: string; now: number; day: string; items: FeedItem[]; total: number;
  sources: Record<string, string>; unavailable: string[]; chatter?: DeskChatter; macro?: DeskMacro; crowd?: DeskCrowd; tradingview?: { last_at: number | null } };

const SEEN_KEY = "desk.feed.seen.v1";
/** The Feed row's secondary actions: a plain link, no box. */
const QUIET = "inline-flex min-h-11 items-center gap-1 underline-offset-2 hover:text-foreground hover:underline sm:min-h-0";
const ACTION = "inline-flex min-h-11 items-center gap-1 rounded-md border px-2.5 text-xs text-muted-foreground hover:bg-secondary hover:text-foreground sm:min-h-7";
/** The Feed's four groups: what is his, ideas he could act on, the market's news, and everything. Ideas and Market each
 * carry a small second row (Radar, Scanner, Unusual options; News & calendar, Chatter) when there is more than one. */
const GROUPS = [["mine", "Mine"], ["ideas", "Ideas"], ["market", "Market"], ["all", "All"]] as const;
type Group = (typeof GROUPS)[number][0];
/** The group he picked last, kept in this browser so a reload opens the Feed where he left it. */
const GROUP_KEY = "desk.feed.group.v1";
type Idea = "radar" | "scanner" | "unusual";
type MarketPick = "news" | "macro" | "chatter" | "crowd";
/** What the list shows: a group, or one of its second row's picks. */
type Filter = "mine" | "all" | Idea | MarketPick;
const RADAR: readonly FeedSource[] = ["Radar", "Radar setup"];
const isRadar = (item: FeedItem) => RADAR.includes(item.source);

const ny = (at: number, options: Intl.DateTimeFormatOptions) => new Date(at * 1000).toLocaleString("en-US", { timeZone: "America/New_York", ...options });
/** "10:40" today, "Thu 08:30" on another day; a date-only item reads "Today" or "Thu". */
export function feedWhen(item: Pick<FeedItem, "at" | "has_time">, day: string): string {
  const other = new Date(item.at * 1000).toLocaleDateString("en-CA", { timeZone: "America/New_York" }) !== day;
  const clock = ny(item.at, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  const weekday = ny(item.at, { weekday: "short" });
  if (!item.has_time) return other ? weekday : "Today";
  return other ? `${weekday} ${clock}` : clock;
}

/** "just now", "12 min ago", "2 h ago": how long before the feed's read a TradingView alert came in. */
export function feedAgo(at: number, now: number): string {
  const minutes = Math.floor(Math.max(0, now - at) / 60);
  return minutes < 1 ? "just now" : minutes < 60 ? `${minutes} min ago` : `${Math.floor(minutes / 60)} h ago`;
}

/** Under Mine on a day with no TradingView alert yet: when the last one came ("Thu 15:42" this week, else "Oct 30"),
 * so a quiet webhook shows as quiet. Nothing when there has never been one, or one came today. */
export function tradingViewQuiet(data: DeskFeedBody): string | null {
  const last = data.tradingview?.last_at ?? null;
  if (last === null || data.items.some(i => i.source === "TradingView")) return null;
  if (new Date(last * 1000).toLocaleDateString("en-CA", { timeZone: "America/New_York" }) === data.day) return null;
  const when = data.now - last < 6 * 86_400 ? feedWhen({ at: last, has_time: true }, data.day) : ny(last, { month: "short", day: "numeric" });
  return `No TradingView alerts today. Last one ${when}.`;
}

/** The question "Ask the copilot" puts in the box, unsent: the item as the feed shows it. A headline is quoted as the
 * publisher's words, named as such. */
export function feedQuestion(item: FeedItem, day: string): string {
  const when = feedWhen(item, day);
  if (item.chatter) {
    return `About this ${item.source} item (${when}${item.symbol ? `, ${item.symbol}` : ""}), quoted as posted: "${item.text}". What is it about, and does it touch my positions or plans?`;
  }
  if (item.source === "TradingView") {
    return `About my TradingView alert (${when}${item.symbol ? `, ${item.symbol}` : ""}): "${item.text}". What is the chart doing now, and does it touch my positions or plans?`;
  }
  if (item.source === "News") {
    return `About the ${item.publisher ?? "news"} headline on ${item.symbol ?? "the market"} (${when}), quoted: "${item.text}". What is it about, and does it touch my positions or plans?`;
  }
  return `About this ${item.source.toLowerCase()} (${when}${item.symbol ? `, ${item.symbol}` : ""}): "${item.text}". What is behind it, and does it touch my positions or plans?`;
}

function readSeen(): number | null {
  try { const v = Number(window.localStorage.getItem(SEEN_KEY)); return Number.isFinite(v) && v > 0 ? v : null; } catch { return null; }
}
function saveSeen(at: number) {
  try { window.localStorage.setItem(SEEN_KEY, String(at)); } catch { /* this visit only */ }
}

/** The feed, read once a minute while the lab is on; the tab's count needs it before the tab is opened. */
export function useDeskFeed(on: boolean): { data: DeskFeedBody | null; failed: boolean } {
  const [data, setData] = useState<DeskFeedBody | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!on) return;
    const controller = new AbortController();
    const load = () => deskGet("/copilot/desk/feed", controller.signal)
      // A refusal is read through too, so the request ends (an unread body holds it open).
      .then(async r => (r.ok ? r.json() : r.text().catch(() => "").then(() => Promise.reject(new Error(String(r.status))))))
      .then((body: DeskFeedBody) => { setData(body); setFailed(false); })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    load();
    const stop = everyDeskMinute(load); // the shared minute: one request with the desk's other reads, none while hidden
    return () => { controller.abort(); stop(); };
  }, [on]);
  return { data, failed };
}

/** How many of his own items (Mine: his book, plans and day) arrived since the Feed was last opened in this browser; on a
 * first visit, all of today's so far. Ideas and the market's news never count: the tab badges only what is his. */
export function useFeedNew(data: DeskFeedBody | null, open: boolean): { count: number; since: number | null } {
  const [seen, setSeen] = useState<number | null | undefined>(undefined);
  const [since, setSince] = useState<number | null>(null); // what counted as new when the tab opened, for its dots
  useEffect(() => { setSeen(readSeen()); }, []); // eslint-disable-line react-hooks/set-state-in-effect -- the store is read after hydration
  useEffect(() => {
    if (!open || !data || seen === undefined) return;
    setSince(prev => prev ?? seen ?? 0); // eslint-disable-line react-hooks/set-state-in-effect -- opening the tab marks it looked at
    saveSeen(data.now);
    setSeen(data.now);
  }, [open, data, seen]);
  useEffect(() => { if (!open) setSince(null); }, [open]); // eslint-disable-line react-hooks/set-state-in-effect -- closed: the next open counts afresh
  const count = !data || seen === undefined ? 0 : data.items.filter(i => i.mine && !i.upcoming && i.at > (seen ?? 0)).length;
  return { count, since };
}

/**
 * The Feed, beside the copilot (docs/copilot-lab.md § The desk): one stream of what the app already knows today, from
 * ``GET /copilot/desk/feed``, in four groups: **Mine** (the default: his book, plans and day), **Ideas** (things he could
 * act on that are not his yet: Radar's events and setup cards, the setup scanner's candidates while it is on, and unusual
 * options on his held and watched names, one tap apart on a small second row), **Market** (the rest: headlines and the
 * calendar, and Chatter beside them while a chatter source has rows) and **All** (Mine, Radar and Market's news
 * together, never the Scanner, Unusual or Chatter lists). Tapping a symbol shows that symbol's story, with a way back.
 * Each row: its source, time, symbol and words, and the same small actions: Ask the copilot, Open in Charts, the
 * headline at its publisher, and Plan it only on a Radar setup card or his own position or plan. Facts only; nothing here
 * is an order. A source that could not be read is left out quietly. The copilot's own questions (What matters right
 * now?, Review my week) are in the copilot and ⌘K, not repeated here.
 * **TradingView** rows (under Mine, counted as new): his own alerts that reached the webhook today, with what fired, the
 * price then and how long ago; Show on chart puts the ticker on the desk chart (its marker there), On Signals opens the
 * stored alert. A day with none says once, in grey, when the last one came; never a sound or a pop-up.
 * **Chatter** (r/wallstreetbets buzz from ApeWisdom's counts, NYT headlines): its rows never show under the other picks,
 * never count as new, and carry only Ask the copilot and their link; what a chatter source did not deliver is said only
 * under it.
 * **Unusual options** (``DeskUnusual``): unusual contracts on his held and watched names; a row selects the contract in
 * the Chain tab. **Scanner** (``DeskScanner``), while the setup scanner is switched on: today's candidates; a row opens
 * the ticker on the desk chart with the scanner's levels. Neither counts as new or mixes into the other picks.
 */
/** The Feed's picks as they stand, and a way to put them back: a desk move's Undo (the Radar place) restores them. */
export type FeedPicks = { take(): () => void };

export default function DeskFeed({ data, failed, since, onAsk, onPlan, onChart, unusual = null, onUnusual, scanner = null, onScanner, onScannerPlan, focus = null, picks, paperMode = false }: {
  paperMode?: boolean;
  data: DeskFeedBody | null; failed: boolean; since: number | null; onAsk(item: FeedItem): void; onPlan(item: FeedItem): void;
  /** A row's Show on chart: its ticker on the desk chart, in place (a TradingView alert's marker sits there). */
  onChart?(symbol: string): void;
  unusual?: UnusualReply | null; onUnusual?(pick: ChainPick): void;
  scanner?: DeskScannerReply | null; onScanner?(row: DeskScannerRow): void; onScannerPlan?(href: string): void;
  /** A ping's card (the desk's ?feed=): the Feed opens on Ideas › its kind with that card picked and in view. */
  focus?: FeedLink | null;
  /** Filled in by the Feed: the desk's Undo of a move that changed its picks. */
  picks?: MutableRefObject<FeedPicks | null>;
}) {
  // The picks hold while he stays on the desk (a link that reopens it included), so the Feed is where he left it; the
  // group he picks is also kept in this browser (``GROUP_KEY``), so a reload opens on it. A ping's link is not his pick.
  const [group, keepGroup] = useKeptState<Group>("desk.feed.group", "mine");
  const setGroup = useCallback((next: Group) => {
    keepGroup(next);
    try { window.localStorage.setItem(GROUP_KEY, next); } catch { /* this visit only */ }
  }, [keepGroup]);
  useEffect(() => {
    try { const saved = window.localStorage.getItem(GROUP_KEY); if (GROUPS.some(([id]) => id === saved)) keepGroup(saved as Group); } catch { /* Mine */ }
  }, [keepGroup]); // read after hydration; a ping's link below still wins
  const [ideaPick, setIdea] = useKeptState<Idea>("desk.feed.idea", "radar");
  const [marketPick, setMarket] = useKeptState<MarketPick>("desk.feed.market", "news");
  const [symbol, setSymbol] = useState<string | null>(null);
  const now = useRef({ group, ideaPick, symbol });
  useEffect(() => { now.current = { group, ideaPick, symbol }; });
  useEffect(() => {
    if (!picks) return;
    picks.current = { take: () => { const was = now.current; return () => { keepGroup(was.group); setIdea(was.ideaPick); setSymbol(was.symbol); }; } };
    return () => { picks.current = null; };
  }, [picks, keepGroup, setIdea]);
  // Once per link (the desk remounts for each) and per Radar shortcut (I, ⌘K › Radar), off any symbol's story.
  // The macro digest's ping (?feed=macro) opens Market › Macro instead.
  useEffect(() => { if (focus) { if (focus.kind === "macro") { keepGroup("market"); setMarket("macro"); } else { keepGroup("ideas"); setIdea(focus.kind); } setSymbol(null); } }, [focus, keepGroup, setIdea, setMarket]); // eslint-disable-line react-hooks/set-state-in-effect -- a link or the shortcut moves the Feed
  const chatter = data?.chatter ?? null;
  const chatterOn = (chatter?.items.length ?? 0) > 0;
  const macro = data?.macro ?? null;
  const macroOn = (macro?.items.length ?? 0) > 0;
  const crowd = data?.crowd ?? null;
  const crowdOn = (crowd?.items.length ?? 0) > 0;
  const scannerOn = !!scanner && scanner.state !== "off";
  const idea: Idea = ideaPick === "scanner" && !scannerOn ? "radar" : ideaPick;
  // Chatter folded away on the desk (DeskUse.tsx) waits in the Market row's More until shown for now.
  const folds = useFolds();
  const chatterShown = chatterOn && !folds.hidden("feed.chatter");
  const marketShown: MarketPick = (marketPick === "chatter" && !chatterShown) || (marketPick === "macro" && !macroOn)
    || (marketPick === "crowd" && !crowdOn) ? "news" : marketPick;
  const filter: Filter = group === "ideas" ? idea : group === "market" ? marketShown : group;
  // Chatter gone (nothing to show this minute): back to News & calendar for good, so it never reopens without a tap.
  useEffect(() => { if (data && ((marketPick === "chatter" && !chatterOn) || (marketPick === "macro" && !macroOn) || (marketPick === "crowd" && !crowdOn))) setMarket("news"); }, [marketPick, data, chatterOn, macroOn, crowdOn, setMarket]); // follows the feed's own read
  // Record one Radar visit each time the Radar ideas list becomes visible, so hits seen here do not stay marked new.
  const radarVisible = since !== null && !!data && !failed && !symbol && group === "ideas" && idea === "radar";
  const wasRadarVisible = useRef(false);
  useEffect(() => {
    if (radarVisible && !wasRadarVisible.current) recordVisit().catch(() => {});
    wasRadarVisible.current = radarVisible;
  }, [radarVisible]);
  const items = useMemo(() => {
    if (filter === "macro" && !symbol) return macro?.items ?? [];
    if ((filter === "chatter" || filter === "unusual" || filter === "scanner") && !symbol) return filter === "chatter" ? chatter?.items ?? [] : [];
    const all = (data?.items ?? []).filter(i => !i.chatter);
    if (symbol) return all.filter(i => i.symbol === symbol);
    // Mine: his book, plans and day. Radar: every Radar event and setup card. News & calendar: the rest that is not his.
    return all.filter(i => filter === "all" || (filter === "mine" ? i.mine : filter === "radar" ? isRadar(i) : !i.mine && !isRadar(i)));
  }, [data, chatter, macro, filter, symbol]);
  const day = data?.day ?? "";
  const notMine = (data?.items ?? []).filter(i => !i.mine).length;
  // Radar's rows today, shown in grey on Ideas while another group is up: Radar is one tap away and says if it has anything.
  const radarCount = (data?.items ?? []).filter(i => !i.chatter && isRadar(i)).length;
  const ideas: readonly (readonly [Idea, string])[] = [["radar", "Radar"], ...(scannerOn ? [["scanner", "Scanner"] as const] : []), ["unusual", "Unusual options"]];
  const marketPicks: readonly (readonly [MarketPick, string])[] = [["news", "News & calendar"], ...(macroOn ? [["macro", "Macro"] as const] : []),
    ...(crowdOn ? [["crowd", "Crowd"] as const] : []),
    ...(chatterShown ? [["chatter", "Chatter"] as const] : [])];
  const markets = marketPicks.length > 1 ? marketPicks : [];
  const macroNote = filter === "macro" && !symbol ? macroWhy(macro, day) : null;
  const chatterNote = chatterWhy(chatter);
  const quietLine = data && filter === "mine" && !symbol ? tradingViewQuiet(data) : null;

  return (
    <section aria-label="Feed" data-testid="desk-feed" className="space-y-2">
      {symbol ? (
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" onClick={() => setSymbol(null)} className={ACTION}><ArrowLeft size={13} aria-hidden />All items</button>
          <span className="text-sm"><span className="font-semibold">{symbol}</span><span className="text-muted-foreground"> · its story today</span></span>
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
          <div role="group" aria-label="Show" className="inline-flex flex-wrap rounded-md border p-0.5">
            {GROUPS.map(([id, label]) => (
              <button key={id} type="button" aria-pressed={group === id} onClick={() => setGroup(id)} data-use={`feed.${id}`}
                className={cn("min-h-11 rounded px-2.5 text-xs sm:min-h-7", group === id ? "bg-secondary font-medium text-foreground" : "text-muted-foreground hover:text-foreground")}>
                {label}
                {id === "ideas" && group !== "ideas" && radarCount > 0 && (
                  <span data-testid="feed-ideas-radar" aria-hidden title={`${radarCount} Radar today`} className="ml-1 tabular-nums text-muted-foreground">{radarCount}</span>
                )}
              </button>
            ))}
          </div>
          {group === "ideas" && <SubPicks<Idea> label="Ideas" picks={ideas} value={idea} onPick={setIdea} />}
          {group === "market" && markets.length > 0 && <SubPicks<MarketPick> label="Market" picks={markets} value={marketShown} onPick={setMarket} use={{ chatter: "feed.chatter" }} />}
          {group === "market" && chatterOn && <FoldMore ids={["feed.chatter"]} onOpen={() => setMarket("chatter")} />}
        </div>
      )}
      {filter === "chatter" && !symbol && chatter && <div data-use="feed.chatter" className="contents"><ChatterHead chatter={chatter} day={day} /></div>}
      {filter === "crowd" && !symbol && crowd ? <CrowdTape crowd={crowd} onAsk={onAsk} />
        : filter === "unusual" && !symbol ? <UnusualList reply={unusual} onPick={pick => onUnusual?.(pick)} />
        : filter === "scanner" && !symbol ? <ScannerList paperMode={paperMode} reply={scanner} onOpen={row => onScanner?.(row)} onPlan={href => onScannerPlan?.(href)}
          focused={focus?.kind === "scanner" ? focus.id : null} /> : <>
      {!data && (failed ? <p className="text-xs text-muted-foreground">The feed could not be read right now.</p>
        : <p className="text-xs text-muted-foreground">Reading the feed…</p>)}
      {data && !items.length && (
        <p className="rounded-md border bg-card px-3 py-2.5 text-xs text-muted-foreground">
          {filter === "mine" && !symbol && notMine ? `Nothing on your book or plans yet today. Ideas and Market have ${notMine}.` : "Nothing here yet today."}
        </p>
      )}
      {items.length > 0 && (
        <ol className="divide-y rounded-lg border bg-card">
          {items.map((item, i) => (
            <FeedRow key={item.id} item={item} day={day} fresh={!item.chatter && since !== null && !item.upcoming && item.at > since}
              focused={focus?.kind === "radar" && !!focus.id && item.radar_event_id === focus.id}
              ahead={!item.chatter && item.upcoming && !items[i - 1]?.upcoming} now={data?.now ?? 0} story={!!symbol} paperMode={paperMode} onSymbol={setSymbol} onAsk={onAsk} onPlan={onPlan} onChart={onChart} />
          ))}
        </ol>
      )}
      {data && filter !== "chatter" && filter !== "macro" && data.total > data.items.length && !symbol && (
        <p className="px-1 text-xs text-muted-foreground">Showing the first {data.items.length} of {data.total}.</p>
      )}
      {quietLine && <p data-testid="feed-tradingview-quiet" className="px-1 text-xs text-muted-foreground">{quietLine}</p>}
      {macroNote && <p data-testid="feed-macro-note" className="px-1 text-xs text-muted-foreground">{macroNote}</p>}
      {chatterNote && filter === "chatter" && <p data-testid="feed-chatter-note" className="px-1 text-xs text-muted-foreground">{chatterNote}</p>}
      </>}
    </section>
  );
}

/** A group's second row: plain words, the picked one underlined. */
function SubPicks<T extends string>({ label, picks, value, onPick, use }: { label: string; picks: readonly (readonly [T, string])[]; value: T; onPick(pick: T): void;
  /** A pick's desk piece, counted by ``DeskUse.tsx``. */ use?: Partial<Record<T, string>> }) {
  return (
    <div role="group" aria-label={label} className="inline-flex flex-wrap gap-x-2.5">
      {picks.map(([id, text]) => (
        <button key={id} type="button" aria-pressed={value === id} onClick={() => onPick(id)} data-use={use?.[id]}
          className={cn("min-h-11 border-b text-xs sm:min-h-7", value === id ? "border-foreground font-medium text-foreground" : "border-transparent text-muted-foreground hover:text-foreground")}>
          {text}
        </button>
      ))}
    </div>
  );
}

/** Under the Macro pick: how current the wire is and how many of its feeds were not read; nothing when all is well. */
function macroWhy(macro: DeskMacro | null, day: string): string | null {
  if (!macro) return null;
  const parts = [];
  if (macro.state === "stale" && macro.as_of) parts.push(`Not updated since ${feedWhen({ at: macro.as_of, has_time: true }, day)}.`);
  if (macro.state === "unavailable") parts.push("The last read failed; these are from the one before.");
  if (macro.down.length) parts.push(`${macro.down.length} feed${macro.down.length === 1 ? "" : "s"} could not be read.`);
  parts.push("Headlines from free RSS feeds and the NYT, one row per story with the outlets that carried it.");
  return parts.join(" ");
}

/** Under the Chatter filter, which of its sources is not showing: nothing when every set-up source has rows. */
function chatterWhy(chatter: DeskChatter | null): string | null {
  if (!chatter) return null;
  const sources = Object.entries(chatter.sources).filter(([, state]) => state !== "not set up");
  const has = new Set(chatter.items.map(i => i.source as string));
  // r/wallstreetbets read fine but with nothing at 2× its day before: no buzz, not "nothing read".
  const parts = sources.flatMap(([name, state]) => state === "unavailable" ? [`${name} could not be read`]
    : has.has(name) ? [] : name === "r/wallstreetbets" ? [`no buzz on ${name} right now`] : [`nothing from ${name} yet`]);
  if (!parts.length) return null;
  const said = parts.join("; ");
  return `${said.startsWith("r/") ? said[0] : said[0].toUpperCase()}${said.slice(1)}.`; // "r/wallstreetbets" keeps its r/
}

const APEWISDOM = "Counts from ApeWisdom, a third party; may stop in 2027 if Reddit closes its access.";

/** The Chatter filter's head: buzz chips (ticker and its multiple of the 24h before, outlined when he holds it), grey
 * with their time when the counts are stale, and one line saying whose counts they are. Counts only. */
function ChatterHead({ chatter, day }: { chatter: DeskChatter; day: string }) {
  if (!chatter.buzz.length) return null;
  const stale = chatter.buzz.find(b => b.stale);
  return (
    <div data-testid="feed-chatter-head" className="space-y-1">
      <ul aria-label="Mentions on r/wallstreetbets in the last 24h against the 24h before" className="flex flex-wrap gap-1.5">
        {chatter.buzz.map(b => (
          <li key={b.symbol} data-testid="buzz-chip" data-held={b.held || undefined} data-stale={b.stale || undefined}
            title={`${b.count} mention${b.count === 1 ? "" : "s"} in the last 24h, ${b.before ?? "none counted"} the 24h before${
              b.rank ? ` · rank ${b.rank}${b.rank_before ? `, was ${b.rank_before}` : ""}` : ""}${b.held ? " · you hold it" : ""}`}
            className={cn("rounded-full border px-2 py-0.5 text-xs tabular-nums", b.stale && "opacity-60",
              b.held ? (b.stale ? "border-muted-foreground text-muted-foreground" : "border-foreground text-foreground")
                : "border-transparent bg-secondary text-muted-foreground")}>
            <span className={cn("font-semibold", b.stale ? "text-muted-foreground" : "text-foreground")}>{b.symbol}</span>{" "}
            {b.multiple !== null ? `${b.multiple}×` : `${b.count}, none before`}
          </li>
        ))}
      </ul>
      <p data-testid="buzz-note" className="px-1 text-[11px] text-muted-foreground">
        {stale ? `As of ${feedWhen({ at: stale.as_of, has_time: true }, day)}, not updated since. ` : "Last 24h vs the 24h before. "}{APEWISDOM}
      </p>
    </div>
  );
}

/** An epoch second's New York date, YYYY-MM-DD. */
const nyDate = (at: number) => new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York" }).format(new Date(at * 1000));

function FeedRow({ item, day, fresh, ahead, now, onSymbol, onAsk, onPlan, onChart, focused = false, story, paperMode }: {
  story: boolean; paperMode: boolean;
  item: FeedItem; day: string; fresh: boolean; ahead: boolean; now: number; onSymbol(symbol: string): void; onAsk(item: FeedItem): void; onPlan(item: FeedItem): void;
  onChart?(symbol: string): void;
  /** The card a ping opened the desk on: marked and scrolled into view. */
  focused?: boolean;
}) {
  const at = useInView(focused);
  const chatter = !!item.chatter;
  const tradingView = item.source === "TradingView";
  const open = chatter ? null : item.source === "Radar" || (item.source === "Radar setup" && (!paperMode || !item.plan)) || (item.source === "Copilot note" && item.href && !item.href.includes("symbol=")) ? item.href : null;
  // A row about a ticker leads with its chart; a row without one leads with the story itself (its source, Radar's card).
  const charted = !!(item.symbol && !chatter && onChart);
  const links = (style: string) => <>
    {item.url && (
      <a href={item.url} target="_blank" rel="noopener noreferrer nofollow" className={style}>
        {item.source === "r/wallstreetbets" ? "Open on Reddit" : `Read at ${item.publisher ?? "the source"}`}<ExternalLink size={12} aria-hidden />
      </a>
    )}
    {open && <Link href={open} className={style}>Open</Link>}
  </>;
  return (
    <li ref={at} data-testid="feed-item" data-focused={focused || undefined} aria-current={focused || undefined}
      className={cn("group/feed min-w-0 px-3 py-2.5", focused && FOCUSED)}>
      {ahead && <p className="-mt-0.5 mb-2 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">Coming up</p>}
      <p className="flex min-w-0 items-center gap-2 text-xs text-muted-foreground">
        <span data-testid="feed-source" className="whitespace-nowrap rounded border px-1.5 py-px text-[11px]">{item.source}</span>
        <span className="tabular-nums">{feedWhen(item, day)}{tradingView && now > 0 && <> · {feedAgo(item.at, now)}</>}</span>
        {fresh && <span aria-label="new" className="size-1.5 rounded-full bg-muted-foreground" />}
        {item.symbol && chatter && <span className="ml-auto font-semibold text-foreground">{item.symbol}</span>}
        {item.symbol && !chatter && (
          <button type="button" onClick={() => onSymbol(item.symbol!)} title={`Only ${item.symbol}'s items`}
            className="ml-auto inline-flex min-h-11 items-center font-semibold text-foreground hover:underline sm:min-h-0">{item.symbol}</button>
        )}
      </p>
      <p data-stale={item.stale || undefined} className={cn("mt-1 line-clamp-3 break-words text-sm", item.stale ? "text-muted-foreground" : "text-foreground")}>{item.text}</p>
      {item.publisher && !chatter && <p className="text-xs text-muted-foreground">{item.publisher}</p>}
      {item.detail && <p className="line-clamp-2 break-words text-xs text-muted-foreground">{item.detail}</p>}
      {item.setup && (
        <div data-testid="feed-setup" className="mt-1.5 space-y-0.5 rounded-md border bg-background/40 p-2 text-sm">
          <p className="text-foreground">{item.setup.levels_line}</p>
          <p className="text-foreground">{item.setup.contract_line ?? "No liquid contract found."}</p>
          {item.setup.record && <p className="text-xs text-muted-foreground">{item.setup.record}</p>}
          {item.setup.paper_record && <p className="text-xs text-muted-foreground">{item.setup.paper_record}</p>}
          {item.setup.plan_state === "planned" && <p className="text-xs text-muted-foreground">Planned.</p>}
          {item.setup.plan_state === "refused" && <p className="text-xs text-muted-foreground">Not planned.</p>}
        </div>
      )}
      {/* One first step in view: the ticker's chart in place (else the story itself), and Plan it or Paper it only in Paper mode.
          The rest (Ask the copilot, Open in Charts, the source's links) are quiet links that show on the row's
          hover or keyboard focus with a mouse; on touch the ticker story shows them. */}
      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        {charted && <button type="button" onClick={() => onChart!(item.symbol!)} className={ACTION}>Show on chart</button>}
        {!charted && links(ACTION)}
        {paperMode && item.plan && !chatter && <button type="button" onClick={() => onPlan(item)} className={ACTION}>Plan it</button>}
        {/* Today's setup only: an earlier day's level no longer applies. */}
        {paperMode && item.setup && item.symbol && item.setup.invalidation != null && nyDate(item.at) === todayNewYork() && (
          <RadarPaperIt setup={{ id: item.setup.id, symbol: item.symbol, words: item.setup.words, levels_line: item.setup.levels_line,
            invalidation: item.setup.invalidation, contract: item.setup.contract ?? null }} />
        )}
        <span data-testid="feed-more" className={cn("flex flex-wrap items-center gap-x-3 gap-y-1 px-1 text-xs text-muted-foreground",
          !story && item.symbol && !chatter && "max-md:hidden [@media(hover:none)]:hidden",
          "md:[@media(hover:hover)]:opacity-0 md:[@media(hover:hover)]:group-hover/feed:opacity-100 md:[@media(hover:hover)]:group-focus-within/feed:opacity-100")}>
          <button type="button" onClick={() => onAsk(item)} className={QUIET}>Ask the copilot</button>
          {item.symbol && !chatter && !tradingView && <Link href={`/charts?symbol=${encodeURIComponent(item.symbol)}`} className={QUIET}>Open in Charts</Link>}
          {charted && links(QUIET)}
          {tradingView && item.href && <Link href={item.href} className={QUIET}>On Signals</Link>}
        </span>
      </div>
    </li>
  );
}
