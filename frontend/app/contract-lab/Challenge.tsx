import { useEffect, useRef, useState } from "react";
import { Sparkles } from "lucide-react";
import CopilotPanel, { type PanelLink } from "@/components/copilot/CopilotPanel";
import type { ChainReply } from "@/components/copilot/DeskChain";
import { levels, salePrices, type Scenario, type Thesis } from "@/lib/contractLab";
import { lensPrice } from "@/lib/lensWindow";
import { evaluate, readIdea, type Prices } from "./ideas";
import { AskSize, dollars, signed } from "./Payoff";
import { levelPrice, stressCount, type MapPoint } from "./ScenarioExplorer";

const stamp=(epoch:number)=>new Date(epoch*1000).toISOString();
const limit=(price:number|null)=>price===null?"none":dollars(price);
const format=(symbol:string)=>`LAB ${symbol} call target <price> wrong <price> minutes <integer> budget <dollars> goal <percent>`;

export function IdeaBox({symbol,disabled,build}:{symbol:string;disabled:boolean;build:(idea:string)=>void}) {
  const [idea,setIdea]=useState("");
  return <details className="rounded-lg border border-primary/30 bg-background px-3 text-xs">
    <summary className="min-h-11 cursor-pointer py-3 font-medium text-primary"><Sparkles className="mx-1 inline" size={14}/>Build with Copilot</summary>
    <label className="block text-muted-foreground">Your {symbol} idea
      <textarea value={idea} onChange={e=>setIdea(e.target.value)} rows={3} maxLength={600}
        placeholder="Up 1% in 45 minutes. Risk $500 for a 20% gain. Wrong if it falls 0.4%."
        className="mt-1 w-full resize-y rounded-md border bg-card p-2 text-base text-foreground sm:text-sm"/>
    </label>
    <p className="my-2 leading-5 text-muted-foreground">Review the draft, then send. Lab prices suggested inputs with fresh quotes.</p>
    <button type="button" disabled={disabled || !idea.trim()} onClick={()=>build(idea.trim())}
      className="mb-3 min-h-11 w-full rounded-md bg-primary font-medium text-primary-foreground disabled:opacity-40 sm:min-h-9">Review with Copilot</button>
  </details>;
}

function contract(r:Scenario, index:number, t:Thesis) {
  const plan=r.plan;
  const gap=r.ceiling===null?"":r.ask>r.ceiling+1e-8?`, need ${Math.ceil((r.ask-r.ceiling)*100-1e-8)}¢ better`:"";
  const failures=r.stresses.map(({label,result})=>!result?label+" unavailable":
    result.failures.length?label+" missed "+result.failures.join("/"):null).filter(Boolean);
  return [
    `${index?"Alternative":"Selected"} ${r.expiry} $${r.strike} ${t.side} at ${stamp(r.quoted)} bid/ask ${dollars(r.bid)}/${dollars(r.ask)}${r.wide?" wide":""}, IV ${(100*r.iv).toFixed(1)}%, ${r.lots} contracts, debit ${dollars(r.debit*r.lots)}, target/flat/wrong ${[r.atTarget,r.flat,r.atWrong].map(v=>signed(v*r.lots)).join("/")}, goal stock ${r.priceForGoal==null?"unreachable":dollars(r.priceForGoal)}. ${r.fits?"Fits":"Outside limits"}.`,
    `Displayed ask size ${r.askSize??"unknown"}${r.askSize!=null && r.askSize<r.lots?", below modeled qty":""}. Max entry for gain only ${limit(r.ceiling)}${gap}${r.ceiling!==null && r.ceiling<r.bid-1e-8?", below bid":""}.`,
    `All limits for 1 contract ${limit(plan.limit)} (${plan.binding.toLowerCase()}${plan.limit!==null && plan.limit<r.bid-1e-8?", below bid":""})${plan.forSize!==null?`, max ${dollars(plan.forSize)} for ${r.lots} contracts`:""}. Stress ${stressCount(r)}.`,
    !index && failures.length?failures.join(", ")+".":"",
  ].filter(Boolean).join(" ");
}

