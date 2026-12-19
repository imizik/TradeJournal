import { useState, type ReactNode } from "react";
import { salePrices, type Scenario, type Thesis } from "@/lib/contractLab";
import { lensPrice } from "@/lib/lensWindow";
import { cn } from "@/lib/utils";
import { AskSize, dollars, signed, tone } from "./Payoff";

const muted="text-xs leading-5 text-muted-foreground";
const percent=(v:number)=>(v>0?"+":"")+v.toFixed(1)+"%";
type Lens={base:number;lower:number;upper:number;from:string;to:string;delayed?:boolean|null};
export const levelPrice=(name:string,price:number)=>name.startsWith("Lens ")||name==="Flat"?lensPrice(price):dollars(price);
export type MapPoint={name:string;price:number;minutes:number;entry:number;shift:number;spread:number};
type Props={askCell:(point:MapPoint)=>void;r:Scenario;t:Thesis;spot:number;target:number;wrong:number;lens:Lens|null};

export function EntryLimit({r}:{r:Scenario}) {
  const {limit,binding,forSize}=r.plan;
  const gap=limit==null?null:Math.ceil((r.ask-limit)*100-1e-8);
  return <div role="group" aria-label="Entry limits" className="space-y-0.5 text-xs">
    <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
      <span>Ask <b>{dollars(r.ask)}</b></span>
      <span>Max entry <b className="text-base">{limit===null?"None":dollars(limit)}</b> for 1</span>
      <span className={gap===null || gap>0?"text-amber-300":forSize===null?"text-emerald-400":""}>
        {gap===null?"No positive cent price":gap>0?`Need ${gap}¢ better`:gap<0?`${-gap}¢ to limit`:"Ask at limit"}
        {limit!==null && limit<r.bid-1e-9 && " · Below bid"}
      </span>
      {forSize!==null && <span className="text-amber-300">Max {dollars(forSize)} to keep {r.lots} contracts</span>}
    </div>
    <div className={muted}>Per share · Set by {binding.toLowerCase()}
      {r.ceiling!==null && r.ceiling!==limit && ` · Gain alone ${dollars(r.ceiling)}`}
    </div>
    <div><AskSize size={r.askSize} lots={r.lots}/><span className={muted}> · Displayed only, fill uncertain</span></div>
  </div>;
}

export function stressCount(r:Scenario) {
  return `${r.passed}/5${r.missing?" · "+r.missing+" N/A":""}`;
}

function StressTests({r}:{r:Scenario}) {
  return <div className="space-y-2">
    <p className={muted}>Each row changes one assumption from your thesis. A pass needs the gain goal, the wrong-price loss limit and at least one whole contract. The count does not estimate odds.</p>
    <div className="overflow-auto">
      <table aria-label="Stress tests" className="w-full whitespace-nowrap text-right text-xs">
        <thead className="text-muted-foreground"><tr>
          {["Change","Qty","Target","Wrong","Result"].map((h,i)=><th key={h} className={cn("py-2 pr-2 font-medium",!i && "text-left")}>{h}</th>)}
        </tr></thead>
        <tbody>{r.stresses.map(({label,result})=><tr key={label} className="border-t">
          <th className="py-3 pr-2 text-left font-medium">{label}</th>
          {result?<><td className="pr-2">{result.lots}</td>
            <td className={cn("pr-2",tone(result.gain))}>{percent(result.gain)}</td>
            <td className={cn("pr-2",tone(result.adverse))}>{percent(result.adverse)}</td>
            <td className={cn("pr-1 whitespace-normal",result.failures.length?"text-amber-300":"text-emerald-400")}>{result.failures.length?"Miss · "+result.failures.join(" + "):"Pass"}</td></>
            :<td colSpan={4} className={muted}>N/A · Outside session or invalid IV</td>}
        </tr>)}</tbody>
      </table>
    </div>
    <p className={muted}>Returns on debit after fees. The 70% case moves only the target toward spot. A later exit also delays the wrong-price check. N/A cases are untested.</p>
  </div>;
}

