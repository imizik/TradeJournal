"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { ArrowRight, MessageCircle } from "lucide-react";
import { useDeskChain, type ChainSide } from "@/components/copilot/DeskChain";
import { useCopilotOn } from "@/components/copilot/useCopilotOn";
import { fields, evaluate, type Input, type Prices } from "./ideas";
import { defaults, levels, quoteIssue, type Scenario, type Thesis } from "@/lib/contractLab";
import { lensDistance, lensLevels, lensPrice, lensWindow } from "@/lib/lensWindow";
import { cn } from "@/lib/utils";
import { useMorning } from "../market-lens/MarketLens";
import { Journal, Track, type RecordView } from "./Decisions";
import FirstPick from "./FirstPick";
import PlanCheck from "./PlanCheck";
import Challenge, { challenge, IdeaBox } from "./Challenge";
import ScenarioExplorer, { EntryLimit, stressCount, type MapPoint } from "./ScenarioExplorer";
import Payoff, { dollars, signed, tag, tone } from "./Payoff";

type Props={firstPick:boolean; assisted:boolean; symbol:string; side:ChainSide; expiry:string|null; strike:number|null};
const card="min-w-0 rounded-xl border bg-card p-4";
const field="min-h-11 min-w-0 rounded-md border bg-background px-2 text-sm text-foreground sm:min-h-9";
const muted="text-xs text-muted-foreground";
const clock=(at:number)=>new Date(at*1000).toLocaleTimeString("en-US",{timeZone:"America/New_York",hourCycle:"h23",hour:"2-digit",minute:"2-digit",second:"2-digit"});
const pct=(v:number)=>v.toFixed(1)+"%";
function useLens(symbol:string,now:number) {
  const {data,error}=useMorning();
  const k=Math.max(0,...Object.keys(data?.panels??{}).map(Number));
  const base=data?.bars?.[symbol]?.[k-1]?.[3], point=data?.panels?.[k]?.[symbol];
  if (!data || error || !base || !point) return null;
  const active=lensWindow(data,k,now);
  if(!active)return null;
  return {...active,...lensLevels(base),base,point,from:clock(active.start).slice(0,5),
    to:clock(active.end).slice(0,5),delayed:data.delayed};
}

export default function ContractLab(props:Props) {
  const router=useRouter();
  const on=useCopilotOn();
  const [ticker,type]=useState(props.symbol);
  const valid=/^[A-Z]{1,6}$/.test(ticker);
  return <div className="mx-auto max-w-[1440px] space-y-4 pb-12 text-sm tabular-nums">
    <header className="flex flex-wrap items-center justify-between gap-3">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
        <h1 className="text-2xl font-semibold tracking-tight">Contract Lab</h1>
        <Link className="text-xs text-primary hover:underline" href="/contract-lab?mode=morning">Morning call</Link>
        <Link className="rounded-md border px-3 py-2 text-xs font-medium text-primary hover:bg-secondary"
          href={`/contract-lab?symbol=${props.symbol}${props.firstPick?"":"&mode=assisted"}`}>{props.firstPick?"Explore contracts":"Track first pick"}</Link>
        <Link className="text-xs text-primary hover:underline" href="/market-lens">Market Lens ↗</Link>
      </div>
      <form className="flex items-center gap-2" onSubmit={e=>{
        e.preventDefault();
        if(valid) router.push("/contract-lab?symbol="+ticker+(props.firstPick?"&mode="+(props.assisted?"assisted":"first"):""));
      }}>
        <input className={cn(field,"w-28 font-semibold")} value={ticker} aria-label="Ticker" maxLength={6}
          onChange={e=>type(e.target.value.toUpperCase().trim())}/>
        <button disabled={!valid} className={cn(field,"inline-flex items-center gap-2 hover:bg-secondary disabled:opacity-50")}>Load chain <ArrowRight size={14}/></button>
      </form>
    </header>
    {!valid && <p role="alert">Enter a stock or ETF ticker with one to six letters.</p>}
    {!on?<p className={card}>The owner’s Copilot desk and its chain feed must be enabled for Contract Lab.</p>
      :props.symbol && <Workbench {...props}/>}
  </div>;
}

