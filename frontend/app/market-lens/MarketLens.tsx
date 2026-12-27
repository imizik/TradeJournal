"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { Star } from "lucide-react";
import { apiUrl } from "@/lib/api";
import { tickFor, useDeskTicks, useHeldTicks } from "@/lib/deskTicks";
import { lensDistance, lensLevels, lensPrice, lensWindow } from "@/lib/lensWindow";
import { cn } from "@/lib/utils";

type Forecast = { move: number; both: number; volume: number };
type Candle = [number, number, number, number, number];
type Snapshot = {
  now: string; symbols: string[]; period?: string; session?: string; delayed?: boolean; note?: string;
  state: "loading" | "waiting" | "active" | "expired" | "review" | "unavailable";
  panels?: Record<number, Record<string, Forecast>>;
  reads?: Record<number, { requested: string; prices: Record<string, number> }>;
  bars?: Record<string, Candle[]>;
};
const percent = (n: number) => Math.round(n * 100) + "%";
const hour = (k: number) => {
  const minute = 570 + k * 5;
  return String(Math.floor(minute / 60)).padStart(2, "0") + ":" + String(minute % 60).padStart(2, "0");
};
const eastern = (seconds: number) => new Date(seconds * 1000).toLocaleTimeString("en-US",
  { timeZone: "America/New_York", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });
const storageKey = "market-lens.pins.1";
const initialPins = ["NVDA", "AMD", "AAPL", "MSFT", "MU", "TSLA"];
const card = "rounded-xl border bg-card";

export function useMorning() {
  const [data, setData] = useState<Snapshot | null>(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>;
    let request: AbortController | undefined;
    let stopped = false;
    async function poll() {
      if (stopped || document.hidden || request) return;
      request = new AbortController();
      const current = request;
      let delay = 15000;
      const timeout = setTimeout(() => current.abort(), 25000);
      try {
        const response = await fetch(apiUrl("/market-context/lens"), { cache: "no-store", signal: current.signal });
        if (!response.ok) throw new Error();
        const next: Snapshot = await response.json();
        if (stopped || request !== current || document.hidden) return;
        setData(next);
        setError(false);
        if (next.state === "loading") delay = 1500;
        if (next.state === "unavailable") delay = 30000;
        if (next.state === "review" || next.state === "expired") delay = 60000;
      } catch {
        if (!stopped && request === current) {
          setError(true);
          setData(null);
        }
      } finally {
        clearTimeout(timeout);
        if (request === current) {
          request = undefined;
          if (!stopped && !document.hidden) timer = setTimeout(poll, delay);
        }
      }
    }
    function pause() {
      clearTimeout(timer);
      request?.abort();
      request = undefined;
    }
    function visibility() {
      pause();
      setData(null);
      if (!document.hidden) void poll();
    }
    void poll();
    document.addEventListener("visibilitychange", visibility);
    return () => { stopped = true; pause(); document.removeEventListener("visibilitychange", visibility); };
  }, []);
  return { data, error };
}

function Change({ value }: { value: number }) {
  return <span className={value < 0 ? "text-rose-400" : value > 0 ? "text-emerald-400" : ""}>
    {value > 0 ? "+" : ""}{(value * 100).toFixed(2)}%
  </span>;
}

function Quote({ symbol }: { symbol: string }) {
  const ticks = useDeskTicks([symbol]);
  const tick = tickFor(ticks, symbol);
  return <div className="flex flex-wrap items-baseline gap-x-2 text-sm">
    <span className="font-semibold">{symbol}</span>
    {tick ? <>
      <span className={tick.stale ? "text-muted-foreground" : "font-semibold"}>{lensPrice(tick.last)}</span>
      <span className={tick.stale ? "text-primary" : "text-muted-foreground"}>
        {tick.stale ? "Stale · " : ""}Tradier read {eastern(tick.at)} ET
      </span>
    </> : <span className="text-muted-foreground">No current desk quote</span>}
  </div>;
}

