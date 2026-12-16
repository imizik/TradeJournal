import type { ChainReply } from "@/components/copilot/DeskChain";
import { modelRow, type Scenario, type Thesis } from "@/lib/contractLab";

export type Prices={target:number;wrong:number};
export type Input=Exclude<keyof Thesis,"side">;
export const fields: Record<Input,[string,number,number,number]>={
  target:["Target move %",0.01,30,0.01],adverse:["Wrong move %",0.01,30,0.01],
  minutes:["Minutes",1,390,1],budget:["Max debit $",1,1000000,1],
  goal:["Gain goal %",0.1,1000,0.1],loss:["Loss limit %",0,100,0.1],
  ivShift:["IV change · pts",-100,100,1],spread:["Exit spread ×",1,10,0.5],fee:["Fee $ / side",0,20,0.01],
};

// A preview and the workbench share the same levels, session limits, quote filters and ranking.
export function evaluate(chains:ChainReply[],spot:number|null|undefined,now:number,inputs:Thesis,prices:Prices|null) {
  const sign=inputs.side==="call"?1:-1;
  const draft=prices && spot?{...inputs,target:sign*100*(prices.target/spot-1),adverse:sign*100*(1-prices.wrong/spot)}:inputs;
  const invalid=(Object.keys(fields) as Input[]).find(key=>{
    const [,lo,hi]=fields[key], v=draft[key];
    return !Number.isFinite(v)||v<lo||v>hi||(key==="minutes"&&!Number.isInteger(v));
  });
  const invalidText=prices && invalid && (invalid==="target"||invalid==="adverse")?
    "Set fixed levels on opposite sides of the current stock price in the chosen direction (0.01–30% away).":invalid?`${fields[invalid][0]} must be between ${fields[invalid][1]} and ${fields[invalid][2]}${invalid==="minutes"?" in whole minutes":""}.`
    :chains[0]?.close_at && now+draft.minutes*60>chains[0].close_at?"Choose a shorter horizon within today’s regular session.":null;

  const rows:Scenario[]=[];
  if (spot && !invalidText) for(const chain of chains) for(const row of chain.rows) {
    const modeled=modelRow(chain,row,spot,draft,now);
    if(modeled) rows.push(modeled);
  }
  // Least modeled downside per equal debit among qualifying contracts. No expected-return ranking.
  rows.sort((x,y)=>Number(y.fits)-Number(x.fits)||Number(y.lots>0)-Number(x.lots>0)||
    (x.fits?y.atWrong/y.debit-x.atWrong/x.debit:Math.abs(x.strike-spot!)-Math.abs(y.strike-spot!))||
    x.expiry.localeCompare(y.expiry)||x.strike-y.strike);
  return {draft,invalidText,rows};
}

// Untrusted prose can only propose five numbers for the open ticker. Never take an
// order, contract ID, price quote, return, fee or loss limit from the reply.
export function readIdea(text:string, symbol:string) {
  const lines=text.split(/\r?\n/).map(l=>l.trim().replace(/^[-*•]\s+/,"").replace(/\s+/g," "))
    .filter(l=>/^LAB\s/i.test(l));
  if (lines.length!==1) return null;
  const m=/^LAB ([A-Z]{1,6}) (call|put) target \$?(\d+(?:\.\d{1,2})?) wrong \$?(\d+(?:\.\d{1,2})?) minutes (\d+) budget \$?(\d+(?:\.\d{1,2})?) goal (\d+(?:\.\d+)?)%?\.?$/i.exec(lines[0]);
  if (!m || m[1].toUpperCase()!==symbol) return null;
  const side=m[2].toLowerCase()==="call"?"call" as const:"put" as const;
  const prices={target:Number(m[3]),wrong:Number(m[4])};
  const settings={side,minutes:Number(m[5]),budget:Number(m[6]),goal:Number(m[7])};
  if (![prices.target,prices.wrong,settings.minutes,settings.budget,settings.goal].every(n=>Number.isFinite(n) && n>0)) return null;
  return {prices,settings};
}