function Workbench({symbol,side,expiry,strike,firstPick,assisted}:Props) {
  const [latest,saved]=useState<RecordView|null>(null);
  const [now,setNow]=useState(()=>Date.now()/1000);
  useEffect(()=>{
    const tick=()=>setNow(Date.now()/1000);
    const id=setInterval(tick,2000);
    document.addEventListener("visibilitychange",tick);
    return ()=>{clearInterval(id);document.removeEventListener("visibilitychange",tick);};
  },[]);
  const [inputs,edit]=useState({...defaults,side});
  const [prices,pin]=useState<Prices|null>(null);
  const [first,choose]=useState(expiry);
  const [second,compare]=useState("auto");
  const [pick,select]=useState<{date:string;strike:number}|null>(strike && expiry?{date:expiry,strike}:null);
  const [link,open]=useState<ReturnType<typeof challenge>|null>(null);
  const main=useDeskChain(symbol,first,true,expiry===first?strike:null);
  const a=main.data;
  const dates=a?.expiries??[];
  const date=first??a?.expiration??"";
  const other=second==="auto"?dates.find(x=>x.date!==date)?.date??"":second;
  const extra=useDeskChain(symbol,other||null,!!other && other!==date && !!a && a.state==="ok" && a.session==="open",
    expiry===other?strike:null);
  const lens=useLens(symbol,now);
  const issue=main.error||(!a?"Loading the option chain…":quoteIssue(a,symbol,first,now));
  const b=extra.data;
  const problem=other && (extra.error||(!b?"Loading comparison…":quoteIssue(b,symbol,other,now)));
  const spot=issue?null:a?.spot;
  const gap=lens && spot?lensDistance(lens.base,lens.start,spot,a?.trade_at,now):null;
  const lensLine=lens?`${symbol} · ${lens.from}–${lens.to} ET from ${lensPrice(lens.base)} · ${lens.delayed?"Delayed ":""}SIP · ${lens.left} min left. Original hour · ${pct(lens.point.move*100)} finish at or beyond ${lensPrice(lens.lower)} / ${lensPrice(lens.upper)} (±0.5%) · ${pct(lens.point.both*100)} touch both levels. Neither predicts direction or a target hit.`+
    (gap?` Trade ${clock(gap.trade)} ET · ${gap.lowerGap} · ${gap.upperGap}.`:"")
    :"No active Lens forecast for this ticker. No directional signal.";
  const chains=a && !issue?[a,...(other && !problem && b && b.expiration!==date?[b]:[])]:[];
  const {draft,rows,invalidText}=evaluate(chains,spot,now,inputs,prices);
  const [undo,remember]=useState<{inputs:Thesis;prices:Prices|null;pick:typeof pick;first:typeof first;second:string}|null>(null);
  const [revision,resetMap]=useState(0);
  const selected=pick?rows.find(r=>r.expiry===pick.date && r.strike===pick.strike):rows.find(r=>r.lots);
  const others=rows.filter(r=>r!==selected && r.lots).slice(0,2);
  const skipped=chains.reduce((sum,c)=>sum+c.rows.length,0)-rows.length;
  const {target,wrong}=levels(spot??0,draft);
  function input(key:Input) {
    const [title,min,max,step]=fields[key];
    return <label key={key} className={cn(muted,"grid min-w-0 gap-1")}>{title}
      <input className={field} type="number" min={min} max={max} step={step} value={Number.isFinite(draft[key])?draft[key]:""}
        onChange={e=>edit({...inputs,[key]:e.target.valueAsNumber})}/></label>;
  }
  function fixedInput(key:"target"|"wrong",label:string) {
    const price=prices![key];
    return <label className={cn(muted,"grid min-w-0 gap-1")}>{label}
      <input className={field} type="number" min={0.01} step={0.01} value={Number.isFinite(price)?price:""}
        onChange={e=>pin({...prices!,[key]:e.target.valueAsNumber})}/></label>;
  }
  function chooseDate(value:string) {
    choose(value); select(null);
    if(value===second) compare(date);
  }
  const fitCount=rows.filter(r=>r.fits).length;
  return <>
    <section className={cn(card,"flex flex-wrap items-center gap-x-4 gap-y-2")} aria-label="Market data">
      <b className="text-lg">{symbol} {spot?lensPrice(spot):"—"}</b>
      {issue?<p role="status" className="text-amber-300">{issue}</p>:<span className={muted}>
        <span className="text-emerald-400">● Tradier</span> · Stock trade {clock(a!.trade_at!)} ET · Chain {clock(a!.fetched_at!)} ET · Refreshes every 15s
      </span>}
      {!firstPick && <div className="w-full border-t pt-2 text-xs leading-5"><b className="mr-2 text-primary">Lens</b>{lensLine}</div>}
    </section>
    <div className="grid gap-4 xl:grid-cols-[300px_minmax(0,1fr)]">
      <section className={cn(card,"space-y-3")}>
        <div className="flex items-center justify-between"><h2 className="font-semibold">Your thesis</h2>
          <button className={muted+" hover:underline"} onClick={()=>{edit({...defaults,side:draft.side});pin(null);select(null);}}>Reset inputs</button></div>
        {!firstPick && <IdeaBox symbol={symbol} disabled={!spot || !!invalidText}
          build={idea=>open(challenge(symbol,spot!,a!.trade_at!,draft,[],lensLine,idea))}/>}
        {undo && <div className="flex flex-wrap items-center justify-between gap-1 text-xs">
          <span>Copilot inputs applied</span>
          <button className="min-h-9 text-primary" onClick={()=>{
            edit(undo.inputs);pin(undo.prices);select(undo.pick);choose(undo.first);compare(undo.second);
            remember(null);resetMap(n=>n+1);
          }}>Restore previous inputs</button></div>}
        <div className="grid grid-cols-2 rounded-lg bg-background p-1">{(["call","put"] as const).map(s=>
          <button key={s} aria-pressed={draft.side===s} onClick={()=>{edit({...inputs,side:s});pin(null);select(null);}}
            className={cn("min-h-11 rounded-md text-sm font-medium sm:min-h-9",draft.side===s?"bg-secondary text-primary":"text-muted-foreground")}>
            {s==="call"?"Bullish · Calls":"Bearish · Puts"}</button>)}</div>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-2">
          <label className={cn(muted,"grid gap-1")}>Expiry
            <select className={field} value={date} onChange={e=>chooseDate(e.target.value)}>
              {!dates.some(x=>x.date===date) && <option value={date}>{date || "Nearest"}</option>}
              {dates.map(x=><option key={x.date}>{x.date}</option>)}</select></label>
          <label className={cn(muted,"grid gap-1")}>Compare with
            <select className={field} value={other} onChange={e=>{compare(e.target.value);select(null);}}>
              <option value="">One expiry</option>
              {dates.filter(x=>x.date!==date).map(x=><option key={x.date}>{x.date}</option>)}</select></label>
          <button className="col-span-2 flex justify-between text-xs text-primary" disabled={!spot && !prices}
            onClick={()=>pin(prices?null:{target:+target.toFixed(2),wrong:+wrong.toFixed(2)})}>
            <span className="text-muted-foreground">{prices?"Fixed prices":"Moves from live price"}</span>
            {prices?"Use % moves":"Pin $ levels"}</button>
          {prices?fixedInput("target","Target price $"):input("target")}
          {prices?fixedInput("wrong","Wrong price $"):input("adverse")}
          {input("minutes")}{input("budget")}{input("goal")}{input("loss")}
        </div>
        {!prices && <label className={cn(muted,"flex items-center gap-2")}>Move
          <input aria-label="Explore target move" type="range" min={0.01} max={Math.max(3,inputs.target||0)} step={0.01}
            className="min-w-0 flex-1 accent-primary" value={inputs.target||0.01} onChange={e=>edit({...inputs,target:e.target.valueAsNumber})}/>
          {spot && Number.isFinite(target)?dollars(target):"—"}
        </label>}
        <div className="border-t pt-3">
          <div className="flex justify-between gap-1 text-xs"><b>Stress test</b>
            <button className="text-primary" onClick={()=>edit({...inputs,ivShift:-5,spread:2})}>−5 IV pts · 2× spread</button></div>
          <div className="mt-2 grid grid-cols-2 gap-3">{input("ivShift")}{input("spread")}</div>
          <details className="mt-3 text-xs text-muted-foreground"><summary className="cursor-pointer">Fees · {Number.isFinite(draft.fee)?dollars(draft.fee):"—"} per side</summary>
            <div className="mt-2">{input("fee")}</div></details>
        </div>
      </section>
      <section className={cn(card,"space-y-3")} aria-label="Scenario">
        {a?.earnings && chains.some(c=>c.expiration && c.expiration>=a.earnings!.date) && <p className="text-xs text-amber-300">
          Earnings {a.earnings.date} · At least one expiry spans this date. A change in IV can dominate the modeled result.</p>}
        {firstPick?<FirstPick {...{symbol,assisted,spot,target,wrong,rows}} tradeAt={a?.trade_at}
          draft={draft} pick={pick} select={select} done={saved} issue={issue||invalidText||problem||null}/>
        :<>
        {problem && !issue && <p className="text-xs text-amber-300">{other} · {problem} Showing the first expiry only.</p>}
        {invalidText && <p role="alert" className="text-amber-300">{invalidText}</p>}
        {(pick || selected) && <div className="flex flex-wrap items-center justify-between gap-x-3 text-xs">
          <span className="text-muted-foreground">{pick?`Pinned $${pick.strike} · ${pick.date} · Quotes still update`:
            "Auto · The top affordable contract can change"}</span>
          <button type="button" className="min-h-11 text-primary hover:underline sm:min-h-7" onClick={()=>
            select(!pick && selected?{date:selected.expiry,strike:selected.strike}:null)}>{pick?"Follow ranking":"Pin contract"}</button>
        </div>}
        {!issue && !invalidText && pick && !selected && <p role="status">Selected {pick.date} ${pick.strike} is unavailable or excluded. Choose another strike below.</p>}
        {!issue && !invalidText && !rows.length && <p role="status">No fresh two-sided standard quotes could be priced. Waiting for the next update.</p>}
        {!issue && !invalidText && rows.length>0 && !rows.some(r=>r.lots) && <p role="status">No whole contract fits this debit cap.</p>}
        {spot && selected && selected.lots>0?<><Detail key={revision} {...{symbol,spot,selected,others,wrong,target,fitCount,lens}} thesis={draft}
          check={<PlanCheck {...{rows,selected,spot,target,wrong,now}} lens={gap?lens:null} thesis={draft}
            inspect={r=>select({date:r.expiry,strike:r.strike})}/>}
          ask={point=>open(challenge(symbol,spot,a!.trade_at!,draft,[selected,...others],lensLine,point))}/>
          <Track done={saved} draft={{symbol,spot,trade_at:a!.trade_at!,target,wrong,thesis:draft,contracts:[selected,...others],
            lens:lens?{base:lens.base,start:lens.start,move:lens.point.move,both:lens.point.both,delayed:lens.delayed===true}:null}}/></>:
          <div className="py-8 text-center text-muted-foreground">{selected && !selected.lots?"Selected contract exceeds the debit cap.":"A priced contract is required to see modeled gains and losses."}</div>}
        </>}
      </section>
    </div>
    <Journal latest={latest} done={saved} blind={firstPick} settling={!a && !main.error}/>
    {!firstPick && !!rows.length && <Comparison {...{rows,selected,skipped,fitCount}} side={draft.side} select={r=>select({date:r.expiry,strike:r.strike})}/>}
    <p className={muted+" leading-5"}>Long options only. You can lose the full debit. The wrong-price scenario is neither a stop nor a loss cap.
      Model uses midpoint implied volatility, European exercise, zero interest and dividends, calendar time and 4 PM ET for future expiries.
      Entry at ask, exit at modeled value less the adjusted half spread, with fees each way. Quotes can move or fail to fill.
      Early exercise, price impact and changes in volatility skew are excluded.</p>
    {link && !firstPick && <Challenge link={link} close={()=>open(null)}
      {...{chains,spot,now,inputs,lensLine}} issue={issue || problem || null}
      apply={(next,levels,row)=>{
        remember({inputs,prices,pick,first,second});
        edit(next);pin(levels);select({date:row.expiry,strike:row.strike});
        resetMap(n=>n+1);open(null);
      }}/>}
  </>;
}