function Candles({ rows }: { rows: Candle[] }) {
  const base = rows[rows.length - 1][3];
  const low = Math.min(base * .995, ...rows.map(r => r[2]));
  const high = Math.max(base * 1.005, ...rows.map(r => r[1]));
  const volume = Math.max(...rows.map(r => r[4]));
  const y = (p: number) => 16 + 152 * (high - p) / (high - low);
  const dx = 360 / rows.length;
  const width = Math.min(36, dx * .55);
  return <svg role="img" aria-label="Five-minute candles and volume through the forecast time" viewBox="0 0 432 238" className="w-full">
    {[1.005, 1, .995].map(f => <g key={f} className={f === 1 ? "text-primary" : "text-blue-400"}>
      <line x1="0" x2="360" y1={y(base*f)} y2={y(base*f)} stroke="currentColor" strokeDasharray="4 4"/>
      {(f === 1 || Math.abs(y(base*f)-y(base)) > 14) &&
        <text x="431" y={y(base*f)+4} textAnchor="end" fontSize="12" fill="currentColor">{lensPrice(base*f).slice(1)}</text>}
    </g>)}
    {rows.map(([o,h,l,c,v], i) => {
      const x = (i + .5)*dx;
      const height = v/volume*32;
      return <g key={i} className={c >= o ? "text-emerald-400" : "text-rose-400"}>
        <title>{hour(i)} ET · O {o} H {h} L {l} C {c} · {v.toLocaleString()} shares</title>
        <line x1={x} x2={x} y1={y(h)} y2={y(l)} stroke="currentColor"/>
        <rect x={x-width/2} y={Math.min(y(o),y(c))} width={width} height={Math.max(1,Math.abs(y(o)-y(c)))} fill="currentColor"/>
        <rect x={x-width/2} y={212-height} width={width} height={height} fill="currentColor" opacity=".45"/>
        {(rows.length <= 6 || i%2===0) && <text x={Math.max(20,x)} y="232" textAnchor="middle" fontSize="12" fill="currentColor" className="text-muted-foreground">{hour(i)}</text>}
      </g>;
    })}
  </svg>;
}

function Gauge({ label, value, text, blue }: { label: string; value: number; text: string; blue?: boolean }) {
  return <div>
    <div className="flex items-baseline justify-between gap-2"><b>{label}</b>
      <span className={cn("text-2xl font-semibold", blue ? "text-blue-400" : "text-primary")}>{percent(value)}</span>
    </div>
    <div className="my-2 h-1.5 overflow-hidden rounded-full bg-secondary">
      <div className={cn("h-full", blue ? "bg-blue-400" : "bg-primary")} style={{width:percent(value)}}/>
    </div>
    <p className="text-sm text-muted-foreground">{text}</p>
  </div>;
}

function CheckpointPosition({symbol,data,k,base}:{symbol:string;data:Snapshot;k:number;base:number}) {
  // The header owns the only ticker subscription for this symbol.
  const ticks=useHeldTicks();
  const [now,setNow]=useState(()=>Date.now()/1000);
  useEffect(()=>{
    if(data.state!=="active")return;
    const id=setInterval(()=>setNow(Date.now()/1000),1000);
    return ()=>clearInterval(id);
  },[data.state]);
  const active=lensWindow(data,k,now);
  const tick=tickFor(ticks,symbol,now);
  if(!active)return <p className="text-xs text-muted-foreground">Original window only · No current comparison</p>;
  const live=tick && !tick.stale && tick.at>=active.start && tick.at<=now+2 && ticks.latestSymbols?.includes(symbol)
    ?lensDistance(base,active.start,tick.last,tick.trade_at,now):null;
  return <div role="group" aria-label="From the checkpoint" className="space-y-2 rounded-lg bg-secondary/40 p-3 text-xs">
    <div className="flex flex-wrap items-baseline justify-between gap-1">
      <b>{active.left} min left</b>
      {live && tick && <span>{lensPrice(tick.last)} · {live.change} since {hour(k)}</span>}
    </div>
    {live?<><div aria-hidden className="relative mx-1 h-1.5 rounded-full bg-blue-400/25">
      <div className="absolute -top-0.5 left-1/2 h-2.5 w-px bg-muted-foreground"/>
      <div className="absolute top-1/2 size-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-blue-400 ring-2 ring-card"
        style={{left:live.position+"%"}}/>
    </div>
    <div className="flex flex-wrap justify-between gap-1"><span>{live.lowerGap}</span><span>{live.upperGap}</span></div>
    <p className="text-muted-foreground">Tradier trade {eastern(live.trade)} ET · Earlier touches unknown</p></>:
      <p className="text-muted-foreground">Waiting for a recent stock trade</p>}
  </div>;
}

