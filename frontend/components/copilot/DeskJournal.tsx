"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { X } from "lucide-react";
import PnlSummary from "@/components/PnlSummary";
import { api, type Account, type Trade } from "@/lib/api";
import { newYorkToday } from "@/lib/format";
import type { PnlPeriod } from "@/lib/pnlPeriods";

/*
 * The desk's journal summary (docs/copilot-lab.md § Retired pages): closed P&L for today, this week, month, year and all
 * time, its bars and the trades behind it (``PnlSummary``). Opened by the desk's closed P&L figures, More → Journal
 * summary (``/copilot-lab?desk=journal``) and ⌘K's "Journal summary"; hidden until then. Read-only.
 */

const JOURNAL_OPEN_EVENT = "desk-journal-open";
type Ask = { period: PnlPeriod; account: string | null };
/** Opens the desk's journal summary, on a period when one is named (this week otherwise), for every account or the one
 * masked number the book is filtered to. */
export const openJournal = (period: PnlPeriod = "week", account: string | null = null) =>
  window.dispatchEvent(new CustomEvent<Ask>(JOURNAL_OPEN_EVENT, { detail: { period, account } }));

type Loaded = { trades: Trade[]; accounts: Account[] };

export default function DeskJournal() {
  const [open, setOpen] = useState(false);
  const [ask, setAsk] = useState<Ask>({ period: "week", account: null });
  const [data, setData] = useState<Loaded | null>(null);
  const [error, setError] = useState(false);
  const params = useSearchParams();
  useEffect(() => {
    const show = (event: Event) => {
      setAsk((event as CustomEvent<Ask>).detail);
      setOpen(true);
    };
    window.addEventListener(JOURNAL_OPEN_EVENT, show);
    return () => window.removeEventListener(JOURNAL_OPEN_EVENT, show);
  }, []);
  // More → Journal summary arrives as ``?desk=journal``: it opens once and the address drops the word.
  useEffect(() => {
    if (params.get("desk") !== "journal") return;
    setAsk({ period: "week", account: null });
    setOpen(true);
    const rest = new URLSearchParams(params.toString());
    rest.delete("desk");
    window.history.replaceState(null, "", `/copilot-lab${rest.size ? `?${rest}` : ""}`);
  }, [params]);
  useEffect(() => {
    if (!open) return;
    let live = true;
    setError(false);
    setData(null); // never a past reading shown as current
    Promise.all([api.trades(), api.accounts()])
      .then(([trades, accounts]) => {
        if (!live) return;
        // Webull is left out, as in every other figure on the desk.
        const webull = new Set(accounts.filter(a => a.broker === "webull").map(a => a.id));
        setData({ trades: trades.filter(t => !webull.has(t.account_id)), accounts });
      })
      .catch(() => { if (live) setError(true); });
    return () => { live = false; };
  }, [open]);
  // Focus moves in and back out on close; Tab stays inside; Escape closes it before any desk key sees it (a native dialog
  // above, such as ⌘K, keeps its own).
  useEffect(() => {
    if (!open) return;
    const before = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const frame = requestAnimationFrame(() => document.querySelector<HTMLElement>('[aria-label="Close journal summary"]')?.focus());
    const key = (event: KeyboardEvent) => {
      if (document.querySelector("dialog[open]")) return;
      if (event.key === "Escape") { event.stopImmediatePropagation(); event.preventDefault(); setOpen(false); return; }
      if (event.key !== "Tab") {
        // The desk behind (``[`` opens its threads, and so on) hears nothing while this is open; ⌘K still opens.
        if (!event.metaKey && !event.ctrlKey) event.stopImmediatePropagation();
        return;
      }
      const box = document.querySelector<HTMLElement>('[data-testid="desk-journal"]');
      const items = box ? Array.from(box.querySelectorAll<HTMLElement>("a[href], button, summary, input, [tabindex]:not([tabindex='-1'])")).filter(el => !el.hasAttribute("disabled")) : [];
      if (!items.length) return;
      const first = items[0], last = items[items.length - 1];
      if (!box!.contains(document.activeElement)) { event.preventDefault(); first.focus(); }
      else if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    };
    window.addEventListener("keydown", key, true);
    return () => { cancelAnimationFrame(frame); window.removeEventListener("keydown", key, true); const back = before?.isConnected ? before : document.querySelector<HTMLElement>('button[aria-label="Open menu"]'); back?.focus(); };
  }, [open]);
  if (!open) return null;

  const today = newYorkToday();
  const only = ask.account ? data?.accounts.filter(a => `••${a.last4}` === ask.account) : null;
  const trades = data?.trades.filter(t => !only || only.some(a => a.id === t.account_id)) ?? [];
  return (
    <>
      <div className="fixed inset-0 z-40 bg-black/50 backdrop-blur-sm" onClick={() => setOpen(false)} />
      <aside role="dialog" aria-modal="true" aria-label="Journal summary" data-testid="desk-journal"
        className="fixed right-0 top-0 z-50 flex h-screen w-full max-w-3xl flex-col border-l border-border bg-background shadow-2xl">
        <header className="flex items-start justify-between gap-4 border-b border-border px-5 py-4">
          <div>
            <h2 className="text-base font-semibold text-foreground">Journal summary</h2>
            <p className="mt-1 text-xs text-muted-foreground">Closed P&amp;L by day, week, month and year · {today} ET{only?.[0] && <> · {only[0].name} only</>}</p>
          </div>
          <button type="button" onClick={() => setOpen(false)} aria-label="Close journal summary"
            className="rounded p-1.5 text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"><X className="h-4 w-4" /></button>
        </header>
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
          {error && <p role="alert" className="text-sm text-amber-300">The journal could not load. Close this and open it again to retry.</p>}
          {!data && !error && <p role="status" className="text-sm text-muted-foreground">Reading the journal…</p>}
          {data && <>
            <PnlSummary key={`${ask.period}${ask.account}`} trades={trades} accounts={data.accounts} today={today} start={ask.period} />
            <p className="text-xs text-muted-foreground">A trade counts whole on the day it closed. Open positions are not in it. More: <Link className="underline" href="/daily">Calendar</Link> · <Link className="underline" href="/analytics">Analytics</Link> · <Link className="underline" href={`/daily/${today}`}>Today&apos;s review</Link></p>
          </>}
        </div>
      </aside>
    </>
  );
}
