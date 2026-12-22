"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { useSearchParams } from "next/navigation";
import { ArrowLeft, ArrowUpRight, ArrowDownRight, Check, LockKeyhole, RotateCw } from "lucide-react";
import { apiUrl } from "@/lib/api";
import { cn } from "@/lib/utils";

type Key = "a" | "b";
type Choice = Key | "pass";
type Idea = { symbol: string; side: "long" | "short"; distance: string };
type Leg = { entry: number; exit: number; shares: number; dollars: number; pct: number };
type RecordRow = {
  operation: string; saved: number; entry: number; finish: number; ready: number;
  a: Idea; b: Idea; risk: number; budget: number; minutes: number; assisted: boolean;
  choice: Choice; reason: string; quotes: Record<string, { last: number; at: number }>;
  state: "waiting" | "due" | "incomplete" | "scored";
  result: null | { state: "incomplete"; reason: string } | { state: "scored"; a: Leg; b: Leg };
};
const keys = ["a", "b"] as const;
const field = "mt-1 w-full min-w-0 rounded-lg border bg-background px-3 py-2.5 text-base text-foreground";
const quiet = "text-xs font-medium text-muted-foreground";
const panel = "rounded-2xl border bg-card p-4 md:p-5";
const time = (epoch: number) => new Date(epoch * 1000).toLocaleTimeString("en-US", {
  timeZone: "America/New_York", hour: "numeric", minute: "2-digit", hour12: false, hourCycle: "h23",
});
const date = (epoch: number) => new Date(epoch * 1000).toLocaleDateString("en-US", {
  timeZone: "America/New_York", month: "short", day: "numeric", year: "numeric",
});
const pct = (v: number) => (v > 0 ? "+" : "") + v.toFixed(2) + "%";
const cash = (v: number) => v.toLocaleString("en-US", { style: "currency", currency: "USD" });
const name = (s: string) => s.trim().toUpperCase();
const symbolPattern = "[A-Za-z]{1,5}([.][A-Za-z])?";
const ticker = new RegExp("^" + symbolPattern + "$");
const label = (side: Idea["side"]) => side === "long" ? "Long" : "Short";