function MorningChanges({symbol,data,rows,k}:{symbol:string;data:Snapshot;rows:Candle[];k:number}) {
  const points=[3,6,12].flatMap(n=>{
    const row=data.panels?.[n]?.[symbol];
    if(!row || n>k)return [];
    const read=data.reads?.[n];
    const latest=rows[n-1][3];
    const price=read?.prices[symbol]??latest;
    return [{n,row,price,latest,requested:read?.requested}];
  });
  const hasReads=points.some(p=>p.requested);
  return <section className={cn(card,"min-w-0 p-4")}>
    <h2 className="mb-2 font-semibold">Morning changes</h2>
    <table aria-label="Morning changes" className="w-full table-fixed text-right text-xs tabular-nums sm:text-sm">
      <thead className="text-muted-foreground">
        <tr><th className="w-[14%] text-left">ET</th><th className="w-[24%]">Price</th><th>Move</th><th>Both sides</th><th>Vol.</th>
          {hasReads && <th className="w-[16%]">Read</th>}
        </tr>
      </thead>
      <tbody>{points.map(({n,row,price,requested})=>
        <tr key={n} className={cn("border-t [overflow-wrap:anywhere]", n===k && "text-primary")}>
          <td className="py-2 text-left">{hour(n)}</td><td>{lensPrice(price)}</td>
          <td>{percent(row.move)}</td><td>{percent(row.both)}</td><td>{row.volume.toFixed(2)}×</td>
          {hasReads && <td>{requested?<time dateTime={requested}>
            {requested.slice(0,10)!==data.session && <span className="block">{requested.slice(5,10).replace("-","/")}</span>}
            {requested.slice(11,16)}
          </time>:"—"}</td>}
        </tr>
      )}</tbody>
    </table>
    {points.map(({n,price,latest})=>price!==latest &&
      <p key={n} className="mt-2 text-xs text-amber-300">
        {hour(n)} close revised to {lensPrice(latest)} on the chart. The row keeps its first price and odds.
      </p>)}
    {hasReads && <p className="mt-2 text-xs text-muted-foreground">
      Read is the start of the first successful request for each row, ET. Opening late or restarting the server can load earlier rows after the fact.
    </p>}
    <p className="mt-2 text-xs text-muted-foreground">Each hour starts at its own checkpoint price. Volume compares shares since open with the same time over the last 20 full sessions.</p>
  </section>;
}

function Outlook({ symbol, data, k }: { symbol: string; data: Snapshot; k: number }) {
  const point = data.panels?.[k]?.[symbol];
  const rows = data.bars?.[symbol]?.slice(0,k);
  if (!point || !rows?.[k-1]) return <div className={cn(card,"p-5")}>No qualifying forecast for {symbol} at {hour(k)} ET. Choose another stock.</div>;
  const base = rows[k-1][3];
  const {lower,upper}=lensLevels(base);
  return <div className="min-w-0 space-y-3">
    <section className={card}>
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 border-b p-4">
        <h2 className="text-xl font-semibold">{symbol}</h2>
        <span className="text-lg">{lensPrice(base)}</span>
        <Change value={base/rows[0][0]-1}/><span className="text-xs text-muted-foreground">vs open at {hour(k)} ET</span>
        <Link className="ml-auto text-sm text-primary hover:underline" href={"/charts?symbol="+encodeURIComponent(symbol)}>Open chart →</Link>
      </div>
      <div className="grid xl:grid-cols-[1.35fr_1fr]">
        <div className="min-w-0 p-4">
          <div className="mb-2 flex justify-between text-xs text-muted-foreground"><span>5 min · 09:30–{hour(k)} ET</span><span className="text-blue-400">┄ ±0.5% levels</span></div>
          <Candles rows={rows}/>
          <div className="mt-2 flex flex-wrap justify-between gap-1 border-t pt-3 text-xs text-muted-foreground">
            <span>Low {lensPrice(Math.min(...rows.map(r=>r[2])))}</span>
            <span>High {lensPrice(Math.max(...rows.map(r=>r[1])))}</span>
            <span>Volume {point.volume.toFixed(2)}× usual</span>
          </div>
        </div>
        <div className="order-first space-y-4 border-b p-4 xl:order-last xl:border-b-0 xl:border-l">
          <h3 className="font-semibold">Forecast · {hour(k)}–{hour(k+12)} ET</h3>
          <CheckpointPosition symbol={symbol} data={data} k={k} base={base}/>
          <Gauge label="Move of 0.5%+" value={point.move} text={`Finish at or below ${lensPrice(lower)} or at or above ${lensPrice(upper)}.`}/>
          <Gauge label="Touch both sides" value={point.both} blue text="Visit both levels during that hour, in either order."/>
          <p className="border-t pt-3 text-xs text-muted-foreground">Odds cover the original hour and stay fixed as price moves. These events can overlap. Neither predicts direction or profitability.</p>
        </div>
      </div>
    </section>
    <MorningChanges {...{symbol,data,rows,k}}/>
  </div>;
}