function cellText(r:Scenario,point:MapPoint) {
  const {name,price,minutes,entry,shift,spread}=point;
  const sim=r.simulate({entry,minutes,shift,spread})!;
  const atAsk=r.simulate({minutes,shift,spread})!;
  return [
    `Hypothetical cell for selected contract only. ${name} at ${levelPrice(name,price)} in ${minutes} min. Entry ${dollars(entry)}${entry<r.bid-1e-8?" below bid":""}, IV shift ${shift} pts, exit spread ${spread}×.`,
    `Net ${signed(sim.pnl(price))} each (${(100*sim.pnl(price)/sim.debit).toFixed(1)}%), ${sim.lots} contracts${sim.lots?", "+signed(sim.pnl(price)*sim.lots)+" total":", over budget"}. Same cell at quoted ask ${signed(atAsk.pnl(price))} each. Keep separate from the base thesis below.`,
  ].join(" ");
}

export function challenge(symbol:string,spot:number,at:number,t:Thesis,rows:Scenario[],lens:string,query?:string|MapPoint) {
  const {target,wrong}=levels(spot,t);
  const build=typeof query==="string";
  const lines=[
    build?`Build a ${symbol} scenario from my idea. Explain what could break it. My idea is “${query}”`:
      query?`Challenge this heatmap cell. Explain how much depends on entry, timing, volatility and exit spread. ${cellText(rows[0],query)}`:
      `Challenge my long ${symbol} ${t.side} idea. Review the selected strike, alternatives, waiting for a better entry and passing. Which assumption breaks first?`,
    `Snapshot only. Stock ${lensPrice(spot)} at ${stamp(at)}. ${build?"Current defaults":"Base thesis"} · ${t.side}, target ${dollars(target)}, wrong at ${dollars(wrong)} in ${t.minutes} min. Max debit ${dollars(t.budget)}, goal +${t.goal}%, wrong-price loss limit ${t.loss}%.`,
    lens,
    `Model uses zero carry, midpoint IV shifted ${t.ivShift} pts, entry at ask, exit less ${t.spread}× half spread, fee ${dollars(t.fee)} per side per contract. Entire debit at risk. No assumed fill or direction. Lens gives no custom target odds.`,
    ...(rows.length?["Whole-lot P/L at base horizon. Each stress independently checks gain, loss and budget. Counts are not probabilities.",...rows.map((r,i)=>contract(r,i,t))]:[]),
    build?"Translate my idea into inputs for a local preview. Use my stated numbers first. Label inferred levels. Ask if unclear. Lab will compare strikes after your reply.":"If suggesting revised inputs, include a local preview.",
    `For a preview use one plain bullet in this exact format, replacing placeholders with numbers and call with put if bearish. Use positive stock prices on opposite sides of spot. Keep my budget and goal unless I ask. No order or saved plan.\n- ${format(symbol)}`,
  ];
  const cell=query && typeof query!=="string"?query:null;
  const entry=cell?.entry??rows[0]?.ask;
  const sale=entry!=null && !build?salePrices(entry,t):null;
  if(sale){
    const note=`Selected ${cell?"cell":"contract"} at ${dollars(entry)} entry. Minimum whole-cent sale after fees ${dollars(sale.even)} to break even, ${dollars(sale.goal)} for +${t.goal}%.`;
    if(lines.join("\n").length+note.length+1<=4000)lines.splice(1,0,note);
  }
  return {symbol,context:lines.join("\n"),investigation:null};
}

type PreviewProps={
  lensLine:string;chains:ChainReply[];spot:number|null|undefined;now:number;inputs:Thesis;issue:string|null;
  apply:(next:Thesis,prices:Prices,row:Scenario)=>void;
};

