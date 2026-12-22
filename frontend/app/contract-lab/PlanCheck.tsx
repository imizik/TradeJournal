import type { Scenario, Thesis } from "@/lib/contractLab";
import { lensPrice } from "@/lib/lensWindow";
import { dollars, signed, tag, tone } from "./Payoff";

type Window = {lower:number;upper:number;to:string;end:number};
type Props = {rows:Scenario[]; selected:Scenario; thesis:Thesis; spot:number; target:number;
  wrong:number; lens:Window|null; now:number; inspect:(r:Scenario)=>void};

// Hold the original number of contracts fixed. Worsening the fill does not refit midpoint IV.
// Dollar amounts below are per contract until normalized to $100 of actual scenario debit.
export function delayedCheck(row:Scenario,t:Thesis,target:number,wrong:number) {
  const late=row.simulate({minutes:t.minutes+15});
  if(!late)return null;
  const debit=row.debit+3;
  const stressed=(price:number)=>Math.max(0,late.pnl(price)+row.debit-3)-debit;
  const gain=100*stressed(target)/debit;
  const loss=100*stressed(wrong)/debit;
  const failures=[];
  if(!row.fits)failures.push("base limits");
  if(row.askSize===null || row.askSize<row.lots)failures.push("unconfirmed size");
  if(!row.lots || debit*row.lots>t.budget+1e-8)failures.push("debit cap");
  if(gain<t.goal-1e-9)failures.push("gain goal");
  if(loss < -t.loss-1e-9)failures.push("loss limit");
  return {row,late:100*late.pnl(target)/row.debit,gain,loss,failures};
}

function distance(price:number,spot:number) {
  const pct=(price/spot-1)*100;
  return dollars(price)+" ("+(pct>0?"+":"")+pct.toFixed(2)+"%)";
}

export default function PlanCheck({rows,selected:r,thesis:t,spot,target,wrong,lens,now,inspect}:Props) {
  const current=delayedCheck(r,t,target,wrong);
  const best=rows.map(row=>delayedCheck(row,t,target,wrong))
    .filter(check=>check!==null && !check.failures.length)
    .sort((a,b)=>b!.gain-a!.gain)[0];
  const edge=lens && (t.side==="call"?lens.upper:lens.lower);
  const gap=edge && r.priceForGoal!==null?(t.side==="call"?1:-1)*(r.priceForGoal-edge):null;
  const extra=now+t.minutes*60-(lens?.end??0);
  return <section aria-label="Plan check" className="space-y-2 rounded-lg border p-3 text-xs leading-5">
    <div className="flex flex-wrap items-baseline justify-between gap-x-3">
      <h3 className="text-sm font-semibold">Plan check</h3>
      <span className={!current || current.failures.length?"text-amber-300":"text-emerald-400"}>
        {!current?"Late exit outside session":current.failures.length?"Check "+current.failures.join(" · "):"Within limits even late with worse fills"}
      </span>
    </div>
    <p>Break even in {t.minutes}m · <b>{r.breakEven===null?"Unreachable":distance(r.breakEven,spot)}</b>
      <span className="text-muted-foreground"> · Per contract if flat, time {signed(r.decay)}, IV {signed(r.vol)}, spread &amp; fees {signed(r.friction)}.</span></p>
    {lens && edge!==null && gap!==null && <p className="text-muted-foreground">
      Goal price {Math.abs(gap)<1e-8?"at":lensPrice(Math.abs(gap))+(gap>0?" beyond":" short of")} the Lens {t.side==="call"?"upper":"lower"} level ({lensPrice(edge)}) at {lens.to} ET.
      {" "}{Math.abs(extra)<1?"Same horizon.":`Your exit is ${Math.ceil(Math.abs(extra)/60)}m ${extra>0?"later":"earlier"}.`} No goal odds inferred.
    </p>}
    {current && <>
      <p className="text-muted-foreground">Target P/L per $100 paid · Same quantity, IV shift and exit spread settings</p>
      <div className="grid grid-cols-3 gap-2">
        {([["On time",100*r.atTarget/r.debit],["15m late",current.late],["Late + 3¢ each way",current.gain]] as const).map(([name,value])=>
          <div key={name} className="flex flex-col justify-between rounded-md bg-background p-2">
            <span>{name}</span><b className={tone(value)}>{signed(value)}</b>
          </div>)}
      </div>
      <p>Wrong price, late + worse fills <b>{signed(current.loss)}</b> per $100.</p>
      {best?<div className="rounded-md bg-secondary p-2">
        <b>Highest stressed target per $100 · {tag(best.row)}</b> · {signed(best.gain)} target / {signed(best.loss)} wrong
        {best.row===r?" · Selected":<button className="block min-h-11 font-semibold text-primary" onClick={()=>inspect(best.row)}>Inspect {tag(best.row)} →</button>}
        {best.row.wide && <span className="text-amber-300"> Wide spread.</span>}
      </div>:<p className="text-amber-300">No loaded contract clears both scenarios at displayed size.</p>}
      <p className="text-muted-foreground">Requires your limits now and 15m late with entry 3¢ higher and exit 3¢ lower, plus enough displayed ask size. Modeled payoff only. Future fills and direction are unknown.</p>
    </>}
  </section>;
}
