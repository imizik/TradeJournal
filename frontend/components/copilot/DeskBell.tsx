"use client";

/**
 * The bell (docs/copilot-lab.md § The desk, The bell; the owner's pick, Dec 8, 2026): the desk has no banner and no
 * Right now box. One bell in the top bar counts what needs him, amber while a guard waits on an answer, and opens the
 * one list of everything the app told him:
 *   - Needs you now, pinned: positions past a cut line or stop or over the size cap, with I cut it / Holding +15m /
 *     Robinhood (``DeskRightNow``'s own lines), then what else waits on a decision (``deskNeeds``), then a feed the
 *     guards cannot see through (``blind``).
 *   - Earlier today and Older: every ping sent to the phone in the last week (``GET /copilot/desk/notifications``),
 *     with what he did next once the fills said. Chips narrow it (All, Guards, Reviews, Other); the pick is kept.
 *   - What changed since he last looked (``since``), under today's.
 * A laptop opens it as a wide dropdown under the bell, closed by a click outside or Escape; a phone opens it full
 * screen. It reads nothing but that one list; nothing here places an order.
 */

import { Bell, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { type StripAction, positionRows, rowNow, useNowMs } from "@/components/copilot/Cockpit";
import { DeskRightNow, rightNowItem } from "@/components/copilot/DeskRightNow";
import { getDeskNotifications, type DeskNeed, type DeskNotification, type DeskNotifications, type DeskThread } from "@/lib/desk";
import { useDeskTicks } from "@/lib/deskTicks";
import { useStoredState } from "@/lib/storedState";
import { cn } from "@/lib/utils";

const FILTERS = [["all", "All"], ["guards", "Guards"], ["reviews", "Reviews"], ["other", "Other"]] as const;
type Filter = typeof FILTERS[number][0];
const LABEL = "text-[11px] font-medium uppercase tracking-wide text-muted-foreground";
const NY = "America/New_York";

/** A guard feed that is down (``DeskHealth``'s ``blindFeeds``): the guards cannot see, so it is said in the bell and the red bar. */
export type BellBlind = { key: string; title: string; detail: string | null };

const clock = (at: number) => new Date(at * 1000).toLocaleTimeString("en-US", { timeZone: NY, hour: "numeric", minute: "2-digit" });
const dayOf = (at: number) => new Date(at * 1000).toLocaleDateString("en-CA", { timeZone: NY });
const weekday = (at: number) => new Date(at * 1000).toLocaleDateString("en-US", { timeZone: NY, weekday: "short" });

/** What he did after a ping, once the fills said (``PhonePing.then``); null while not judged or nothing to say. */
export function thenWords(row: Pick<DeskNotification, "then" | "then_minutes">): string | null {
  const after = row.then_minutes != null ? ` ${row.then_minutes < 60 ? `${row.then_minutes} min` : `${Math.floor(row.then_minutes / 60)}h ${row.then_minutes % 60}m`} later` : "";
  switch (row.then) {
    case "closed": return `You sold${after}`;
    case "trimmed": return `You sold some${after}`;
    case "held": return "You held";
    case "entered": return `You bought${after}`;
    case "no_entry": return "You did not buy";
    default: return null;
  }
}

function History({ title, rows, older, onOpen }: { title: string; rows: DeskNotification[]; older?: boolean; onOpen(symbol: string): void }) {
  // A long ping (the morning brief, the macro note) shows two lines; a tap on it shows the rest.
  const [wide, setWide] = useState<Record<string, boolean>>({});
  if (!rows.length) return null;
  return (
    <section aria-label={title} data-testid={older ? "bell-older" : "bell-today"}>
      <h3 className={cn(LABEL, "px-4 pb-1 pt-3")}>{title}</h3>
      <ul>
        {rows.map(row => {
          const then = thenWords(row);
          const body = <>
            <span className="flex items-baseline gap-2">
              <span className="min-w-0 flex-1 text-sm font-medium text-foreground">{row.title}</span>
              <span className="shrink-0 text-[11px] tabular-nums text-muted-foreground">{older ? `${weekday(row.at)} ` : ""}{clock(row.at)}</span>
            </span>
            {row.body && <span data-testid="bell-body" className={cn("mt-0.5 text-xs text-muted-foreground", wide[row.id] ? "block whitespace-pre-line" : "line-clamp-2")}>{row.body}</span>}
            {then && <span data-testid="bell-then" className="mt-0.5 block text-xs text-emerald-300">{then}</span>}
          </>;
          return (
            <li key={row.id} data-testid="bell-row" data-group={row.group} className="border-t">
              {row.symbol ? <button type="button" onClick={() => onOpen(row.symbol!)} className="block w-full px-4 py-2.5 text-left hover:bg-secondary">{body}</button>
                : row.body.length > 140 ? <button type="button" aria-expanded={!!wide[row.id]} onClick={() => setWide(w => ({ ...w, [row.id]: !w[row.id] }))} className="block w-full px-4 py-2.5 text-left hover:bg-secondary">{body}</button>
                : <div className="px-4 py-2.5">{body}</div>}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

export function DeskBell({ open, onOpenChange, onCount, needs, actions, rows, day, phone, blind = [], since, onOpenRow, onOpenSymbol, onAsk }: {
  open: boolean; onOpenChange(open: boolean): void;
  /** The bell's count and whether it is amber, for a phone's Alerts tab. */
  onCount?(count: number, amber: boolean): void;
  /** What waits on a decision (``deskNeeds``); a position past its cut line is the pinned list's own line, not repeated. */
  needs: DeskNeed[]; actions(need: DeskNeed): StripAction[];
  rows: DeskThread[]; day: string; phone: boolean; blind?: BellBlind[];
  /** What changed since he last looked, under today's pings. */
  since?: ReactNode;
  onOpenRow(row: DeskThread): void; onOpenSymbol(symbol: string): void; onAsk(text: string): void;
}) {
  const [filter, setFilter] = useStoredState<Filter>("desk.bell.filter.v1", "all", FILTERS.map(f => f[0]));
  const [data, setData] = useState<DeskNotifications | null>(null);
  const [failed, setFailed] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  // A cut line he answered (I cut it, Holding +15m) stops counting until its check-again time.
  const [quiet, setQuiet] = useState<Record<string, number>>({});
  const onSaid = useCallback((key: string, until: number) => setQuiet(q => ({ ...q, [key]: until })), []);
  useEffect(() => { if (open) panel.current?.focus(); }, [open]);

  // The list: read once the desk is up, again each minute while the tab is in view, and at once when the bell opens.
  useEffect(() => {
    const control = new AbortController();
    const read = () => {
      if (document.visibilityState !== "visible") return;
      getDeskNotifications(control.signal).then(found => { setData(found); setFailed(false); })
        .catch(error => { if ((error as Error)?.name !== "AbortError") setFailed(true); });
    };
    read();
    const timer = window.setInterval(read, 60_000);
    return () => { control.abort(); window.clearInterval(timer); };
  }, [open]);

  // A click outside, or Escape, closes the dropdown (a phone's full screen has its own Close).
  useEffect(() => {
    if (!open) return;
    const outside = (event: MouseEvent) => { if (!phone && root.current && !root.current.contains(event.target as Node)) onOpenChange(false); };
    const key = (event: KeyboardEvent) => { if (event.key === "Escape") { onOpenChange(false); button.current?.focus(); } };
    document.addEventListener("mousedown", outside);
    document.addEventListener("keydown", key);
    return () => { document.removeEventListener("mousedown", outside); document.removeEventListener("keydown", key); };
  }, [open, phone, onOpenChange]);

  // The guards' own lines: past a cut line or stop, or over the size cap. They are counted here and drawn by DeskRightNow.
  const held = positionRows(rows).filter(r => !r.hidden && r.book);
  const ticks = useDeskTicks(held.flatMap(r => [r.book?.tick?.quote, r.symbol]));
  const nowMs = useNowMs(30_000);
  const guarded = held.flatMap(r => { const item = rightNowItem(r, day, ticks, nowMs); return item && (item.cut || item.guard) ? [r.key] : []; });
  const guardKeys = new Set(guarded);
  // The banner's cut item and a past-stop level are those same lines: said once.
  // A cut item whose position is not in these rows (another account's, while a chip narrows the book) stays in the list.
  const waiting = needs.filter(n => !(n.row && guardKeys.has(n.row.key) && (n.kind === "cut" || n.key === `level:${n.row.key}`)) && !(n.kind === "cut" && !n.row));
  const counted = guarded.filter(key => !(quiet[key] > nowMs));
  const count = counted.length + waiting.length + blind.length;
  // A cut line with no price to hold it against cannot be checked: never an all-clear for it (DeskRightNow says which).
  const unpriced = held.some(r => r.book!.cut_line != null && !r.book!.planned && rowNow(r.book, ticks).price == null);
  const amber = counted.length > 0 || blind.length > 0 || waiting.some(n => n.kind === "cut");
  useEffect(() => { onCount?.(count, amber); }, [count, amber, onCount]);

  // A self-check that passed is not news (the status bar says when one fails): it stays off the list.
  const shown = (data?.rows ?? []).filter(r => (filter === "all" || r.group === filter) && !(r.kind === "self_check" && r.title.includes("\u2705")));
  const today = shown.filter(r => dayOf(r.at) === (data?.day ?? day));
  const older = shown.filter(r => dayOf(r.at) !== (data?.day ?? day));
  const pick = (run: () => void) => () => { onOpenChange(false); run(); };

  return (
    <div ref={root} className="relative">
      <button ref={button} type="button" data-testid="desk-bell" data-amber={amber || undefined} data-use="bell" onClick={() => onOpenChange(!open)} aria-expanded={open} aria-haspopup="dialog"
        aria-label={count ? `Notifications: ${count} need${count === 1 ? "s" : ""} you` : "Notifications"} title="Everything the app told you, and what needs you now"
        className={cn("relative inline-flex min-h-11 min-w-11 items-center justify-center gap-1 rounded-md border px-2 text-xs sm:min-h-8",
          amber ? "border-amber-400 bg-amber-400/15 font-semibold text-amber-200" : "text-muted-foreground hover:text-foreground", open && !amber && "bg-secondary")}>
        <Bell size={15} aria-hidden />
        {count > 0 && <span data-testid="desk-bell-count" className="tabular-nums">{count}</span>}
      </button>
      {/* Mounted while closed too, hidden: Since you looked keeps its own "last look" across opens. */}
      {(
        <div ref={panel} tabIndex={-1} role="dialog" aria-modal={phone || undefined} aria-label="Notifications" data-testid="bell-panel" hidden={!open}
          className={cn("z-50 flex-col overflow-hidden border bg-card shadow-2xl outline-none", open ? "flex" : "hidden",
            phone ? "fixed inset-0" : "absolute right-0 top-full mt-1.5 max-h-[calc(100dvh-88px)] w-[max(420px,34vw)] rounded-lg")}>
          <div className={cn("flex items-center gap-2 border-b px-4 py-2", phone && "flex-wrap")}>
            <h2 className="text-sm font-semibold text-foreground">Notifications</h2>
            <div role="group" aria-label="Show" className={cn("flex gap-1", phone ? "order-last w-full" : "ml-auto")}>
              {FILTERS.map(([id, label]) => (
                <button key={id} type="button" aria-pressed={filter === id} data-testid={`bell-filter-${id}`} onClick={() => setFilter(id)}
                  className={cn("inline-flex min-h-11 items-center rounded-md border px-2.5 text-xs sm:min-h-7", filter === id ? "bg-secondary font-semibold text-foreground" : "text-muted-foreground hover:text-foreground")}>
                  {label}
                </button>
              ))}
            </div>
            {phone && <button type="button" onClick={() => onOpenChange(false)} aria-label="Close notifications" data-testid="bell-close"
              className="ml-auto inline-flex min-h-11 min-w-11 items-center justify-center rounded-md text-muted-foreground hover:bg-secondary hover:text-foreground"><X size={17} aria-hidden /></button>}
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto pb-3">
            <section aria-label="Needs you now" data-testid="bell-needs">
              <h3 className={cn(LABEL, "px-4 pb-1 pt-3", amber && "text-amber-300")}>Needs you now</h3>
              {count === 0 && guarded.length === 0 && !unpriced && <p data-testid="bell-calm" className="px-4 pb-1 text-sm text-muted-foreground">Nothing needs you.</p>}
              {blind.map(item => (
                <div key={item.key} data-testid="bell-blind" className="border-t border-rose-400/40 bg-rose-500/10 px-4 py-2.5">
                  <p className="text-sm font-semibold text-rose-200">{item.title}</p>
                  {item.detail && <p className="text-xs text-muted-foreground">{item.detail}</p>}
                </div>
              ))}
              <DeskRightNow rows={rows} day={day} onOpen={row => pick(() => onOpenRow(row))()} onAsk={onAsk} onSaid={onSaid} bell />
              {waiting.length > 0 && (
                <ul data-testid="needs-you" data-kind={waiting[0].kind}>
                  {waiting.map(need => (
                    <li key={need.key} data-testid="bell-need" data-kind={need.kind} className="flex flex-wrap items-center gap-x-2 gap-y-1.5 border-t px-4 py-2.5">
                      <span className="min-w-0 flex-1 basis-56">
                        <span data-testid="needs-you-title" className="block text-sm font-medium text-foreground">{need.title}</span>
                        {need.detail && <span className="block text-xs text-muted-foreground">{need.detail}</span>}
                      </span>
                      <span className="flex flex-wrap gap-1.5">
                        {actions(need).map(b => (
                          <button key={b.label} type="button" onClick={pick(b.run)} title={b.title} data-testid={b.primary ? "needs-you-primary" : undefined}
                            className={cn("inline-flex min-h-11 items-center rounded-md border px-2.5 text-xs sm:min-h-8", b.primary ? "font-medium text-foreground hover:bg-secondary" : "text-muted-foreground hover:bg-secondary hover:text-foreground")}>
                            {b.label}
                          </button>
                        ))}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </section>
            <History title="Earlier today" rows={today} onOpen={symbol => pick(() => onOpenSymbol(symbol))()} />
            {filter === "all" && since && <div data-testid="bell-since" className="px-3 pt-3">{since}</div>}
            <History title="Older" rows={older} older onOpen={symbol => pick(() => onOpenSymbol(symbol))()} />
            {failed && !data && <p role="status" data-testid="bell-unread" className="px-4 pt-3 text-xs text-muted-foreground">Could not read the pings just now. It will try again in a minute.</p>}
            {data?.truncated && <p data-testid="bell-truncated" className="px-4 pt-3 text-xs text-muted-foreground">Showing the newest {data.rows.length}. Older pings from these {data.days} days are not listed.</p>}
            {data && !shown.length && <p data-testid="bell-empty" className="px-4 pt-3 text-xs text-muted-foreground">
              {filter === "all" ? `No pings in the last ${data.days} days.` : `No ${FILTERS.find(f => f[0] === filter)![1].toLowerCase()} pings in the last ${data.days} days.`}</p>}
          </div>
        </div>
      )}
    </div>
  );
}