function Preview({text,symbol,chains,spot,now,inputs,issue,apply,lensLine,offerDraft}:PreviewProps & {
  text:string;symbol:string;offerDraft:((text:string)=>void)|null;
}) {
  const proposal=readIdea(text,symbol);
  if (!proposal) return <div className="mt-2 text-xs text-muted-foreground">
    No complete {symbol} preview.
    <button type="button" className="ml-2 min-h-9 text-primary disabled:opacity-40" disabled={!offerDraft}
      onClick={()=>offerDraft?.(`Please turn the idea into one plain bullet for the calculator. Use numbers, call or put, and keep the ticker fixed.\n- ${format(symbol)}`)}>
      Draft a preview request</button>
  </div>;
  const {settings,prices}=proposal;
  if (issue || !spot) return <p role="status" className="mt-2 text-xs text-amber-300">Preview paused · {issue || "Waiting for a stock price."}</p>;
  const {draft,rows,invalidText}=evaluate(chains,spot,now,{...inputs,...settings},prices);
  const choices=rows.filter(r=>r.lots).slice(0,3);
  const earnings=chains[0]?.earnings?.date;
  return <section aria-label="Live Lab preview" className="mt-3 space-y-2 rounded-lg border border-primary/40 bg-background p-3 text-xs leading-5 tabular-nums">
    <div className="flex flex-wrap items-center justify-between gap-1">
      <b className="text-sm text-primary">Lab preview · {symbol} {lensPrice(spot)}</b><span>Long {draft.side} · {draft.minutes} min</span>
    </div>
    <div>Pin target <b>{dollars(prices.target)}</b> · Wrong <b>{dollars(prices.wrong)}</b><br/>
      <span className={draft.budget>inputs.budget?"text-amber-300":""}>Budget {dollars(draft.budget)}{draft.budget>inputs.budget?" (increased)":""}</span> · Gain +{draft.goal}% · Loss limit {draft.loss}%</div>
    <p className="text-muted-foreground">Current asks · IV shift {draft.ivShift} pts · Spread {draft.spread}× · {dollars(draft.fee)} per side. No order or tracking.</p>
    {earnings && choices.some(r=>r.expiry>=earnings) && <p className="text-amber-300">Earnings {earnings} · At least one expiry spans this date.</p>}
    {invalidText?<p role="alert" className="text-amber-300">{invalidText}</p>:!choices.length?
      <p className="text-amber-300">{rows.length?"No whole contract fits this budget.":"No fresh contracts can be priced."}</p>:
      <><p>{rows.filter(r=>r.fits).length} of {rows.length} fit · Up to three affordable strikes in Lab order</p>
      <button type="button" className="min-h-11 w-full rounded-md bg-primary px-2 font-medium text-primary-foreground disabled:opacity-40 sm:min-h-9"
        disabled={!offerDraft} onClick={()=>offerDraft?.(challenge(symbol,spot,chains[0].trade_at!,draft,choices,lensLine).context)}>
        Draft a challenge for these strikes</button>
      {choices.map(r=><div key={r.key} className="border-t pt-2">
        <div className="flex flex-wrap justify-between gap-1"><b>${r.strike} · {r.expiry}</b>
          <span className={r.fits?"text-emerald-400":"text-amber-300"}>{r.fits?"Fits":"Outside limits"}{r.wide?" · Wide":""}</span></div>
        <div>{r.lots} × ask {dollars(r.ask)} · Debit {dollars(r.lots*r.debit)}</div>
        <AskSize size={r.askSize} lots={r.lots}/>
        <div>Max entry {limit(r.plan.limit)} for 1 · {r.plan.binding}</div>
        <div>Target {signed(r.lots*r.atTarget)} · Wrong {signed(r.lots*r.atWrong)} · Stress {stressCount(r)}</div>
        <button type="button" className="mt-1 min-h-11 w-full rounded-md border font-medium text-primary hover:bg-secondary sm:min-h-9"
          onClick={()=>apply(draft,prices,r)}>Apply inputs · ${r.strike} {draft.side} · {r.expiry.slice(5)}</button>
      </div>)}</>}
  </section>;
}

// The editable question stays frozen. Only the separate local preview follows new quotes.
export default function Challenge({link,close,...props}:PreviewProps & {link:PanelLink;close:()=>void}) {
  const dialog=useRef<HTMLDialogElement>(null);
  useEffect(()=>{
    const box=dialog.current!;
    box.showModal();
    return ()=>box.close();
  },[]);
  return <dialog ref={dialog} onCancel={close} aria-label={"Copilot for "+link.symbol}
    className="fixed inset-y-0 left-auto right-0 m-0 h-dvh max-h-dvh w-full max-w-full overflow-y-auto bg-card p-0 text-foreground backdrop:bg-black/50 sm:w-[30rem] sm:border-l">
    <CopilotPanel link={link} variant="panel" onClose={close}
      replyPreview={(text,offerDraft)=><Preview {...{text,offerDraft}} symbol={link.symbol} {...props}/>}/>
  </dialog>;
}
