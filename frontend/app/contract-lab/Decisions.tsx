"use client";

import { useEffect, useRef, useState } from "react";
import { apiUrl } from "@/lib/api";
import type { Scenario, Thesis } from "@/lib/contractLab";
import { dollars, signed, tone } from "./Payoff";

type Lens = {start:number; base:number; move:number; both:number; delayed:boolean};
export type Choice="keep"|"switch"|"pass"|"undecided";
type Intent={prior_help:boolean;match:"alternative"|"same"|"none"};
export type Draft = {intent?:Intent;symbol:string; spot:number; trade_at:number; target:number; wrong:number;
  thesis:Thesis; lens:Lens|null; contracts:Scenario[]};
type Leg = Pick<Scenario,"key"|"expiry"|"strike"|"bid"|"ask"|"quoted"|"iv">;
type Request = Omit<Draft,"contracts"|"thesis"> & Omit<Thesis,"target"|"adverse"> & {operation:string; legs:Leg[]};
type Quote = {bid:number;ask:number;spread:number;net:number;bid_at:number;ask_at:number};
type Mark = {state:"pending"|"observed"|"missed"|"partial"|"unavailable"|"closed";
  quotes?:(Quote|null)[];spot?:number|null;observed?:number};
type RecordView = Omit<Request,"legs"> & {choice?:Choice;chosen_at?:number;saved:number;legs:(Leg & {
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
    intent:d.intent,operation:crypto.randomUUID(),legs:contracts.map(({key,expiry,strike,bid,ask,quoted,iv})=>
      ({key,expiry,strike,bid,ask,quoted,iv}))};
}

export function Track({draft,done,disabled=false}:{draft:Draft;done:(data:RecordView,original:Draft)=>void;disabled?:boolean}) {
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [retry,setRetry]=useState<{body:Request;original:Draft}|null>(null);
  const lock=useRef(false);
  async function save({body,original}:{body:Request;original:Draft}){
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
      setRetry(null);done(data,original);
    }catch{setError("Save unconfirmed. Check history or retry the original snapshot.");setRetry({body,original});}
    finally{setBusy(false);lock.current=false;}
  }
  return <div className="space-y-1 border-t pt-3">
    <div className="flex flex-wrap items-center gap-2">
      <button disabled={busy||(!retry&&disabled)} onClick={()=>save(retry??{body:snapshot(draft),original:draft})}
        className={"min-h-11 rounded-md border px-3 text-sm font-medium disabled:opacity-50 sm:min-h-9 "+(draft.intent?"bg-primary text-primary-foreground hover:opacity-90":"hover:bg-secondary")}>
        {busy?"Saving…":retry?"Retry original snapshot":draft.intent?"Lock pick & compare":"Track decision"}</button>
      <span className={muted}>{draft.intent?"Private record":draft.contracts.length===1?"Selected only":`Selected + ${draft.contracts.length-1} alternatives`} · No order</span>
    </div>
    <p className={muted}>{draft.intent?"Records the ask after 1 min and bids at your horizon, 5, 15, 30 and 60 min before close.":"Save this comparison and check bids at 5, 15, 30 and 60 min plus your horizon, before close."} Allow 12s for a fresh quote. Continues with this page closed.</p>
    {error && <p role="alert" className="text-xs text-amber-300">{error}</p>}
  </div>;
}

