"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { apiUrl } from "@/lib/api";
import { tickFor, useDeskTicks } from "@/lib/deskTicks";
import { cn } from "@/lib/utils";
import { dollars } from "./Payoff";

type Pick = {symbol:string|null; side:"up"|"down"|"pass"};
type Snapshot = { day:string; now:number; start:number; cutoff:number; next?:string|null } & (
  {state:"open"; watch:string; prices:Record<string,number[]>} |
  {state:"locked"; watch:string; saved:number} & Pick |
  {state:"scheduled"|"collecting"|"unavailable"|"missed"|"off"|"offline"});
type Board = Snapshot & {received:number};
const url="/copilot/contract-decisions";
const time=(s:number)=>new Date(s*1000).toLocaleTimeString("en-US",{timeZone:"America/New_York",hourCycle:"h23",hour:"2-digit",minute:"2-digit",second:"2-digit"});
const label=(p:Pick)=>p.side==="pass"?"Pass":p.symbol+(p.side==="up"?" bullish":" bearish");
const button="min-h-11 rounded-lg border px-2 font-medium disabled:opacity-50";
const muted="text-xs leading-5 text-muted-foreground";

function status(b:Board) {
  switch(b.state) {
    case "off":return b.next?"Next morning · "+b.next:"The study calendar has ended.";
    case "offline":return "No morning calendar connected.";
    case "scheduled":return "Waiting for the four names · 10:02:10 ET";
    case "collecting":return "Waiting for the opening prices…";
    case "unavailable":return "Today’s board is unavailable. No decision can be recorded.";
    case "missed":return "Window closed · No call recorded. A missed morning is separate from a pass.";
    case "locked":return label(b)+" · Locked at "+time(b.saved)+" ET";
    case "open":return "Pick one direction or pass on all four.";
  }
}

function Opening({prices}:{prices:number[]}) {
  const first=prices[0], last=prices[15], change=100*(last/first-1);
  const extent=Math.max(.005*first,...prices.map(v=>Math.abs(v-first)));
  return <>
    <svg role="img" aria-label={"Open "+dollars(first)+" to "+dollars(last)+" at 9:45 ET"} viewBox="0 0 180 52" className="my-1 w-full">
      <path d="M0 26H180" stroke="currentColor" strokeOpacity={.3} strokeDasharray="3 3"/>
      <polyline fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round"
        points={prices.map((v,i)=>i*12+","+(26-23*(v-first)/extent)).join(" ")}/>
    </svg>
    <p className={muted}>9:45 · {dollars(last)} <span className="inline-block">({change>0?"+":""}{change.toFixed(2)}%)</span></p>
  </>;
}

function Choices({board,now,submit}:{board:Board & {state:"open"};now:number;submit:(pick:Pick)=>void}) {
  const [pick,set]=useState<Pick|null>(null);
  const ticks=useDeskTicks(Object.keys(board.prices));
  const left=Math.max(0,Math.ceil(board.cutoff-now));
  const option=(p:Pick,text:string)=>{
    const active=pick?.symbol===p.symbol && pick.side===p.side;
    return <button type="button" aria-label={label(p)} aria-pressed={active} disabled={!left}
      className={cn(button,"flex-1",active?"border-primary bg-primary text-primary-foreground":"hover:bg-secondary")} onClick={()=>set(p)}>{text}</button>;
  };
  return <>
    <p className={muted}>Charts show the first 15 minutes only, with separate scales. Current desk prints appear below when fresh.</p>
    <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
      {Object.entries(board.prices).map(([symbol,prices])=>{
        const q=tickFor(ticks,symbol,now);
        const fresh=q && !q.stale && q.trade_at && now-q.trade_at<=45 && now-q.trade_at>=-3;
        return <section key={symbol} aria-label={symbol} className={cn("min-w-0 rounded-xl border bg-card p-2 md:p-4",pick?.symbol===symbol && "border-primary")}>
          <b className="text-lg">{symbol}</b>
          <Opening prices={prices}/>
          <p className="my-2 min-h-10 text-xs">{fresh?<>{dollars(q.last)}<br/>Trade {time(q.trade_at!)} ET</>:"No fresh trade"}</p>
          <div className="flex flex-wrap gap-1 text-xs">{option({symbol,side:"up"},"Bullish")}{option({symbol,side:"down"},"Bearish")}</div>
        </section>;
      })}
    </div>
    <div className="sticky bottom-[calc(4.5rem+env(safe-area-inset-bottom))] md:bottom-2 flex flex-wrap items-center gap-2 rounded-xl border bg-card p-3 shadow-lg">
      <b className={cn("w-full md:w-auto md:flex-1",left<20 && "text-amber-300")}>{left?left+"s left · 10:04:20 ET":"Window closed"}</b>
      {option({symbol:null,side:"pass"},"Pass")}
      <button className={cn(button,"flex-[2] bg-primary text-primary-foreground")} disabled={!pick || !left}
        onClick={()=>pick && submit(pick)}>{pick?"Lock "+label(pick):"Lock call"}</button>
    </div>
  </>;
}

