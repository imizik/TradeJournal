"use client";

import { useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import { ChartCandlestick } from "lucide-react";
import { useKept } from "@/components/copilot/DeskMemory";
import { openTicket } from "@/components/copilot/DeskTicket";
import PlanLadder, { daysTo } from "@/components/copilot/PlanLadder";
import SinceEntry from "@/components/SinceEntry";
import { getThreadPlan, HORIZONS, type DeskHorizon, type DeskPosition, type DeskThreadPlan, type DeskThreadRef } from "@/lib/desk";
import type { PlanBoardRow } from "@/lib/copilot";
import { cn } from "@/lib/utils";

/*
 * The open thread's header on the Copilot desk: what state it is in, what it is (instrument, expiry or days held), the
 * symbol, the thesis on one line, and the price. An option shows its own mark and P&L, with the underlying's price
 * beneath, labelled, so the two are never read as one. A position or a plan shows its horizon, which the owner can
 * change (how often the desk checks in after the close; saved as a day-journal entry). Nothing here places, sizes or
 * arms an order.
 */

const REFRESH_MS = 60_000;
/** The plan ladder unfolded, remembered in this browser; a blocked store keeps it folded. */
const LADDER_KEY = "desk.ladder.v1";
const price = (value: number) => value.toFixed(2);
const pct = (value: number) => `${value > 0 ? "+" : value < 0 ? "−" : ""}${Math.abs(value).toFixed(1)}%`;
const expiryDay = (iso: string) => new Date(`${iso}T12:00:00Z`).toLocaleDateString("en-US", { timeZone: "UTC", month: "short", day: "numeric" });
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
const WAITING: Record<PlanBoardRow["position"], string> = {
  waiting: "waiting for entry", fill_to_link: "a fill to link", closed: "position closed", in_position: "in position",
};

type Chip = { text: string; tone: string };

function chipOf(data: DeskThreadPlan | null, draft: boolean, stage: string | null, adopted: boolean): Chip | null {
  if (draft) return { text: "Draft · not armed", tone: "bg-primary/10 text-primary" };
  if (stage) return { text: stage, tone: "bg-primary/10 text-primary" };
  if (!data) return null;
  // The copilot adopted this unplanned position: its plan is a draft until Confirm arms the invalidation.
  if (adopted && data.position) return data.plan?.invalidation?.state === "armed"
    ? { text: "Adopted · armed", tone: "bg-secondary text-foreground" } : { text: "Adopted", tone: "bg-amber-400/10 text-amber-300" };
  if (data.position) return { text: "In position", tone: "bg-emerald-400/10 text-emerald-300" };
  const plan = data.plan;
  if (plan?.position === "closed") return { text: "Closed", tone: "bg-secondary text-muted-foreground" };
  if (plan) {
    const entry = plan.entry?.state === "armed", invalidation = plan.invalidation?.state === "armed";
    const text = entry && invalidation ? "Entry and invalidation alerts armed"
      : entry ? "Entry alert armed" : invalidation ? "Invalidation alert armed" : "No active price alerts";
    return { text, tone: invalidation ? "bg-secondary text-foreground" : "bg-amber-400/10 text-amber-300" };
  }
  if (data.unavailable) return { text: "Plan unavailable", tone: "bg-secondary text-muted-foreground" };
  return { text: "Not planned", tone: "bg-secondary text-muted-foreground" };
}

function metaOf(data: DeskThreadPlan | null): string | null {
  const position = data?.position, plan = data?.plan;
  if (position?.instrument === "option" && position.option) {
    const { side, strike, expiry } = position.option, days = daysTo(expiry);
    return `${strike}${side === "put" ? "P" : "C"} · ${expiryDay(expiry)} · ${days <= 0 ? "expires today" : `${plural(days, "day")} left`}`;
  }
  if (position) return `Stock · ${!position.days_held ? "opened today" : `held ${plural(position.days_held, "day")}`}`;
  if (plan) return `${plan.direction ? `${plan.direction[0].toUpperCase()}${plan.direction.slice(1)} plan` : "Plan"} · ${WAITING[plan.position]}`;
  return data && !data.unavailable ? "No plan yet" : null;
}

/** The right-hand price block. An option's mark is per share here (the journal keeps it per contract). */
function PriceBlock({ symbol, position, plan }: { symbol: string; position: DeskPosition | null; plan: PlanBoardRow | null }) {
  const change = position?.unrealized_pct;
  const tone = change == null ? "" : change >= 0 ? "text-emerald-300" : "text-rose-300";
  if (position?.instrument === "option") {
    const mark = position.mark == null ? null : position.mark / 100;
    return (
      <div className="flex flex-col items-start gap-1 sm:items-end" data-testid="thread-price">
        <div className="flex items-baseline gap-2.5">
          <span className="text-xs text-muted-foreground">option mark</span>
          <span className="text-2xl font-medium tabular-nums tracking-tight">{mark == null ? "—" : price(mark)}</span>
          {change != null && <span className={cn("text-sm tabular-nums", tone)} title="Open P&L on the option, not the underlying's move">{pct(change)}</span>}
        </div>
        {plan?.last != null && (
          <span className="text-xs text-muted-foreground">{symbol} <span className="tabular-nums">{price(plan.last)}</span> · underlying</span>
        )}
      </div>
    );
  }
  if (position) return (
    <div className="flex flex-col items-start gap-1 sm:items-end" data-testid="thread-price">
      <div className="flex items-baseline gap-2.5">
        <span className="text-2xl font-medium tabular-nums tracking-tight">{position.mark == null ? "—" : price(position.mark)}</span>
        {change != null && <span className={cn("text-sm tabular-nums", tone)} title="Open P&L on the shares">{pct(change)}</span>}
      </div>
      {position.avg_entry != null && <span className="text-xs text-muted-foreground">Avg cost <span className="tabular-nums">{price(position.avg_entry)}</span></span>}
    </div>
  );
  if (plan?.last != null) return (
    <div className="flex items-baseline gap-2.5" data-testid="thread-price">
      <span className="text-xs text-muted-foreground">last</span>
      <span className="text-2xl font-medium tabular-nums tracking-tight">{price(plan.last)}</span>
    </div>
  );
  return null;
}

/** The horizon, changed in place; a failed save puts the old one back and says so. */
export function HorizonPick({ horizon, onChange }: { horizon: DeskHorizon; onChange(horizon: DeskHorizon): Promise<void> }) {
  const [shown, setShown] = useState(horizon);
  const [failed, setFailed] = useState(false);
  useEffect(() => { setShown(horizon); }, [horizon]); // eslint-disable-line react-hooks/set-state-in-effect -- the list's read wins
  const change = (next: DeskHorizon) => {
    setShown(next);
    setFailed(false);
    onChange(next).catch(() => { setShown(horizon); setFailed(true); });
  };
  return (
    <label className="inline-flex items-center gap-1" title="How often the desk checks in after the close: a day trade every day, a swing when something happened, a long hold in Review my week">
      <span className="sr-only">Horizon</span>
      <select value={shown} onChange={event => change(event.target.value as DeskHorizon)} aria-label="Horizon"
        className="h-8 rounded border-0 bg-secondary px-1.5 text-xs font-medium text-foreground sm:h-5 sm:px-1 sm:text-[11px]">
        {HORIZONS.map(h => <option key={h.id} value={h.id}>{h.label}</option>)}
      </select>
      {failed && <span role="status" className="text-primary">Not saved</span>}
    </label>
  );
}

/** Following a ticker on the desk, switched in place: "Not following" hides it from Now, the thread list and every
 * count; "Show again" undoes it. A failed save puts it back and says so. */
export function FollowPick({ following, onChange }: { following: boolean; onChange(following: boolean): Promise<void> }) {
  const [shown, setShown] = useState(following);
  const [failed, setFailed] = useState(false);
  useEffect(() => { setShown(following); }, [following]); // eslint-disable-line react-hooks/set-state-in-effect -- the list's read wins
  const change = () => {
    const next = !shown;
    setShown(next);
    setFailed(false);
    onChange(next).catch(() => { setShown(!next); setFailed(true); });
  };
  return (
    <span className="inline-flex items-center gap-1">
      {!shown && <span className="inline-flex h-5 items-center rounded bg-secondary px-1.5 text-[11px] font-medium text-muted-foreground">Not followed</span>}
      <button type="button" onClick={change} aria-pressed={!shown} data-testid="follow-pick"
        title={shown ? "Hide this ticker from Now, the thread list and every count; Show again undoes it" : "Back on Now and in the thread list"}
        className="inline-flex min-h-11 items-center rounded px-1 text-[11px] font-medium text-muted-foreground underline-offset-2 hover:text-foreground hover:underline sm:min-h-5">
        {shown ? "Not following" : "Show again"}
      </button>
      {failed && <span role="status" className="text-primary">Not saved</span>}
    </span>
  );
}

/** The header alone, for a thread whose plan and position were already read. */
export function ThreadHead({ thread, data, draft = false, horizon = null, onHorizon, stage = null, adopted = false, following = null, onFollow, updating = false }: {
  thread: DeskThreadRef; data: DeskThreadPlan | null; draft?: boolean; horizon?: DeskHorizon | null; onHorizon?(horizon: DeskHorizon): Promise<void>;
  stage?: string | null; adopted?: boolean; following?: boolean | null; onFollow?(following: boolean): Promise<void>;
  /** ``data`` is the last read kept on the desk, its fresh read on the way: the prices are dimmed and say so. */
  updating?: boolean;
}) {
  const chip = chipOf(data, draft, stage, adopted), meta = stage ? "Position closed" : metaOf(data);
  const waiting = !draft && !stage && !data?.position && data?.plan?.position !== "closed" ? data?.plan : null;
  const chartSymbol = thread.symbol ?? data?.plan?.symbol ?? null;
  const symbol = chartSymbol ?? thread.title;
  const thesis = data?.position?.plan?.thesis ?? data?.plan?.thesis ?? data?.position?.thesis ?? null;
  return (
    <header role="group" aria-label="Thread header" className="flex flex-wrap items-start gap-x-6 gap-y-3">
      <div className="flex min-w-0 flex-[1_1_18rem] flex-col gap-1.5">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
          {chip && <span className={cn("inline-flex h-5 items-center whitespace-nowrap rounded px-1.5 text-[11px] font-medium", chip.tone)}>{chip.text}</span>}
          {waiting?.entry?.state === "hit" && <span>Entry hit</span>}
          {waiting?.invalidation?.state === "hit" && <span>Invalidation hit</span>}
          {waiting?.time_stop?.state === "pending" && <span>Time stop pending</span>}
          {horizon && onHorizon && !draft && !stage && <HorizonPick horizon={horizon} onChange={onHorizon} />}
          {meta && <span>{meta}</span>}
          {following !== null && onFollow && <FollowPick following={following} onChange={onFollow} />}
        </div>
        <h2 className="text-3xl font-semibold leading-none tracking-tight text-foreground">
          {chartSymbol ? <Link href={`/charts?symbol=${encodeURIComponent(chartSymbol)}`} aria-label={`Open ${chartSymbol} chart`} title={`Open ${chartSymbol} in Charts`} className="inline-flex items-baseline gap-1.5 decoration-primary underline-offset-4 hover:underline focus-visible:rounded-sm focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary">{symbol}<ChartCandlestick size={15} aria-hidden className="self-center text-muted-foreground" /></Link> : symbol}
        </h2>
        {thesis && <p className="max-w-[60ch] truncate text-sm text-muted-foreground" title={thesis}>{thesis}</p>}
      </div>
      {data && (
        <div className={cn("sm:pt-5", updating && "opacity-50")} title={updating ? "Updating: the last read, a fresh one is on its way" : undefined} aria-busy={updating || undefined}>
          <PriceBlock symbol={symbol} position={data.position} plan={data.plan} />
        </div>
      )}
    </header>
  );
}

/**
 * The top of the open thread: its header, and the plan ladder when it has a plan with an entry and an invalidation,
 * folded to one line so the conversation stays in view; Full plan unfolds it, and that is remembered.
 * Reads ``GET /copilot/plans`` and ``GET /copilot/plans/positions`` when the thread opens or its activity changes, then
 * each minute while the page is visible. Nothing for a conversation across everything with no plan. An open position,
 * planned or not, also shows its "Since you entered" lines from its one record (``SinceEntry``), folded to one line once
 * the thread has a conversation so the latest answer stays near the top. ``heldOnly``: a symbol opened with no
 * conversation shows the header only while it has an open position, and ``fallback`` otherwise. On the desk, the last read
 * for the thread shows at once (prices dimmed) while its fresh read is on the way.
 */
export default function DeskThreadTop({ thread, draft = false, hero = null, compact = false, horizon = null, onHorizon, stage = null, adopted = false, heldOnly = false, fallback = null, following = null, onFollow }: {
  thread: DeskThreadRef | null; draft?: boolean; hero?: ReactNode; compact?: boolean; horizon?: DeskHorizon | null;
  onHorizon?(horizon: DeskHorizon): Promise<void>; stage?: string | null; adopted?: boolean; heldOnly?: boolean; fallback?: ReactNode;
  /** The ticker's follow switch (``FollowPick``): null for a thread about no ticker. */
  following?: boolean | null; onFollow?(following: boolean): Promise<void>;
}) {
  const [read, setRead] = useState<{ id: string; data: DeskThreadPlan } | null>(null);
  const [full, setFull] = useState(false);
  useEffect(() => {
    try { setFull(window.localStorage.getItem(LADDER_KEY) === "full"); } catch { /* folded */ } // eslint-disable-line react-hooks/set-state-in-effect -- the store is read after hydration
  }, []);
  const toggleLadder = () => setFull(was => {
    try { window.localStorage.setItem(LADDER_KEY, was ? "folded" : "full"); } catch { /* this visit only */ }
    return !was;
  });
  const id = thread?.id, symbol = thread?.symbol ?? null, refreshKey = thread?.refreshKey;
  const [kept, keep] = useKept<DeskThreadPlan>(id ? `desk.plan:${id}` : null);
  useEffect(() => {
    if (!id) return;
    let controller = new AbortController();
    const load = () => {
      controller.abort();
      controller = new AbortController();
      const signal = controller.signal;
      getThreadPlan({ id, symbol }, signal).then(data => { if (!signal.aborted) { setRead({ id, data }); keep(data); } }).catch(() => undefined);
    };
    load();
    const timer = setInterval(() => { if (document.visibilityState === "visible") load(); }, REFRESH_MS);
    return () => { controller.abort(); clearInterval(timer); };
  }, [id, symbol, refreshKey, keep]);

  if (!thread) return null;
  const fresh = read?.id === thread.id ? read.data : null;
  const data = fresh ?? kept ?? null;
  if (!thread.symbol && !data?.plan) return null;
  if (heldOnly && !data?.position) return <>{fallback}</>;
  const held = data?.position && thread.symbol ? data.position : null;
  return (
    <div className="mb-4 space-y-4 border-b pb-4">
      <ThreadHead thread={thread} data={data} draft={draft} horizon={horizon} onHorizon={onHorizon} stage={stage} adopted={adopted} following={following} onFollow={onFollow} updating={!fresh && !!kept} />
      {held && thread.symbol && !compact && <SinceEntry symbol={thread.symbol} tradeId={held.trade_id} collapsible={!thread.id.startsWith("symbol:")} />}
      {hero}
      {data?.plan && <PlanLadder plan={data.plan} position={data.position} dimmed={draft} compact={compact || !full} onToggle={compact ? undefined : toggleLadder} />}
      {data?.plan?.position === "waiting" && !draft && !thread.id.startsWith("symbol:") && (
        <button type="button" onClick={() => openTicket(thread.id)} className="inline-flex min-h-11 items-center rounded-md border px-3 text-xs font-medium text-foreground hover:bg-secondary sm:min-h-8">Open its ticket</button>
      )}
    </div>
  );
}