const answers={keep:"Keep",switch:"Switch",pass:"Pass",undecided:"Undecided"} as const;
export function ChoicePanel({record:r,done}:{record:RecordView;done:(r:RecordView)=>void}){
  const [busy,setBusy]=useState(false);
  const [failed,setFailed]=useState<Choice|null>(null);
  const [error,setError]=useState("");
  const [now,tick]=useState(()=>Date.now()/1000);
  const lock=useRef(false);
  const left=Math.ceil(r.saved+60-now);
  const active=!r.choice && left>0;
  useEffect(()=>{
    if(!active)return;
    const id=setInterval(()=>tick(Date.now()/1000),1000);
    return ()=>clearInterval(id);
  },[active]);
  async function record(choice:Choice){
    if(lock.current)return;
    lock.current=true;setBusy(true);setError("");
    try{
      const res=await fetch(apiUrl(url),{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({operation:r.operation,choice})});
      if(res.status===409){
        const body=await res.json();
        setError(typeof body.detail==="string"?body.detail:"Check tracked decisions.");
        setFailed(null);return;
      }
      if(!res.ok)throw new Error();
      const updated:RecordView=await res.json();
      if(updated.operation!==r.operation||updated.choice!==choice)throw new Error();
      done(updated);setFailed(null);
    }catch{
      setFailed(choice);setError("Choice unconfirmed. Check history or retry this choice.");
    }finally{lock.current=false;setBusy(false);}
  }
  return <div className="space-y-2 rounded-lg border p-3 text-sm">
    <p>{r.intent?.prior_help?"Previously assisted":"No prior help reported"} · {r.choice?
      <b>Recorded · {answers[r.choice]}</b>:active?<b>What would you do? · {left}s</b>:"No choice recorded before entry"}</p>
    {!r.choice && (failed || active) && <>
      <div className="flex flex-wrap gap-2">{(Object.keys(answers) as Choice[]).map(c=>
        (c==="switch"&&r.intent?.match!=="alternative") || (failed&&c!==failed)?null:
        <button key={c} disabled={busy} onClick={()=>record(c)}
          className="min-h-10 rounded-md border px-4 font-medium hover:bg-secondary disabled:opacity-50">
          {failed?"Retry · ":""}{answers[c]}</button>)}</div>
      <p className={muted}>One response before the 1-minute quote. No order is placed.</p>
    </>}
    {!r.choice && error && <p role="alert" className="text-amber-300">{error}</p>}
  </div>;
}

// Quote comparison only. A missing or unaffordable entry is never a zero return.
export function delayedResult(r:RecordView,index:number,minutes:number){
  const entry=r.marks[1]?.quotes?.[index], exit=r.marks[minutes]?.quotes?.[index];
  if(!entry || !exit || minutes<=1)return null;
  const debit=entry.ask*100+r.fee;
  const lots=Math.floor((r.budget+1e-8)/debit);
  const profit=Math.max(0,exit.bid*100-r.fee)-debit;
  if(!Number.isFinite(profit)||!(debit>0)||!Number.isFinite(lots)||lots<1)return null;
  return {per100:profit*100/debit,total:profit*lots,lots};
}

function Outcome({r,minutes}:{r:RecordView;minutes:number}){
  const original=delayedResult(r,0,minutes);
  if(!original || !r.choice || r.choice==="undecided")return null;
  const decision=r.choice==="pass"?{per100:0,total:0}:r.choice==="keep"?original:delayedResult(r,1,minutes);
  if(!decision)return null;
  const change=decision.total-original.total;
  return <p className="rounded-md bg-secondary/50 p-3 text-sm">
    <b>{answers[r.choice]} vs original · <span className={tone(change)}>{signed(change)}</span></b>
    {" "}at the same budget · {signed(decision.per100-original.per100)} per $100
    {r.choice==="pass"?" · Pass assumes cash held.":""}
  </p>;
}

export function Journal({latest,done}:{latest:RecordView|null;done:(r:RecordView)=>void}) {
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
      <p className={muted}>Latest 50 decisions · ET · First picks use the 1-minute ask. Explorations use the saved ask. Exit at observed bid, fees included. Quotes only. No fills or between-checkpoint touches inferred.</p>
      {error?<p role="alert" className="text-amber-300">History unavailable. <button onClick={()=>refresh(n=>n+1)}>Retry</button></p>
        :!rows?<p>Loading decisions…</p>:!rows.length?<p>No tracked decisions yet.</p>
        :rows.map(row=><Review key={row.operation} row={row} done={done}/>)}
    </div>}
  </section>;
}