function SalePrices({entry,bid,t}:{entry:number;bid:number;t:Thesis}) {
  const sale=salePrices(entry,t);
  if(!sale)return null;
  return <div role="group" aria-label="Option sale prices" className="space-y-1.5 rounded-md bg-background p-2.5 text-xs">
    <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
      <b>Option exit · Entry {dollars(entry)}</b>
      <span className={entry<bid-1e-8?"text-amber-300":"text-muted-foreground"}>
        {entry<bid-1e-8?"Hypothetical entry below bid":"Current bid"} {dollars(bid)}
      </span>
    </div>
    <div className="grid grid-cols-3 gap-1 tabular-nums">
      {([[`Loss ≤ ${t.loss}%`,sale.loss],["Break even",sale.even],[`Gain ≥ ${t.goal}%`,sale.goal]] as const).map(([label,value])=>
        <div key={label} className="min-w-0 break-words">
          <span className="text-muted-foreground">{label}</span>
          <b className="block text-sm">{value===null?"No floor":dollars(value)}</b>
        </div>)}
    </div>
    {entry*100+t.fee>t.budget+1e-8 && <p className="text-amber-300">Over budget for one contract</p>}
    <p className="text-muted-foreground">Minimum sale per share after both fees · Rounded up to cents · No fill assumed</p>
  </div>;
}

