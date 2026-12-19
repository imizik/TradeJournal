"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import type { Scenario, Thesis } from "@/lib/contractLab";
import { Track, ChoicePanel, type Draft, type RecordView } from "./Decisions";
import { dollars, signed, tag, tone } from "./Payoff";

type Picked={date:string;strike:number};
type Props={
  symbol:string; assisted:boolean; spot?:number|null; tradeAt?:number|null;
  target:number; wrong:number; rows:Scenario[]; draft:Thesis;
  pick:Picked|null; select:(p:Picked)=>void; issue:string|null;
  done:(r:RecordView)=>void;
};
const muted="text-xs leading-5 text-muted-foreground";

export default function FirstPick({symbol,assisted,spot,tradeAt,target,wrong,rows,draft,pick,select,issue,done}:Props){
  const [prior,setPrior]=useState(assisted?"yes":"");
  const [locked,setLocked]=useState<{record:RecordView;original:Draft}|null>(null);
  const heading=useRef<HTMLHeadingElement>(null);
  useEffect(()=>{
    if(heading.current){
      heading.current.focus({preventScroll:true});
      heading.current.scrollIntoView({block:"start"});
    }
  },[locked?.record.operation]);
  if(locked){
    const {record,original}=locked;
    const row=(label:string,value:(r:Scenario,index:number)=>ReactNode)=>
      <tr className="border-t" key={label}>
        <th scope="row" className="py-1.5 text-left font-normal text-muted-foreground">{label}</th>
        {original.contracts.map((r,i)=><td key={r.key} className="py-1.5 pl-1 font-medium">{value(r,i)}</td>)}
      </tr>;
    return <div className="max-w-2xl space-y-2.5">
      <div className="flex flex-wrap items-center justify-between gap-x-3">
        <h2 ref={heading} tabIndex={-1} className="scroll-mt-16 font-semibold outline-none">Locked comparison · {record.symbol} {record.side}</h2>
        <span className="text-xs text-primary">Snapshot · {record.minutes} min</span>
      </div>
      <p className={muted}>Stock {dollars(record.spot)} · target {dollars(record.target)} · wrong at {dollars(record.wrong)} · budget {dollars(record.budget)}. Live edits won’t change this record.</p>
      <p className="text-sm">{record.intent?.match==="same"?"Your pick also ranks first.":record.intent?.match==="none"?"No contract met all your limits.":"Lab ranks by smallest modeled loss per $100 at your wrong price."}</p>
      <table aria-label="Locked contracts" className="w-full table-fixed text-right text-xs tabular-nums [overflow-wrap:anywhere] sm:text-sm">
        <thead><tr>
          <th scope="col" className="w-[29%] text-left font-normal text-muted-foreground">Contract</th>
          {original.contracts.map((r,i)=><th scope="col" key={r.key} className="pb-2 pl-1 align-top">
            <span className="block text-xs font-normal text-muted-foreground">{i?"Lab alternative":"Original pick"}</span>
            <span className="block my-0.5">{tag(r)}</span>
            <span className={r.fits?"text-xs font-normal":"text-xs font-normal text-amber-300"}>{r.fits?"Fits":"Outside limits"}</span>
          </th>)}
        </tr></thead>
        <tbody>
          {row("Qty × debit",r=>`${r.lots} × ${dollars(r.debit)}`)}
          {row("At risk",r=>dollars(r.debit*r.lots))}
          {row("Ask size",(r,i)=>{
            const size=record.legs[i].ask_size;
            return size!=null && size<r.lots?<span className="text-amber-300">{size} of {r.lots} shown</span>:size??"Unknown";
          })}
          {row("Max entry for 1",r=>r.plan.limit===null?"None":dollars(r.plan.limit))}
          {row("Spread / ask",r=>((r.ask-r.bid)*100/r.ask).toFixed(1)+"%")}
          {row(`For +${record.goal}%`,r=>r.priceForGoal===null?"Unreachable":dollars(r.priceForGoal))}
          <tr className="border-t bg-secondary/40"><th colSpan={original.contracts.length+1}
            className="px-1 py-1.5 text-left font-normal">Modeled P/L per $100 · Fees included</th></tr>
          {([["Target","atTarget"],["Flat","flat"],["Wrong","atWrong"]] as const).map(([label,key])=>
            row(label,r=><span className={tone(r[key])}>{signed(r[key]*100/r.debit)}</span>))}
        </tbody>
      </table>
      <p className={muted}>Displayed size can change. Your entire premium is at risk.</p>
      <ChoicePanel record={record} done={r=>{setLocked({record:r,original});done(r);}}/>
      <a className="inline-block py-2 text-xs font-medium text-primary" href={"/contract-lab?mode=assisted&symbol="+symbol}>Start another comparison →</a>
    </div>;
  }
  // Never use the sorted table's default as evidence of the owner's intent.
  const options=[...rows].sort((a,b)=>a.expiry.localeCompare(b.expiry)||a.strike-b.strike);
  const selected=options.find(r=>r.expiry===pick?.date && r.strike===pick.strike);
  const best=rows.find(r=>r.fits);
  const match=!best?"none":best===selected?"same":"alternative";
  const blocked=issue || (draft.minutes<2?"Choose at least 2 minutes for a delayed entry.":
    !selected?(pick?"Original contract unavailable. Choose a fresh strike.":"Choose your contract first."):
    !selected.lots?"Original contract exceeds the debit cap.":null);
  return <div className="max-w-xl space-y-5 py-1">
    <div>
      <h2 className="text-lg font-semibold">What would you buy?</h2>
      <p className={muted}>Choose before seeing the ranking. Locking saves your pick and the best qualifying match at the same time. You can still pass.</p>
    </div>
    <label className="grid gap-2 font-medium">Original contract
      <select className="min-h-11 w-full min-w-0 rounded-md border bg-background px-2"
        value={selected?.key??""} onChange={e=>{
          const r=options.find(x=>x.key===e.target.value);
          if(r)select({date:r.expiry,strike:r.strike});
        }}>
        <option disabled value="">Select a strike and expiry</option>
        {options.map(r=><option key={r.key} value={r.key}>{r.expiry} · ${r.strike} {draft.side} · Ask {dollars(r.ask)}</option>)}
      </select>
    </label>
    {selected && <div className="grid grid-cols-2 gap-3 rounded-lg bg-secondary/40 p-4">
      <div><div className={muted}>Bid / Ask</div><b>{dollars(selected.bid)} / {dollars(selected.ask)}</b></div>
      <div><div className={muted}>One contract with fee</div><b>{dollars(selected.debit)}</b></div>
    </div>}
    {assisted?<p className={muted}>Opened from a comparison. This pick is marked as previously assisted.</p>:
    <fieldset className="space-y-2"><legend>Already checked Lens, Lab rankings or Copilot for this idea?</legend>
      {["no","yes"].map(v=><button key={v} aria-pressed={prior===v} onClick={()=>setPrior(v)}
        className="mr-2 min-h-10 rounded-md border px-4 aria-pressed:border-primary aria-pressed:text-primary">{v==="yes"?"Yes":"No"}</button>)}
    </fieldset>}
    {blocked && <p className={muted}>{blocked}</p>}
    <Track draft={{symbol,spot:spot??0,trade_at:tradeAt??0,target,wrong,thesis:draft,lens:null,
        intent:{prior_help:prior==="yes",match},contracts:selected?[selected,...(best&&best!==selected?[best]:[])]:[]}}
      disabled={!!blocked||!prior||!tradeAt||!spot}
      done={(record,original)=>{setLocked({record,original});done(record);}}/>
  </div>;
}
