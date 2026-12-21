import type { Scenario } from "@/lib/contractLab";

export function dollars(value:number) {
  return (value<0?"−":"")+"$"+Math.abs(value).toFixed(2);
}
export const signed=(v:number)=>(v>0?"+":"")+dollars(v);
export const tag=(row:Scenario)=>row.expiry.slice(5).replace("-","/")+" · $"+row.strike;
export const tone=(v:number)=>v<0?"text-rose-400":v>0?"text-emerald-400":"text-muted-foreground";

export function AskSize({size,lots}:{size?:number|null;lots:number}) {
  const short=size!=null && size<lots;
  return <span className={short?"text-amber-300":"text-muted-foreground"}>
    Ask size {size??"unknown"}{short?` · Below modeled qty of ${lots}`:""}
  </span>;
}

export default function Payoff({row,others,spot,wrong,target}: {
  row:Scenario; others:Scenario[]; spot:number; wrong:number; target:number;
}) {
  const extent=Math.max(Math.abs(wrong-spot),Math.abs(target-spot),spot*0.005)*1.22;
  const low=spot-extent, high=spot+extent;
  const x=(p:number)=>50+460*(p-low)/(high-low);
  const value=(r:Scenario,p:number)=>r.pnl(p)*100/r.debit;
  const lines=[...others,row];
  const top=Math.max(5,...lines.map(r=>Math.max(value(r,low),value(r,high))));
  const bottom=Math.min(-5,...lines.map(r=>Math.min(value(r,low),value(r,high))));
  const y=(v:number)=>32+134*(top-v)/(top-bottom);
  return <svg viewBox="0 0 530 202" className="w-full" role="img" aria-label={"Modeled profit per $100 of premium across stock prices for "+tag(row)}>
    {[top,0,bottom].map(n=><g key={n} className="text-muted-foreground">
      <text x="43" y={y(n)+4} fontSize="12" textAnchor="end" fill="currentColor">{Math.round(n)}%</text>
      <path d={`M50 ${y(n)}H510`} stroke="currentColor" opacity={n===0?.65:.2} strokeDasharray={n===0?"4 3":""}/>
    </g>)}
    {lines.map(r=><polyline key={r.key} fill="none" className={r===row?"text-primary":"text-muted-foreground"}
      stroke="currentColor" strokeWidth={r===row?3:1.6} opacity={r===row?1:.55}
      points={Array.from({length:81},(_,i)=>{const p=low+(high-low)*i/80;return x(p)+","+y(value(r,p));}).join(" ")}/>)}
    {[[wrong,"Wrong"],[spot,"Flat"],[target,"Target"]].map(([price,name])=>{
      const p=Number(price);
      const label=name==="Flat"?280:p<spot?Math.min(x(p),185):Math.max(x(p),375);
      return <g key={name} className={name==="Flat"?"text-foreground":name==="Target"?"text-emerald-400":"text-rose-400"}>
        <path d={`M${x(p)} 24V173`} stroke="currentColor" opacity=".4" strokeDasharray="3 3"/>
        <circle cx={x(p)} cy={y(value(row,p))} r="4" fill="currentColor"/>
        <text x={label} y="15" fill="currentColor" textAnchor="middle" fontSize="13">{name}</text>
        <text x={label} y="193" fill="currentColor" textAnchor="middle" fontSize="13">{dollars(p)}</text>
      </g>;
    })}
  </svg>;
}