async function request<T>(suffix = "", body?: object, signal?: AbortSignal): Promise<T> {
  const response = await fetch(apiUrl("/copilot/stock-choices" + suffix), {
    signal, cache: "no-store", method: body ? "POST" : "GET",
    ...(body && { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) throw new Error(typeof data?.detail === "string" ? data.detail :
    response.status === 422 ? "Check both tickers, risk and budget." : "Could not verify the record. Refresh before retrying.");
  return data;
}

function Candidate({ id, idea, edit }: { id: Key; idea: Idea; edit: (idea: Idea) => void }) {
  return <section id="record" ref={record} className="min-w-0 scroll-mt-20 space-y-3">
    <label className="block">
      <span className={quiet}>Stock {id.toUpperCase()}</span>
      <input required pattern={symbolPattern} maxLength={7} autoCapitalize="characters" autoComplete="off" spellCheck={false}
        placeholder={id === "a" ? "Ticker A" : "Ticker B"} value={idea.symbol}
        onChange={e => edit({ ...idea, symbol: name(e.target.value) })}
        className={cn(field, "font-semibold uppercase tracking-wide placeholder:normal-case")} />
    </label>
    <div className="flex rounded-lg border bg-background p-0.5" role="group" aria-label={"Direction " + id.toUpperCase()}>
      {(["long", "short"] as const).map(side => {
        const Icon = side === "long" ? ArrowUpRight : ArrowDownRight;
        return <button type="button" key={side} aria-pressed={idea.side === side}
          onClick={() => edit({ ...idea, side })}
          className={cn("flex flex-1 items-center justify-center gap-0.5 rounded-md py-2.5 text-xs font-medium",
            idea.side === side ? "bg-secondary text-foreground shadow-sm ring-1 ring-border" : "text-muted-foreground")}>
          <Icon className="hidden size-3.5 sm:block" />{label(side)}
        </button>;
      })}
    </div>
    <label className="block">
      <span className={quiet}>Risk distance {id.toUpperCase()} (%)</span>
      <input type="number" required inputMode="decimal" min=".01" step=".01" max="30" value={idea.distance}
        className={field} onChange={e => edit({ ...idea, distance: e.target.value })} />
    </label>
  </section>;
}

function Receipt({ row }: { row: RecordRow }) {
  const { result, choice } = row;
  const picked = choice === "pass" ? "Cash" : row[choice].symbol;
  const other = choice === "a" ? "b" : "a";
  const difference = result?.state === "scored" && choice !== "pass" ? result[choice].pct - result[other].pct : null;
  return <article className={cn(panel, "space-y-3 text-sm")} data-testid="stock-receipt">
    <header className="flex flex-wrap items-center justify-between gap-2">
      <div><p className={quiet}>{date(row.saved)} · {time(row.saved)} ET</p>
        <h3 className="mt-0.5 text-base font-semibold">{row.a.symbol} vs {row.b.symbol}</h3></div>
      <span className="flex items-center gap-1.5 rounded-full bg-secondary px-2.5 py-1 text-xs font-medium">
        <LockKeyhole size={12}/>{choice === "pass" ? "Passed · cash" : "Picked " + picked}
      </span>
    </header>
    <div className="grid grid-cols-2 gap-2">{keys.map(k => {
      const idea = row[k];
      const leg = result?.state === "scored" ? result[k] : null;
      return <div key={k} className={cn("rounded-xl border p-2.5", choice === k && "border-primary/50 bg-primary/5")}>
        <b>{idea.symbol}</b> <span className={quiet}>{label(idea.side)}</span>
        {leg ? <>
          <p className="my-1 font-semibold">{pct(leg.pct)} <span className="text-xs font-normal">{cash(leg.dollars)}</span></p>
          <p className={quiet}>{leg.shares} sh · {cash(leg.entry)} → {cash(leg.exit)}</p>
        </> : <p className={quiet}>At lock {cash(row.quotes[idea.symbol].last)}</p>}
      </div>;
    })}</div>
    <div role="status">
      {difference !== null ? <p className="font-medium">{difference === 0 ? "Tie" :
        picked + (difference > 0 ? " led by " : " trailed by ") + Math.abs(difference).toFixed(2) + " percentage points"}</p> :
        result?.state === "scored" ? <p>Cash returned 0%. Both alternatives are shown above.</p> :
        result?.state === "incomplete" ? <p>Unscored · {result.reason}</p> :
        row.state === "due" ? "Ready to check" : "Check from " + time(row.ready) + " ET"}
    </div>
    <p className={quiet}>{time(row.entry)} → {time(row.finish)} ET · {row.minutes} min · {row.assisted ? "Prior help" : "Unassisted"}
      {row.a.side !== row.b.side && " · Opposite directions"}</p>
    <details><summary className="cursor-pointer text-xs text-muted-foreground">Locked plan</summary>
      <div className="mt-2 space-y-1 text-xs">
        <p>{cash(row.budget)} budget · {cash(row.risk)} planned risk per idea</p>
        {keys.map(k => <p key={k}>{row[k].symbol} · {row[k].distance}% distance · {cash(row.quotes[row[k].symbol].last)} at lock</p>)}
        {row.reason && <p className="break-words">{row.reason}</p>}
      </div>
    </details>
  </article>;
}

function RecordSummary({ rows }: { rows: RecordRow[] }) {
  const scored = rows.filter(r => r.state === "scored");
  const comparable = scored.filter(r => r.choice !== "pass" && r.a.side === r.b.side);
  const deltas = comparable.map(r => r.result?.state === "scored" && r.choice !== "pass"
    ? r.result[r.choice].pct - r.result[r.choice === "a" ? "b" : "a"].pct : 0);
  const dates = new Set(comparable.map(r => date(r.saved))).size;
  const passes = rows.filter(r => r.choice === "pass").length;
  const unresolved = rows.filter(r => r.state === "waiting" || r.state === "due").length;
  const mean = deltas.length ? deltas.reduce((sum, x) => sum + x, 0) / deltas.length : 0;
  return <div className="space-y-2 text-sm">
    <p>{rows.length} locked · {scored.length} scored · {rows.filter(r => r.state === "incomplete").length} unscored · {unresolved} pending · {passes} {passes === 1 ? "pass" : "passes"}</p>
    {deltas.length > 0 && <div className="rounded-xl border bg-muted/30 p-3">
      <p className={quiet}>Same direction · {dates} {dates === 1 ? "date" : "dates"}</p>
      <p className="mt-1 font-medium">Pick led in {deltas.filter(x => x > 0).length} of {deltas.length} · {deltas.filter(x => x === 0).length} tied</p>
      <p className="my-1">Mean pick minus other stock · {mean > 0 ? "+" : ""}{mean.toFixed(2)} pp</p>
      <p className={quiet}>Percentage points across recorded holds. Ideas can overlap. A better pick can still lose.</p>
    </div>}
  </div>;
}

const blank = (): Idea => ({ symbol: "", side: "long", distance: "1" });

export default function Choices() {
  const params = useSearchParams();
  const initial = name(params.get("symbol") ?? "");
  const [a, setA] = useState({ ...blank(), symbol: ticker.test(initial) ? initial : "" });
  const [b, setB] = useState(blank);
  const [choice, choose] = useState<Choice | null>(null);
  const [assisted, help] = useState<boolean | null>(null);
  const [rows, setRows] = useState<RecordRow[] | null>(null);
  const [error, fail] = useState("");
  const [message, feedback] = useState("");
  const [busy, setBusy] = useState(false);
  const operation = useRef<string | null>(null);
  const record = useRef<HTMLElement>(null);
  const duplicate = !!a.symbol && a.symbol === b.symbol;
  useEffect(() => {
    const ctrl = new AbortController();
    request<RecordRow[]>("", undefined, ctrl.signal).then(data => {
      if (!ctrl.signal.aborted) setRows(data);
    }).catch(() => { if (!ctrl.signal.aborted) fail("Could not load stock choices. Check live desk access, then refresh."); });
    return () => ctrl.abort();
  }, []);

  function put(row: RecordRow) {
    setRows(prev => [row, ...(prev ?? []).filter(r => r.operation !== row.operation)].sort((x, y) => y.saved - x.saved));
  }

  async function save(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (busy || !choice || assisted === null || duplicate || !rows) return;
    const form = e.currentTarget;
    const inputs = new FormData(form);
    setBusy(true); fail(""); feedback("");
    try {
      operation.current ??= crypto.randomUUID();
      const row = await request<RecordRow>("", {
        operation: operation.current, a, b, choice, assisted, minutes: Number(inputs.get("minutes")),
        budget: Number(inputs.get("budget")), risk: Number(inputs.get("risk")), reason: inputs.get("reason"),
      });
      put(row);
      feedback("Locked " + row.a.symbol + " vs " + row.b.symbol + ". Check from " + time(row.ready) + " ET.");
      operation.current = null;
      form.reset(); setA(blank()); setB(blank()); choose(null); help(null);
      record.current?.scrollIntoView({ block: "nearest" });
    } catch (err) { fail(err instanceof Error ? err.message : "Refresh to verify your lock."); record.current?.scrollIntoView({ block: "nearest" }); }
    finally { setBusy(false); }
  }

  async function refresh() {
    setBusy(true); fail(""); feedback("");
    try {
      const latest = await request<RecordRow[]>();
      setRows(latest);
      const due = latest.filter(r => r.state === "due").reverse();
      let errors = 0;
      for (const row of due) {
        try { put(await request<RecordRow>("/" + row.operation + "/review", {})); }
        catch { errors++; }
      }
      if (errors) fail(errors + " comparisons unavailable. Your locks are safe. Try again later.");
      else feedback(due.length ? "Checked all due comparisons." : "Up to date. No new results due.");
    } catch { fail("Could not refresh your records. Try again later."); }
    finally { setBusy(false); }
  }

  return <div className="mx-auto max-w-5xl space-y-5 pb-12 tabular-nums">
    <header className="space-y-2">
      <Link href="/market-lens" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-primary"><ArrowLeft size={15}/> Market Lens</Link>
      <div className="flex items-center justify-between gap-2">
        <h1 className="text-2xl font-semibold tracking-tight">Stock choices</h1>
        <a href="#record" className="py-2 text-sm font-medium text-primary lg:hidden">Your record ↓</a>
      </div>
      <p className="text-sm text-muted-foreground">Which setup would you take right now? Lock both ideas before the move. No order is placed.</p>
    </header>
    <div className="grid items-start gap-5 lg:grid-cols-[1.08fr_1fr]">
      <form className={cn(panel, "min-w-0")} onSubmit={save}>
        <fieldset className="space-y-4" disabled={busy || !rows}>
          <div className="grid grid-cols-2 gap-3">
            <Candidate id="a" idea={a} edit={v => { setA(v); choose(null); }}/>
            <Candidate id="b" idea={b} edit={v => { setB(v); choose(null); }}/>
          </div>
          {duplicate && <p role="alert" className="text-sm">Choose two different stocks.</p>}
          <div className="grid grid-cols-2 gap-3">
            <label className={quiet}>Budget per idea ($)<input className={field} name="budget" required type="number" min={1} max={1000000} defaultValue={10000} inputMode="numeric"/></label>
            <label className={quiet}>Planned risk ($)<input className={field} name="risk" required type="number" min={1} max={1000000} defaultValue={100} inputMode="numeric"/></label>
          </div>
          <p className={quiet}>Distance to your invalidation level sizes each idea. No stop is simulated. Losses can exceed planned risk.</p>
          <label className="flex items-center justify-between text-sm font-medium">Hold from entry
            <select className="rounded-lg border bg-background px-4 py-2.5" name="minutes" defaultValue="30">
              {[15, 30, 60].map(m => <option key={m} value={m}>{m} minutes</option>)}
            </select>
          </label>
          <label className={cn(quiet, "block")}>What tipped the decision? (optional)
            <input name="reason" maxLength={180} className={field} placeholder="e.g. Holding above the open" />
          </label>
          <div><p className={quiet}>Already used Lens, Lab or Copilot for this decision?</p>
            <div className="mt-1 grid grid-cols-2 gap-2">{[false, true].map(v =>
              <button key={String(v)} type="button" aria-pressed={assisted === v} onClick={() => help(v)}
                className={cn("rounded-lg border py-2.5 text-sm", assisted === v && "border-primary bg-primary/10")}>{v ? "Yes" : "No"}</button>)}</div>
          </div>
          <div><p className={quiet}>My choice</p><div className="mt-1 grid grid-cols-3 gap-2">
            {([...keys, "pass"] as const).map(k =>
              <button key={k} type="button" aria-pressed={choice === k} onClick={() => choose(k)}
                className={cn("min-w-0 truncate rounded-lg border px-1 py-3 text-sm font-semibold", choice === k && "border-primary bg-primary/10")}>
                {k === "pass" ? "Pass" : (k === "a" ? a.symbol : b.symbol) || "Stock " + k.toUpperCase()}
              </button>)}
          </div></div>
          <button type="submit" disabled={!choice || assisted === null || duplicate || !a.symbol || !b.symbol}
            className="flex w-full items-center justify-center gap-2 rounded-xl bg-primary py-3 text-sm font-semibold text-primary-foreground disabled:opacity-50">
            <LockKeyhole size={15}/> Lock {choice === "pass" ? "pass" : choice ? (choice === "a" ? a.symbol : b.symbol) : "choice"}
          </button>
        </fieldset>
        <p className={cn(quiet, "mt-3")}>Regular hours only. Both use the first full minute starting at least 60 seconds after lock. Prices are minute opens with 3¢ against you on each side.</p>
      </form>
      <section id="record" ref={record} className="min-w-0 scroll-mt-20 space-y-3">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-lg font-semibold">Your record</h2>
          <button type="button" onClick={refresh} disabled={busy || (rows === null && !error)} className="flex items-center gap-1.5 rounded-lg border px-3 py-2 text-sm font-medium hover:bg-secondary">
            <RotateCw size={14} className={cn(busy && "animate-spin")}/> Check results
          </button>
        </div>
        {error && <p role="alert" className="rounded-lg border border-red-500/40 p-3 text-sm">{error}</p>}
        {message && <p role="status" className="flex gap-2 text-sm"><Check size={16}/>{message}</p>}
        <p className={quiet}>Check after the hold plus 17 minutes for delayed consolidated bars. The comparison uses stock returns after the price adjustment. It excludes fees, borrowing costs and options.</p>
        {rows === null ? !error && <p>Loading…</p> : !rows.length ?
          <p className={cn(panel, "text-sm text-muted-foreground")}>Your first pair will appear here. A pass keeps both ideas for comparison against cash.</p> :
          <><RecordSummary rows={rows}/>{rows.map(row => <Receipt row={row} key={row.operation}/>)}</>}
      </section>
    </div>
  </div>;
}
