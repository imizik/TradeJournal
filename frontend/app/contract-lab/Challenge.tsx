import { useEffect, useRef } from "react";
import CopilotPanel, { type PanelLink } from "@/components/copilot/CopilotPanel";
import { levels, type Scenario, type Thesis } from "@/lib/contractLab";
import { dollars, signed } from "./Payoff";

const stamp=(epoch:number)=>new Date(epoch*1000).toISOString();

export function challenge(symbol:string,spot:number,at:number,t:Thesis,rows:Scenario[],lens:string) {
  const {target,wrong}=levels(spot,t);
  const context=[
    `Challenge my long ${symbol} ${t.side} idea. Compare the selected contract with the alternatives and passing. What would break my thesis? Do not assume a direction or a fill.`,
    `Snapshot only. Stock ${dollars(spot)} at ${stamp(at)}. Target ${dollars(target)}, wrong at ${dollars(wrong)} in ${t.minutes} min. Max premium ${dollars(t.budget)}, goal +${t.goal}%, loss tolerance at wrong price ${t.loss}%.`,
    lens,
    `Modeled at the horizon, zero carry, midpoint implied IV shifted ${t.ivShift} points, pay ask, sell at model less ${t.spread}× half spread, fee ${dollars(t.fee)} per contract per side. Entire debit at risk. Dollar P/L below is for whole lots.`,
    ...rows.map((r,i)=>`${i===0?"Selected":"Alternative"} ${r.expiry} $${r.strike} ${t.side} at ${stamp(r.quoted)} bid/ask ${r.bid}/${r.ask}, IV ${(100*r.iv).toFixed(1)}%, ${r.lots} contracts, debit ${dollars(r.debit*r.lots)}, target/flat/wrong ${[r.atTarget,r.flat,r.atWrong].map(v=>signed(v*r.lots)).join("/")}, goal stock ${r.priceForGoal==null?"unreachable":dollars(r.priceForGoal)}. ${r.fits?"Fits":"Outside limits"}.`),
  ].join("\n");
  return {symbol,context,investigation:null};
}

// The link is captured on click. Live polls must never rewrite an open conversation or its unsent draft.
export default function Challenge({link,close}:{link:PanelLink;close:()=>void}) {
  const dialog=useRef<HTMLDialogElement>(null);
  useEffect(()=>{
    const box=dialog.current!;
    box.showModal();
    return ()=>box.close();
  },[]);
  return <dialog ref={dialog} onCancel={close} aria-label={"Copilot for "+link.symbol}
    className="fixed inset-y-0 left-auto right-0 m-0 h-dvh max-h-dvh w-full max-w-full overflow-y-auto bg-card p-0 text-foreground backdrop:bg-black/50 sm:w-[30rem] sm:border-l">
    <CopilotPanel link={link} variant="panel" onClose={close}/>
  </dialog>;
}
