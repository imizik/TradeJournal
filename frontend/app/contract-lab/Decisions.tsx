"use client";

import { useEffect, useRef, useState } from "react";
import { apiUrl } from "@/lib/api";
import type { Scenario, Thesis } from "@/lib/contractLab";
import { dollars, signed, tone } from "./Payoff";

type Lens = {start:number; base:number; move:number; both:number; delayed:boolean};
type Draft = {symbol:string; spot:number; trade_at:number; target:number; wrong:number;
  thesis:Thesis; lens:Lens|null; contracts:Scenario[]};
type Leg = Pick<Scenario,"key"|"expiry"|"strike"|"bid"|"ask"|"quoted"|"iv">;
type Request = Omit<Draft,"contracts"|"thesis"> & Omit<Thesis,"target"|"adverse"> & {operation:string; legs:Leg[]};
type Quote = {bid:number;ask:number;spread:number;net:number;bid_at:number;ask_at:number};
type Mark = {state:"pending"|"observed"|"missed"|"partial"|"unavailable"|"closed";
  quotes?:(Quote|null)[];spot?:number|null;observed?:number};
type RecordView = Omit<Request,"legs"> & {saved:number;legs:(Leg & {
  delta:number|null;gamma:number|null;theta:number|null;vega:number|null;greeks_at:string|null;
})[]; marks:Record<string,Mark>};
const url="/copilot/contract-decisions";
const muted="text-xs text-muted-foreground";
const stamp=(at:number)=>new Date(at*1000).toLocaleString("en-US",{timeZone:"America/New_York",month:"short",day:"numeric",
  hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23"});
const pct=(n:number)=>(100*n).toFixed(1)+"%";
const greek=(n:number|null)=>n==null?"—":n.toFixed(3);

function snapshot(d:Draft):Request {
  const {symbol,spot,trade_at,target,wrong,lens,thesis,contracts}=d;
  const {minutes,budget,side,goal,loss,spread,ivShift,fee}=thesis;
  return {symbol,spot,trade_at,target,wrong,lens,minutes,budget,side,goal,loss,spread,ivShift,fee,
    operation:crypto.randomUUID(),legs:contracts.map(({key,expiry,strike,bid,ask,quoted,iv})=>
      ({key,expiry,strike,bid,ask,quoted,iv}))};
}

export function Track({draft,done}:{draft:Draft;done:(data:RecordView)=>void}) {
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [retry,setRetry]=useState<Request|null>(null);
  const lock=useRef(false);
  async function save(body:Request){
    if(lock.current)return;
    lock.current=true;setBusy(true);setError("");
    try{
      const res=await fetch(apiUrl(url),{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
      if(res.status===409 || res.status===422 || res.status===503){
        const data=await res.json();
        setError(typeof data.detail==="string"?data.detail:"Check your inputs and latest comparison.");
        setRetry(null);return;
      }
      if(!res.ok)throw new Error();
      const data:RecordView=await res.json();
      if(!data.saved || data.operation!==body.operation)throw new Error();
      setRetry(null);done(data);
    }catch{setError("Save unconfirmed. Check history or retry the original snapshot.");setRetry(body);}
    finally{setBusy(false);lock.current=false;}
  }
  return <div className="space-y-1 border-t pt-3">
    <div className="flex flex-wrap items-center gap-2">
      <button disabled={busy} onClick={()=>save(retry??snapshot(draft))}
        className="min-h-11 rounded-md border px-3 text-sm font-medium hover:bg-secondary disabled:opacity-50 sm:min-h-9">
        {busy?"Saving…":retry?"Retry original snapshot":"Track decision"}</button>
      <span className={muted}>{draft.contracts.length===1?"Selected only":`Selected + ${draft.contracts.length-1} alternatives`} · No order</span>
    </div>
    <p className={muted}>Save this comparison and check bids at 5, 15, 30 and 60 min plus your horizon, before close. Allow 12s for a fresh quote. Continues with this page closed.</p>
    {error && <p role="alert" className="text-xs text-amber-300">{error}</p>}
  </div>;
}

export function Journal({latest}:{latest:RecordView|null}) {
  const [open,setOpen]=useState(false);
  const [rows,setRows]=useState<RecordView[]|null>(null);
  const [error,setError]=useState(false);
  const [revision,refresh]=useState(0);
  useEffect(()=>{
    if(!open)return;
    const c=new AbortController();
    let running=false;
    async function load(){
      if(running||document.hidden)return;
      running=true;
      try{
        const res=await fetch(apiUrl(url),{cache:"no-store",signal:c.signal});
        if(!res.ok)throw new Error();
        const data=await res.json();
        if(!Array.isArray(data.decisions))throw new Error();
        if(!c.signal.aborted){setRows(data.decisions);setError(false);}
      }catch{if(!c.signal.aborted)setError(true);}
      finally{running=false;}
    }
    void load();
    const timer=setInterval(load,15000);
    document.addEventListener("visibilitychange",load);
    return ()=>{clearInterval(timer);document.removeEventListener("visibilitychange",load);c.abort();};
  },[open,latest,revision]);
  return <section aria-label="Tracked decisions" className="rounded-xl border bg-card px-4 py-3">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <button className="min-h-9 font-medium text-primary" aria-expanded={open} onClick={()=>setOpen(!open)}>
        {open?"Hide tracked decisions":"Tracked decisions"}</button>
      {latest && <span role="status" className={muted}>Saved {latest.symbol} ${latest.legs[0].strike} {latest.side} · {stamp(latest.saved)} ET</span>}
    </div>
    {open && <div className="space-y-3">
      <p className={muted}>Latest 50 decisions · ET · P/L per $100 of debit from saved ask to observed bid, fees included. Quotes only. No fills or between-checkpoint touches inferred.</p>
      {error?<p role="alert" className="text-amber-300">History unavailable. <button onClick={()=>refresh(n=>n+1)}>Retry</button></p>
        :!rows?<p>Loading decisions…</p>:!rows.length?<p>No tracked decisions yet.</p>
        :rows.map(row=><Review key={row.operation} row={row}/>)}
    </div>}
  </section>;
}

function Review({row:r}:{row:RecordView}){
  const [horizon,setHorizon]=useState(String(r.minutes));
  const mark=r.marks[horizon];
  return <details className="border-t pt-3">
    <summary className="cursor-pointer">{r.symbol} ${r.legs[0].strike} {r.side} · {r.legs[0].expiry} · {stamp(r.saved)}
      <span className={muted}> · {r.minutes}m {r.marks[r.minutes].state}</span></summary>
    <div className="mt-3 space-y-3 text-xs leading-5">
      <div>Stock {dollars(r.spot)} · Target {dollars(r.target)} · Wrong at {dollars(r.wrong)} · {r.minutes} min · +{r.goal}% goal
        <p className={muted}>Budget {dollars(r.budget)} · Fee {dollars(r.fee)}/side · Loss limit {r.loss}% · Scenario IV {r.ivShift} pts · Spread ×{r.spread}</p>
        <p>{r.lens?`Lens as displayed · ${stamp(r.lens.start)} from ${dollars(r.lens.base)} · ${r.lens.delayed?"Delayed ":""}SIP · ${pct(r.lens.move)} finish ±0.5% or farther · ${pct(r.lens.both)} touch both in 1h`:"No active Lens forecast at save"}</p>
      </div>
      <div className="flex flex-wrap items-center gap-1">{Object.keys(r.marks).map(m=>
        <button key={m} aria-pressed={m===horizon} onClick={()=>setHorizon(m)}
          className="min-h-9 rounded border px-2 aria-pressed:bg-secondary aria-pressed:text-primary">{m}m{+m===r.minutes?" · plan":""}</button>)}</div>
      <p>{mark.state==="closed"?"Outside session":mark.state==="pending"?"Awaiting checkpoint":mark.state==="missed"?"Missed window":mark.state==="unavailable"?"Fresh quotes unavailable":mark.state==="partial"?"Partial quotes":"Observed"}
        {mark.observed && ` · ${stamp(mark.observed)} · Stock ${mark.spot?dollars(mark.spot):"unavailable"}`}</p>
      <div className="grid gap-2 md:grid-cols-3">{r.legs.map((leg,i)=>{
        const q=mark.quotes?.[i];
        return <div className="min-w-0 rounded-md border p-3" key={leg.key}>
          <b>{i===0?"Your pick":`Alternative ${i}`} · ${leg.strike} · {leg.expiry}</b>
          <div>Entry {dollars(leg.bid)} / {dollars(leg.ask)} · Spread {dollars(leg.ask-leg.bid)}</div>
          <div className={muted}>Quoted {stamp(leg.quoted)} · IV {pct(leg.iv)} modeled</div>
          <div>Δ {greek(leg.delta)} · Γ {greek(leg.gamma)} · Θ {greek(leg.theta)} · Vega {greek(leg.vega)}</div>
          <p className={muted}>Provider Greeks · {leg.greeks_at??"time unknown"} · may lag</p>
          {q?<p className="mt-1">Bid {dollars(q.bid)} · <b className={tone(q.net)}>{signed(q.net)} / $100</b></p>
            :<p className={muted}>No exit mark</p>}
        </div>;
      })}</div>
    </div>
  </details>;
}
export type {RecordView};