function Detail({symbol,spot,selected:r,others,wrong,target,fitCount,lens,thesis:t,ask,check}:{
  check:React.ReactNode;
  symbol:string;spot:number;selected:Scenario;others:Scenario[];wrong:number;target:number;fitCount:number;lens:ReturnType<typeof useLens>;thesis:Thesis;ask:(point?:MapPoint)=>void;
}) {
  const need=r.priceForGoal;
  return <>
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div><h2 className="text-lg font-semibold">{symbol} ${r.strike} {t.side} · {r.expiry}</h2>
        <div className={muted+" mt-1"}>{r.lots} × {dollars(r.debit)} · <b className="text-foreground">{dollars(r.debit*r.lots)} at risk</b> · IV {pct(r.iv*100)}</div>
      </div>
      <button onClick={()=>ask()} className="inline-flex min-h-11 items-center gap-2 rounded-md bg-primary px-3 font-medium text-primary-foreground hover:opacity-90 sm:min-h-9">
        <MessageCircle size={15}/>Challenge with Copilot</button>
    </div>
    <div className={cn("rounded-md border px-3 py-2 text-xs leading-5",r.fits?"border-emerald-400/30 text-emerald-400":"border-amber-400/30 text-amber-300")}>
      <b>{r.fits?"Fits your inputs":!fitCount?"No priced contract fits":"Outside your limits"}</b>
      {" · "}{need===null?"Goal unreachable":`For +${t.goal}% in ${t.minutes} min, ${symbol} needs ${t.side==="call"?"≥":"≤"} ${dollars(need)} (${need>spot?"+":""}${((need/spot-1)*100).toFixed(2)}%).`}
      {r.atWrong < -t.loss*r.debit/100 && " Exceeds your loss limit at the wrong price."}
      {r.wide && " Wide spread."}
    </div>
    <EntryLimit r={r}/>
    <div className="grid grid-cols-3 gap-2">
      {([["Target",target,r.atTarget],["Flat",spot,r.flat],["Wrong",wrong,r.atWrong]] as const).map(([name,price,value])=>
        <div key={name} className="rounded-md bg-background p-2 sm:p-3">
          <div className={muted}>{name} <span className="inline-block">{name==="Flat"?lensPrice(price):dollars(price)}</span></div>
          <div className={cn("my-1 break-words text-sm font-semibold sm:text-xl",tone(value))}>{signed(value*r.lots)}</div>
          <div className={muted}>{pct(100*value/r.debit)}</div>
        </div>)}
    </div>
    {check}
    <ScenarioExplorer askCell={ask} {...{r,t,spot,target,wrong,lens}}>
    <div className="mx-auto max-w-[650px]">
      <Payoff row={r} {...{others,spot,wrong,target}}/>
      <p className={muted+" text-center"}>Return on debit in {t.minutes} min · <span className="text-primary">{tag(r)}</span>
        {others.length>0 && " · Gray "+others.map(tag).join(" and ")}</p>
    </div>
    </ScenarioExplorer>
    <div className="flex flex-wrap gap-x-4 gap-y-1 border-t pt-3 text-xs">
      <b>Flat P/L</b><span>Time {signed(r.decay*r.lots)}</span><span>IV {signed(r.vol*r.lots)}</span>
      <span>Spread & fees {signed(r.friction*r.lots)}</span>
    </div>
    <p className={muted}>Bid {dollars(r.bid)} · Ask {dollars(r.ask)} · Quote {clock(r.quoted)} ET · Copilot opens an editable snapshot. Nothing sends automatically.</p>
  </>;
}