function Heatmap({r,t,spot,target,wrong,lens,askCell}:Props) {
  const [changes,set]=useState<{entry?:number;shift?:number;spread?:number}>({});
  const [cell,pick]=useState<{name:string;minutes:number}|null>(null);
  const {entry=r.ask,shift=t.ivShift,spread=t.spread}=changes;
  const times=[...new Set([5,15,30,60,t.minutes])].sort((a,b)=>a-b);
  const levels=[
    {name:"Target",price:target},{name:"70% move",price:spot+(target-spot)*.7},
    {name:"Flat",price:spot},{name:"Wrong",price:wrong},
    ...(lens?[{name:"Lens +",price:lens.upper},{name:"Lens −",price:lens.lower}]:[]),
  ].sort((a,b)=>b.price-a.price);
  const columns=times.map(minutes=>({minutes,sim:r.simulate({entry,shift,spread,minutes})}));
  const row=levels.find(x=>x.name===cell?.name) ?? levels.find(x=>x.name==="Target")!;
  const focused=columns.find(c=>c.minutes===cell?.minutes && c.sim) ?? columns.find(c=>c.minutes===t.minutes)!;
  const {minutes,sim}=focused;
  const shiftRange=Math.max(20,Math.ceil(Math.abs(t.ivShift)),Math.ceil(Math.abs(shift)));
  function slider(key:keyof typeof changes,label:string,value:number,display:string,min:number,max:number,step:number) {
    return <label className="min-w-0 text-xs">
      <span className="flex justify-between gap-1 text-muted-foreground">{label}<b className="text-foreground">{display}</b></span>
      <input type="range" aria-label={label} aria-valuetext={display} className="h-9 w-full accent-primary sm:h-6"
        {...{min,max,step,value}} onChange={e=>set({...changes,[key]:e.target.valueAsNumber})}/>
    </label>;
  }
  return <div className="space-y-2">
    <div className="grid grid-cols-2 gap-x-5 sm:grid-cols-3">
      <div className="col-span-2 sm:col-span-1">
        {slider("entry","Map entry",entry,dollars(entry),.01,Math.max(.02,Math.ceil(Math.max(entry,r.ask*1.25)*100)/100),.01)}
      </div>
      {slider("shift","Map IV shift",shift,shift+" pts",-shiftRange,shiftRange,1)}
      {slider("spread","Map spread",spread,spread+"×",1,10,.5)}
    </div>
    <div className="flex flex-wrap items-center justify-between gap-1 text-xs">
      <span className={muted}>{Object.keys(changes).length?"Map overrides only":"Using thesis"} · Tracking uses ask</span>
      <div className="flex gap-3 text-primary">
        {r.plan.limit!==null && <button className="min-h-11 sm:min-h-6" onClick={()=>set({...changes,entry:r.plan.limit!})}>Try {dollars(r.plan.limit)} base limit</button>}
        <button className="min-h-9 sm:min-h-6" onClick={()=>{set({});pick(null);}}>Reset map</button>
      </div>
    </div>
    <SalePrices entry={entry} bid={r.bid} t={t}/>
    <div className="overflow-auto">
      <table aria-label="Modeled return by stock price and elapsed minutes" className="w-full border-separate border-spacing-0.5 text-center text-xs">
        <thead><tr className="text-muted-foreground"><th className="w-16 text-left font-normal sm:w-36">Stock</th>
          {times.map(m=><th key={m} className={cn("pb-1 font-medium",m===t.minutes && "text-primary")}>{m}m</th>)}</tr></thead>
        <tbody>{levels.map(level=><tr key={level.name}>
          <th className="sticky left-0 whitespace-nowrap bg-card pr-1 text-left font-medium">
            <span className="block text-[10px] text-muted-foreground sm:inline-block sm:w-16 sm:text-xs">{level.name}</span>{levelPrice(level.name,level.price)}
          </th>
          {columns.map(c=>{
            if (!c.sim) return <td key={c.minutes} className="text-muted-foreground">—</td>;
            const v=100*c.sim.pnl(level.price)/c.sim.debit;
            const active=row===level && focused===c;
            return <td key={c.minutes}><button aria-pressed={active}
              aria-label={`${level.name} ${levelPrice(level.name,level.price)} in ${c.minutes} min, ${percent(v)}`}
              className={cn("min-h-11 w-full whitespace-nowrap rounded px-1 text-[11px] hover:ring-1 hover:ring-inset sm:min-h-8 sm:text-xs",
                v>=t.goal?"bg-emerald-400/25":v>0?"bg-emerald-400/10":v< -t.loss?"bg-rose-400/25":v<0?"bg-rose-400/10":"bg-secondary",
                active && "ring-2 ring-inset ring-primary")}
              onClick={()=>pick({name:level.name,minutes:c.minutes})}>{percent(v)}</button></td>;
          })}
        </tr>)}</tbody>
      </table>
    </div>
    {sim?<p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs" aria-live="polite">
      <b>{row.name} · {levelPrice(row.name,row.price)} in {minutes}m</b>
      <span>{signed(sim.pnl(row.price))} each</span>
      {sim.lots?<b className={tone(sim.pnl(row.price))}>{signed(sim.lots*sim.pnl(row.price))} on {sim.lots} × {dollars(sim.debit)}</b>
        :<span className="text-amber-300">Over budget · 0 contracts</span>}
      <button type="button" onClick={()=>askCell({name:row.name,price:row.price,minutes,entry,shift,spread})}
        className="min-h-9 rounded-md border px-2 font-medium text-primary hover:bg-secondary sm:min-h-7">Ask about this cell</button>
      {entry<r.bid-1e-9 && <span className="text-amber-300">Entry below bid</span>}
    </p>:<p role="status" className="text-amber-300">Map IV must stay positive. Raise the shift or reset the map.</p>}
    <p className={muted}>Net return on debit · Stronger colors mark goal met or loss limit exceeded.
      {columns.some(c=>!c.sim) && sim && " Dashes are outside the session."}
      {lens && ` Lens ±0.5% from ${lensPrice(lens.base)}, ${lens.from}–${lens.to} ET${lens.delayed?" (delayed)":""}. Reference levels only. No cell probabilities.`}</p>
  </div>;
}

export default function ScenarioExplorer({children,...props}:Props & {children:ReactNode}) {
  const [view,show]=useState("Heatmap");
  return <div role="group" aria-label="Contract scenarios" className="space-y-3">
    <div className="flex rounded-lg bg-background p-1">
      {["Heatmap","Stress","Payoff"].map(name=><button key={name} aria-pressed={view===name} onClick={()=>show(name)}
        className={cn("min-h-11 flex-1 rounded-md px-1 text-xs font-medium sm:min-h-9",view===name?"bg-secondary text-primary":"text-muted-foreground")}>
        {name}{name==="Stress" && " "+stressCount(props.r)}</button>)}
    </div>
    {view==="Heatmap"?<Heatmap key={props.r.key} {...props}/>:view==="Stress"?<StressTests r={props.r}/>:children}
  </div>;
}