function Review({row:r,done}:{row:RecordView;done:(r:RecordView)=>void}){
  const [horizon,setHorizon]=useState(String(r.minutes));
  const mark=r.marks[horizon];
  return <details className="border-t pt-3">
    <summary className="cursor-pointer">{r.intent?"First pick":"Exploration"} · {r.symbol} ${r.legs[0].strike} {r.side} · {r.legs[0].expiry} · {stamp(r.saved)}
      <span className={muted}> · {r.minutes}m {r.marks[r.minutes].state}</span></summary>
    <div className="mt-3 space-y-3 text-xs leading-5">
      <div>Stock {dollars(r.spot)} · Target {dollars(r.target)} · Wrong at {dollars(r.wrong)} · {r.minutes} min · +{r.goal}% goal
        <p className={muted}>Budget {dollars(r.budget)} · Fee {dollars(r.fee)}/side · Loss limit {r.loss}% · Scenario IV {r.ivShift} pts · Spread ×{r.spread}</p>
        {r.intent?<p>{r.intent.match==="same"?"Lab agreed":r.intent.match==="none"?"No qualifying match":"Lab alternative recorded"} · One-minute entry · Quote comparison only</p>:<p>{r.lens?`Lens as displayed · ${stamp(r.lens.start)} from ${dollars(r.lens.base)} · ${r.lens.delayed?"Delayed ":""}SIP · ${pct(r.lens.move)} finish ±0.5% or farther · ${pct(r.lens.both)} touch both in 1h`:"No active Lens forecast at save"}</p>}
      </div>
      {r.intent && <ChoicePanel record={r} done={done}/>}
      <div className="flex flex-wrap items-center gap-1">{Object.keys(r.marks).map(m=>
        <button key={m} aria-pressed={m===horizon} onClick={()=>setHorizon(m)}
          className="min-h-9 rounded border px-2 aria-pressed:bg-secondary aria-pressed:text-primary">{m}m{r.intent && +m===1?" · entry":+m===r.minutes?" · plan":""}</button>)}</div>
      <p>{mark.state==="closed"?"Outside session":mark.state==="pending"?"Awaiting checkpoint":mark.state==="missed"?"Missed window":mark.state==="unavailable"?"Fresh quotes unavailable":mark.state==="partial"?"Partial quotes":"Observed"}
        {mark.observed && ` · ${stamp(mark.observed)} · Stock ${mark.spot?dollars(mark.spot):"unavailable"}`}</p>
      {r.intent && <Outcome r={r} minutes={+horizon}/>}
      <div className="grid gap-2 md:grid-cols-3">{r.legs.map((leg,i)=>{
        const q=mark.quotes?.[i];
        const entry=r.marks[1]?.quotes?.[i], result=r.intent?delayedResult(r,i,+horizon):null;
        return <div className="min-w-0 rounded-md border p-3" key={leg.key}>
          <b>{r.intent?(i===0?"Original pick":"Lab alternative"):i===0?"Selected":`Alternative ${i}`} · ${leg.strike} · {leg.expiry}</b>
          <div>Saved {dollars(leg.bid)} / {dollars(leg.ask)} · Spread {dollars(leg.ask-leg.bid)}</div>
          <div className={muted}>Quoted {stamp(leg.quoted)} · IV {pct(leg.iv)} modeled</div>
          <div>Δ {greek(leg.delta)} · Γ {greek(leg.gamma)} · Θ {greek(leg.theta)} · Vega {greek(leg.vega)}</div>
          <p className={muted}>Provider Greeks · {leg.greeks_at??"time unknown"} · may lag</p>
          {r.intent?<div className="mt-2 space-y-1">
            <p>1m ask · {entry?dollars(entry.ask):r.marks[1]?.state==="pending"?"Pending":"Unavailable"}</p>
            {+horizon>1 && <p>Exit bid · {q?dollars(q.bid):"No exit mark"}</p>}
            {result?<p className={tone(result.total)}><b>{signed(result.total)} · {result.lots} lots</b> · {signed(result.per100)} / $100</p>:
              entry && entry.ask*100+r.fee>r.budget+1e-8?<p>Over budget at entry</p>:null}
          </div>:q?<p className="mt-1">Bid {dollars(q.bid)} · <b className={tone(q.net)}>{signed(q.net)} / $100</b></p>
            :<p className={muted}>No exit mark</p>}
        </div>;
      })}</div>
    </div>
  </details>;
}
export type {RecordView};