export default function MarketLens() {
  const {data,error}=useMorning();
  const [symbol,select]=useState("NVDA");
  const [filter,search]=useState("");
  const [pins,pin]=useState(initialPins);
  const [sort,sortBy]=useState<"pinned"|"move"|"open">("pinned");
  useEffect(()=>{
    try {
      const list=JSON.parse(localStorage.getItem(storageKey) ?? "null");
      if(Array.isArray(list) && list.every(item=>typeof item==="string")) {
        const frame = requestAnimationFrame(() => pin(list));
        return () => cancelAnimationFrame(frame);
      }
    } catch { /* Browser storage can be unavailable. */ }
  },[]);
  function toggle(name: string) {
    const next=pins.includes(name)?pins.filter(s=>s!==name):[...pins,name];
    pin(next);
    try { localStorage.setItem(storageKey,JSON.stringify(next)); } catch { /* In-memory pins still work. */ }
  }
  const k=Math.max(0,...Object.keys(data?.panels??{}).map(Number));
  const scores=data?.panels?.[k] ?? {};
  const eligible=Object.keys(scores);
  const names=k?eligible:data?.symbols??[];
  const change=(s:string)=>{
    const b=data!.bars![s];
    return b[k-1][3]/b[0][0]-1;
  };
  const rank=(s:string)=>!k || sort==="pinned"?Number(pins.includes(s)):sort==="move"?scores[s].move:change(s);
  const visible=names.filter(s=>s.includes(filter.toUpperCase().trim())).sort((a,b)=>rank(b)-rank(a)||a.localeCompare(b));
  const latest=eligible.map(s=>scores[s].move).sort((a,b)=>a-b);
  const mid=Math.floor(latest.length/2);
  const review=data?.state==="review"||data?.state==="expired";
  const status=error?"Refresh failed. Retrying automatically.":!data?"Checking market data…":data.note ??
    (review?"Review · Forecast window closed":k?"Morning forecast":"Waiting for the first checkpoint");
  return <div className="mx-auto max-w-[1440px] space-y-4 tabular-nums">
    <header className="flex flex-wrap items-center justify-between gap-3">
      <h1 className="text-2xl font-semibold tracking-tight">Market Lens</h1>
      <div className="flex flex-wrap items-center gap-3">
        <Quote symbol={symbol}/>
        <Link className="rounded-md bg-primary px-3 py-2 text-sm font-semibold text-primary-foreground" href={"/market-lens/choices?symbol="+encodeURIComponent(symbol)}>Compare stocks</Link>
        <Link className="rounded-md border px-3 py-2 text-sm text-primary hover:bg-secondary" href="/market-lens/replay">Blind replay</Link>
        <Link className="text-sm text-primary hover:underline" href="/contract-lab?mode=morning">Morning call</Link>
        <Link className="rounded-md border px-3 py-2 text-sm text-primary hover:bg-secondary" href={"/contract-lab?symbol="+encodeURIComponent(symbol)}>Contract Lab →</Link>
      </div>
    </header>
    <section className={cn(card,"space-y-2 p-4")}>
      <div role="status" className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
        <strong className="text-primary">{status}</strong>
        {data?.session && <span>{data.session} {k?hour(k)+" ET · ":""}Raw SIP</span>}
        {data?.delayed && <span className="font-semibold text-primary">Delayed SIP · about 16 min</span>}
        {data && <small className="ml-auto text-muted-foreground">Checked {data.now.slice(11,19)} ET</small>}
      </div>
      <p className="text-xs text-muted-foreground">Auto-refreshes while visible · Forecasts at 09:45, 10:00 and 10:30 ET on full sessions. Quotes update separately. {data?.delayed?"Expected from 10:01, 10:16 and 10:46 ET.":"Allow at least one minute for completed bars."}</p>
      {k>0 && <div className="flex flex-wrap gap-x-5 gap-y-2 border-t pt-2 text-sm">
        <span>SPY <Change value={change("SPY")}/></span><span>QQQ <Change value={change("QQQ")}/></span>
        <span>Above open <b>{percent(eligible.filter(s=>change(s)>0).length/eligible.length)}</b></span>
        <span>Median P(move) <b>{percent((latest[mid]+latest[Math.floor((latest.length-1)/2)])/2)}</b></span>
        <small className="self-center text-muted-foreground">At {hour(k)} ET · {eligible.length} eligible stocks</small>
      </div>}
    </section>
    <div className="grid gap-3 lg:grid-cols-[266px_minmax(0,1fr)]">
      <aside className={cn(card,"min-w-0 p-3")}>
        <div className="flex items-center gap-2">
          <input aria-label="Find a stock" className="min-w-0 flex-1 rounded-md border bg-background p-2 text-sm" type="search" value={filter} placeholder="Find ticker" onChange={e=>search(e.target.value)} onKeyDown={e=>{if(e.key==="Enter"&&visible.length)select(visible[0])}}/>
          <select aria-label="Sort stocks" className="rounded-md border bg-background p-2 text-sm" value={sort} onChange={e=>sortBy(e.target.value as typeof sort)}>
            <option value="pinned">Pinned</option><option value="move">Move</option><option value="open">vs open</option>
          </select>
        </div>
        <div className="my-2 flex justify-between px-2 text-xs text-muted-foreground"><span>Stock</span><span>{k?"vs open · P(move)":"Quote only"}</span></div>
        <div className="max-h-28 overflow-y-auto lg:max-h-[560px]">
          {visible.map(s=><div key={s} className={cn("flex items-center rounded-md text-sm hover:bg-muted",s===symbol && "bg-primary/10")}>
            <button className="p-2.5" aria-pressed={pins.includes(s)} aria-label={"Pin "+s} onClick={()=>toggle(s)}>
              <Star size={15} className={pins.includes(s)?"fill-primary text-primary":"text-muted-foreground"}/>
            </button>
            <button className="flex flex-1 items-center justify-between gap-1 py-2 pr-2" aria-pressed={symbol===s} aria-label={"Select "+s} onClick={()=>select(s)}>
              <b>{s}</b>{k>0 && <><span className="ml-auto"><Change value={change(s)}/></span><span className="w-11 text-right">{percent(scores[s].move)}</span></>}
            </button>
          </div>)}
          {names.length>0 && !visible.length && <p className="p-2 text-sm text-muted-foreground">No eligible stock matches.</p>}
        </div>
      </aside>
      {k>0 && data ? <Outlook symbol={symbol} k={k} data={data}/> :
        <div className={cn(card,"p-6 text-sm text-muted-foreground")}>{data?.state==="unavailable"?"No forecast to show.":"No forecast available yet."} Choose a stock to follow its desk quote during regular hours.</div>}
    </div>
    <p className="text-xs text-muted-foreground">{data?.period?`Fixed ${data.period} model · `:""}June 2026 roster · Estimates from completed five-minute stock bars. No orders or alerts.</p>
  </div>;
}