function Comparison({rows,selected,skipped,fitCount,side,select}:{
  rows:Scenario[];selected?:Scenario;skipped:number;fitCount:number;side:ChainSide;select:(r:Scenario)=>void;
}) {
  const [byStress,toggle]=useState(false);
  const displayed=byStress?[...rows].sort((x,y)=>y.passed-x.passed):rows;
  return <section className={card}>
    <div className="flex flex-wrap items-baseline justify-between gap-1">
      <h2 className="font-semibold">Compare {side}s · {fitCount} of {rows.length} fit</h2>
      <button aria-pressed={byStress} className="min-h-11 rounded-md border px-3 text-xs text-primary sm:min-h-9"
        onClick={()=>toggle(!byStress)}>{byStress?"Restore default sort":"Sort by stress passes"}</button>
      <span className={muted}>P/L per $100 of debit · {skipped} excluded</span>
    </div>
    <p className={muted+" mt-1 leading-5"}>Select a strike to inspect. Max entry meets the gain goal, wrong-price loss limit and budget for one contract. Qty and P/L use the ask. Ask size shows displayed contracts only (— unknown). It can change and does not affect fit. Stress counts independent checks passed out of five.
      {byStress?" Display order only. Tracking and Copilot keep the default alternatives.":" Fits sort by smallest modeled loss at your wrong price per $100."}
      Gray rows exceed the budget. Missing, nonstandard, stale (over 90s), zero-bid or unpriceable quotes are excluded.</p>
    <div className="mt-3 max-h-96 overflow-auto">
      <table className="w-full whitespace-nowrap text-right text-xs">
        <thead className="sticky top-0 z-10 bg-card text-muted-foreground"><tr>
          {["Strike · Expiry","Bid / Ask","Max entry","Stress","Qty / Ask size","Total debit","Stock for goal","Target","Flat","Wrong","Quote ET"].map((label,i)=>
            <th key={label} className={cn("p-2 font-medium",!i && "sticky left-0 bg-card text-left")}>{label}</th>)}
        </tr></thead>
        <tbody>{displayed.map(r=><tr key={r.key} className={cn("border-t",selected===r?"bg-secondary":!r.lots?"text-muted-foreground":"")}>
          <td className={cn("sticky left-0 text-left",selected===r?"bg-secondary":"bg-card")}>
            <button aria-pressed={selected===r} onClick={()=>select(r)}
              className={cn("min-h-11 px-2 font-medium hover:underline sm:min-h-9",selected===r && "text-primary")}>
              ${r.strike} · {r.expiry.slice(5)} {r.fits && <span className="text-emerald-400">Fits</span>}
            </button>
          </td>
          <td className={cn("px-2",r.wide && "text-amber-300")}>{r.bid.toFixed(2)} / {r.ask.toFixed(2)}{r.wide && " wide"}</td>
          <td className="px-2">{r.plan.limit===null?"None":dollars(r.plan.limit)}</td>
          <td className="px-2">{stressCount(r)}</td>
          <td className={cn("px-2",r.askSize!=null && r.lots>r.askSize && "text-amber-300")}>{r.lots} / {r.askSize??"—"}</td>
          <td className="px-2">{r.lots?dollars(r.lots*r.debit):dollars(r.debit)+" each"}</td>
          <td className="px-2">{r.priceForGoal==null?"—":dollars(r.priceForGoal)}</td>
          {[r.atTarget,r.flat,r.atWrong].map((v,i)=><td className={cn("px-2",r.lots>0 && tone(v))} key={i}>{signed(v*100/r.debit)}</td>)}
          <td className="px-2 text-muted-foreground">{clock(r.quoted)}</td>
        </tr>)}</tbody>
      </table>
    </div>
  </section>;
}