export default function Morning() {
  const [board,show]=useState<Board|null>(null);
  const [busy,saving]=useState(false);
  const [error,warn]=useState("");
  const [tick,beat]=useState(0);
  const generation=useRef(0);
  useEffect(()=>{
    if(busy)return;
    let timer:ReturnType<typeof setTimeout>;
    let current:AbortController|undefined;
    async function refresh() {
      clearTimeout(timer);
      current?.abort();
      if(document.hidden)return;
      const token=++generation.current;
      const c=current=new AbortController();
      let interval=4000;
      const timeout=setTimeout(()=>c.abort(),6000);
      try {
        const res=await fetch(apiUrl(url+"?morning=true"),{cache:"no-store",signal:c.signal});
        if(!res.ok)throw new Error();
        const b:Snapshot=await res.json();
        if(token!==generation.current)return;
        show({...b,received:performance.now()});
        beat(performance.now());
        interval=b.state==="scheduled"?Math.min(30000,Math.max(1000,1000*(b.start-b.now))):
          b.state==="collecting"?1500:b.state==="open"?5000:60000;
      } catch {
        if(token===generation.current)show(null);
      } finally {
        clearTimeout(timeout);
        if(token===generation.current)timer=setTimeout(refresh,interval);
      }
    }
    function invalidate(){generation.current++;}
    function visibility(){invalidate();void refresh();}
    void refresh();
    document.addEventListener("visibilitychange",visibility);
    return ()=>{invalidate();clearTimeout(timer);current?.abort();document.removeEventListener("visibilitychange",visibility);};
  },[busy]);
  const active=board?.state==="open";
  useEffect(()=>{
    if(!active)return;
    const timer=setInterval(()=>beat(performance.now()),250);
    return ()=>clearInterval(timer);
  },[active]);
  async function lock(pick:Pick) {
    if(busy || board?.state!=="open")return;
    ++generation.current;
    saving(true);
    warn("");
    try {
      const res=await fetch(apiUrl(url),{method:"POST",headers:{"Content-Type":"application/json"},
        signal:AbortSignal.timeout(8000),body:JSON.stringify({kind:"morning",day:board.day,watch:board.watch,...pick})});
      if(!res.ok)throw new Error();
      show({...await res.json(),received:performance.now()});
    } catch {
      show(null);
      warn("Submission unconfirmed. Check the server receipt below before trying again.");
    } finally {saving(false);}
  }
  return <div className="mx-auto max-w-5xl space-y-4 pb-12 text-sm tabular-nums">
    <header className="flex flex-wrap items-center justify-between gap-2">
      <h1 className="text-2xl font-semibold tracking-tight">Morning call</h1>
      <Link className="text-primary" href="/contract-lab">Contract Lab →</Link>
    </header>
    <p>Predict the 30-minute move from the 10:04:30 ET quote. One lock per morning. No orders.</p>
    {error && board?.state!=="locked" && <p role="alert">{error}</p>}
    <section className="space-y-1 rounded-xl border bg-card p-4" role="status">
      <p className={muted}>{board?.day} · New York time</p>
      <h2 className="text-base font-semibold">{busy?"Confirming…":board?status(board):"Checking the morning board… If unavailable, check the live Copilot desk."}</h2>
      {board?.state==="locked" && <>
        <p className={muted}>Receipt {board.watch.slice(0,12)} · Final comparison only, subject to quote coverage.</p>
        {board.symbol && <Link className="inline-block py-2 text-primary" href={"/contract-lab?symbol="+board.symbol+"&side="+(board.side==="up"?"call":"put")}>Explore {board.symbol} {board.side==="up"?"calls":"puts"} →</Link>}
      </>}
    </section>
    {board?.state==="open" && !busy && <Choices key={board.watch} board={board} now={board.now+Math.max(0,tick-board.received)/1000} submit={lock}/>}
    <p className={muted}>Open before 10:02 ET. This page refreshes while visible. The server closes decisions at 10:04:20 ET. An explicit pass sits out the day. Results stay hidden until the study ends.</p>
  </div>;
}
