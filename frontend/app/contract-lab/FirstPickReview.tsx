import { useState } from "react";
import type { RecordView } from "./Decisions";
import { signed, tone } from "./Payoff";
import { comparePicks, type Comparison } from "./outcomes";

const muted="text-xs leading-5 text-muted-foreground";
const titles={switch:"Switches",pass:"Passes",alternative:"All Lab alternatives"};

function Result({rows,kind}:{rows:RecordView[];kind:Comparison}) {
  const x=comparePicks(rows,kind);
  const other=kind==="pass"?"Cash":kind==="switch"?"Switched":"Alternative";
  if(!x.count)return null;
  const smallerLoss=x.change!=null && x.change>0 && x.other!=null && x.other<0;
  return <section aria-label={titles[kind]} className="min-w-0 space-y-2 rounded-lg border bg-background p-3 text-xs leading-5">
    <div className="flex flex-wrap items-center justify-between gap-x-2">
      <b className="text-sm">{titles[kind]}</b>
      <span>{x.priced} of {x.count} priced · {x.days} {x.days===1?"day":"days"}</span>
    </div>
    {kind==="alternative" && <p className={muted}>Includes switches and every other recorded alternative, even if you never chose it. Overlaps the other groups.</p>}
    {x.priced<x.count && <p className="text-amber-300">
      {x.pending} pending · {x.overBudget} over budget · {x.missing} missing quotes
    </p>}
    {x.change!=null && x.original!=null && x.other!=null && <>
      <div className="grid grid-cols-3 gap-1 rounded-md bg-secondary/40 p-2 tabular-nums">
        {([["Original",x.original],[other,x.other],["Difference",x.change]] as const).map(([name,amount])=>
          <div key={name} className="min-w-0 [overflow-wrap:anywhere]">
            <span className={muted}>{name}</span>
            <b className={"block text-sm "+(smallerLoss && name==="Difference"?"text-amber-300":tone(amount))}>{signed(amount)}</b>
          </div>)}
      </div>
      {smallerLoss && <p className="text-amber-300">Smaller loss. Both choices lost money on average.</p>}
      <p>{x.higher} better · {x.lower} worse · {x.same} unchanged</p>
      <p className={x.over||x.thin||x.unknown?"text-amber-300":muted}>{[
        x.over && x.over+" above entry limit",x.thin && x.thin+" short on size",x.unknown && x.unknown+" missing limits or sizes",
      ].filter(Boolean).join(" · ")||"Within recorded limits and displayed sizes"}</p>
      <div className="border-t pt-2">
        <b>3¢ worse each way</b> · {x.stressN} of {x.priced} still affordable
        <p className={muted}>{x.stressed!=null && x.paired!=null?
          <>Avg difference on those same picks · {signed(x.paired)} → <b className="text-foreground">{signed(x.stressed)}</b></>:
          "No comparable picks at stressed prices."}</p>
      </div>
    </>}
  </section>;
}

function Group({rows,assisted}:{rows:RecordView[];assisted:boolean}){
  const picks=rows.filter(r=>r.intent?.prior_help===assisted);
  if(!picks.length)return null;
  const count=(choice:RecordView["choice"])=>picks.filter(r=>r.choice===choice).length;
  const title=assisted?"Previously assisted":"No prior help reported";
  const empty=!picks.some(r=>r.intent?.match==="alternative" || r.choice==="pass");
  return <section className="space-y-2 border-t pt-3" aria-label={title}>
    <h3 className="font-medium">{title} · {picks.length}</h3>
    <p className={muted}>{count("keep")} kept · {count("switch")} switched · {count("pass")} passed · {count("undecided")} undecided · {count(undefined)} without a recorded choice</p>
    {empty?<p className={muted}>No switches, passes or alternative contracts to compare.</p>:
      <div className="grid gap-2 [grid-template-columns:repeat(auto-fit,minmax(min(100%,19rem),1fr))]">
        {(["switch","pass","alternative"] as const).map(kind=><Result key={kind} rows={picks} kind={kind}/>)}
      </div>}
  </section>;
}

export default function FirstPickReview({rows}:{rows:RecordView[]}){
  const [open,setOpen]=useState(false);
  const total=rows.filter(r=>r.intent).length;
  if(!total)return null;
  return <section aria-label="First pick review" className="space-y-3">
    <button type="button" aria-expanded={open} onClick={()=>setOpen(!open)}
      className="min-h-11 rounded-md border px-3 font-medium text-primary hover:bg-secondary">
      {open?"Hide first pick review":"Review first picks"} · {total}
    </button>
    {open && <>
      <div className={muted}>
        <p>First picks among the latest 50 saves, across all tickers. Average dollars per priced decision at its planned exit, with the same budget for both choices.</p>
        <p>Pass holds cash. Stress adds 3¢ to each entry ask, subtracts 3¢ from each exit bid and resizes whole contracts. Missing quotes can hide losses. Warnings overlap and stay in the comparison.</p>
      </div>
      <Group rows={rows} assisted={false}/>
      <Group rows={rows} assisted={true}/>
      <p className={muted}>Decisions can overlap. These quote comparisons cannot establish fills, account returns or what caused a change.</p>
    </>}
  </section>;
}
