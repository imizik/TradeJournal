import type { ChainReply, ChainSide } from "@/components/copilot/DeskChain";

export type Thesis = {
  side: ChainSide; minutes: number; target: number; adverse: number; budget: number;
  goal: number; loss: number; ivShift: number; spread: number; fee: number;
};
export const defaults: Thesis = {side:"call", minutes:15, target:0.75, adverse:0.35, budget:1000,
  goal:20, loss:25, ivShift:0, spread:1, fee:0.40};
const year = 365 * 86400;
const hourET = new Intl.DateTimeFormat("en-US", {timeZone:"America/New_York",hour:"2-digit",hourCycle:"h23"});

// Intraday exits only. Use the actual session end today and 4pm Eastern for future expiries.
export function expirationAt(date: string, close: number) {
  if (new Date(close * 1000).toISOString().slice(0,10) === date) return close;
  const utc = Date.parse(date+"T20:00:00Z");
  return utc/1000 + (16 - Number(hourET.format(utc))) * 3600;
}

export function levels(s: number, t: Thesis) {
  const direction = t.side === "call" ? 1 : -1;
  return {target:s*(1+direction*t.target/100), wrong:s*(1-direction*t.adverse/100)};
}

// Normal CDF. Integrate the density with the positive-term expansion of
// (Phi(x) - 1/2) / phi(x). Stop when adding another term cannot change the sum.
// A short polynomial approximation can flip a price right at a cent boundary.
function normal(x: number) {
  if (x>=8) return 1;
  if (x<=-8) return 0;
  let sum=x, term=x;
  for (let n=3;n<=255;n+=2) {
    term*=x*x/n;
    const next=sum+term;
    if (next===sum) break;
    sum=next;
  }
  return Math.min(1,Math.max(0,.5+Math.exp(-x*x/2)*sum/Math.sqrt(2*Math.PI)));
}

export function premium(spot: number, strike: number, years: number, iv: number, side: ChainSide) {
  const sign = side === "call" ? 1 : -1;
  const intrinsic = Math.max(0, sign*(spot-strike));
  if (years <= 0 || iv <= 0 || spot <= 0) return intrinsic;
  const width = iv*Math.sqrt(years), d1 = Math.log(spot/strike)/width + width/2;
  return Math.max(intrinsic, sign*(spot*normal(sign*d1)-strike*normal(sign*(d1-width))));
}

// Invert an increasing function only inside a bracket. Never report the bound as a solution.
function solve(lo: number, hi: number, fn: (x: number)=>number, value: number) {
  if (fn(lo)>value || fn(hi)<value) return null;
  for (let i=0;i<48;i++) {
    const mid = (hi+lo)/2;
    if (fn(mid)<value) lo=mid;
    else hi=mid;
  }
  return (lo+hi)/2;
}

// Search stock cents directly. A put's target can lie well above the strike
// or above spot after a volatility shift. Bound it with the modeled proceeds.
function stockForGoal(spot:number, strike:number, side:ChainSide, pnl:(price:number)=>number, goal:number) {
  const call=side==="call";
  const clears=(cents:number)=>pnl(cents/100)>=goal-1e-9;
  if (!call && !clears(0)) return null; // even the maximum put payoff falls short
  let lo=0, hi=Math.max(1,Math.ceil(Math.max(spot,strike)*100));
  // For calls find a passing price. For puts find a failing one.
  while (Number.isSafeInteger(hi) && clears(hi)!==call) hi*=2;
  if (!Number.isSafeInteger(hi)) return null;
  while (hi-lo>1) {
    const mid=lo+Math.floor((hi-lo)/2);
    if (clears(mid)===call) hi=mid;
    else lo=mid;
  }
  return (call?hi:lo)/100;
}

export const recent = (stamp:number|null|undefined, now:number, seconds=45) =>
  stamp != null && Number.isFinite(stamp) && stamp<=now+3 && stamp>=now-seconds;

export function quoteIssue(data:ChainReply, symbol:string, expiry:string|null, now:number) {
  if (data.symbol!==symbol) return "Waiting for this ticker.";
  if (data.simulated) return "Simulated chain. Live comparison unavailable.";
  if (data.state!=="ok" || !data.expiration) return data.message || "No chain available.";
  if (expiry && data.expiration!==expiry) return "Expiry unavailable. Choose a listed date.";
  if (data.session!=="open" || !data.close_at || now>=data.close_at) return "Market closed. Live comparison resumes in the regular session.";
  if (data.stale || data.message || !recent(data.fetched_at,now)) return data.message || "Stale chain. Waiting for fresh prices.";
  if (data.spot_issue || data.spot==null || !Number.isFinite(data.spot) || data.spot<=0 || !recent(data.spot_at,now) || !recent(data.trade_at,now))
    return "No recent stock trade. Waiting for a fresh print.";
  if (!["stock","etf"].includes(data.spot_type??"") || data.root!==symbol || !/^[A-Z]+$/.test(symbol)) return "Only standard, unadjusted equity and ETF contracts are supported.";
  return null;
}

// Net per contract. A penny of quoted premium costs one dollar on a standard contract.
export function maxEntry(proceeds:number, goal:number, fee:number) {
  const cents=Math.floor(proceeds/(1+goal/100)-fee+1e-9);
  return cents>0?cents/100:null;
}

// A loss limit of L% requires at least (1-L/100) of the debit back at the
// wrong price. A 100% limit imposes no constraint, even with zero proceeds.
function entryPlan(gain:number|null, wrongProceeds:number, t:Thesis, lots:number) {
  const caps:[string,number|null][]=[
    ["Gain goal",gain],
    ["Budget",maxEntry(t.budget,0,t.fee)],
  ];
  if (t.loss<100) caps.push(["Loss limit",maxEntry(wrongProceeds,-t.loss,t.fee)]);
  const limit=Math.min(...caps.map(([,v])=>v??0)) || null;
  const binding=caps.filter(([,v])=>v===limit).map(([name])=>name).join(" + ");
  const sizeCap=lots>1?maxEntry(t.budget/lots,0,t.fee):null;
  return {limit,binding,forSize:sizeCap!==null && limit!==null && sizeCap<limit?sizeCap:null};
}

function position(entry:number, t:Thesis) {
  const debit=entry*100+t.fee;
  return {debit,lots:Math.floor((t.budget+1e-8)/debit)};
}

// Net return on the entry debit. A cent of sale premium is a dollar
// per standard contract. The exit fee comes out of the sale, not the debit.
export function salePrices(entry:number, {fee,goal,loss}:Pick<Thesis,"fee"|"goal"|"loss">) {
  if (![entry,fee,goal,loss].every(Number.isFinite) || entry<=0 || fee<0 || goal<=0 || loss<0 || loss>100)
    return null;
  const debit=entry*100+fee;
  function minimum(percent:number) {
    const due=debit*((100+percent)/100)+fee;
    // Keep exact cents stable across the floating-point multiply and add.
    return Math.ceil(due-4*Number.EPSILON*due);
  }
  const protect=loss===100?0:minimum(-loss), even=minimum(0), gain=minimum(goal);
  if(![protect,even,gain].every(Number.isSafeInteger) || even<=0 || gain<even || protect>even)return null;
  return {loss:protect?protect/100:null,even:even/100,goal:gain/100};
}

type QuotePair={bid:number;ask:number};

// Per contract from the two recorded markets. Match the journal's floor
// on net proceeds, even if closing fees would exceed the amount received.
export function quoteBreakdown(entry:QuotePair,exit:QuotePair,fee:number) {
  if(!Number.isFinite(fee) || fee<0 || ![entry,exit].every(q=>
    Number.isFinite(q.bid) && Number.isFinite(q.ask) && q.bid>0 && q.ask>=q.bid))return null;
  const midpoint=50*((exit.bid-entry.bid)+(exit.ask-entry.ask));
  const cost=50*((entry.ask-entry.bid)+(exit.ask-exit.bid))+fee+Math.min(exit.bid*100,fee);
  const net=midpoint-cost;
  const clean=(n:number)=>Math.abs(n)<1e-8?0:n;
  return [midpoint,cost,net].every(Number.isFinite)?{midpoint:clean(midpoint),cost,net:clean(net)}:null;
}

export function modelRow(chain:ChainReply, row:ChainReply["rows"][number], spot:number, t:Thesis, now:number) {
  const option=row[t.side], k=row.strike, expiry=chain.expiration;
  if (!expiry || !chain.close_at || !option || option.state!=="ok" || option.reported_multiplier!==100 ||
      option.multiplier!==100 || !recent(option.quoted_at,now,90) || !(k>0) || !(spot>0) ||
      !Object.values(t).every(v=>typeof v==="string" || Number.isFinite(v)) ||
      t.minutes<=0 || now+t.minutes*60>chain.close_at || t.fee<0 || t.spread<1 || t.budget<=0) return null;
  const {bid,ask}=option;
  if (bid==null || ask==null || !(bid>0 && ask>=bid) || !Number.isFinite(ask)) return null;
  const seconds=expirationAt(expiry,chain.close_at)-now;
  const years=seconds/year;
  const remaining=Math.min(seconds,chain.close_at-now);
  const left=(seconds-t.minutes*60)/year;
  const mid=(bid+ask)/2, half=(ask-bid)/2;
  const mark=(s:number,vol:number,time=left)=>premium(s,k,time,vol,t.side);
  // An exact intrinsic midpoint can differ by a few floating-point bits.
  // A zero time premium cannot identify IV.
  if (!Number.isFinite(left) || left<0 || mid<=mark(spot,0)+1e-9 || mid>=(t.side==="call"?spot:k)-1e-9) return null;
  const iv=solve(0,6,v=>mark(spot,v,years),mid);
  if (iv===null || iv+t.ivShift/100<=0) return null;
  const shifted=iv+t.ivShift/100;
  const {debit,lots}=position(ask,t);
  // If the estimated bid vanishes, assume a total loss rather than a negative liquidation value.
  const proceeds=(price:number,minutes:number,vol:number,spread:number)=>
    Math.max(0,(mark(price,vol,(seconds-minutes*60)/year)-half*spread)*100-t.fee);
  const pnl=(price:number)=>proceeds(price,t.minutes,shifted,t.spread)-debit;
  const {target,wrong}=levels(spot,t);
  const atTarget=pnl(target), flat=pnl(spot), atWrong=pnl(wrong);
  const decay=(mark(spot,iv)-mid)*100;
  const vol=(mark(spot,shifted)-mark(spot,iv))*100;
  const friction=flat-decay-vol;
  const needed=t.goal/100*debit;
  const priceForGoal=stockForGoal(spot,k,t.side,pnl,needed);
  const breakEven=stockForGoal(spot,k,t.side,pnl,0);
  // Entry assumptions change dollars and whole lots, never the IV fitted to the live midpoint.
  function simulate({entry=ask!,minutes=t.minutes,shift=t.ivShift,spread=t.spread}={}) {
    const vol=iv!+shift/100;
    if (!(minutes>0 && minutes*60<=remaining && vol>0 && entry>0 && spread>=1) ||
        ![minutes,vol,entry,spread].every(Number.isFinite)) return null;
    const size=position(entry,t);
    return {...size,pnl:(price:number)=>proceeds(price,minutes,vol,spread)-size.debit};
  }
  function stress(label:string, overrides:Parameters<typeof simulate>[0], price=target) {
    const sim=simulate(overrides);
    if (!sim) return {label,result:null};
    const gain=sim.pnl(price)/sim.debit*100, adverse=sim.pnl(wrong)/sim.debit*100;
    const failures=[];
    if (!sim.lots) failures.push("Budget");
    if (gain<t.goal-1e-9) failures.push("Gain");
    if (adverse < -t.loss-1e-9) failures.push("Loss");
    return {label,result:{gain,adverse,lots:sim.lots,failures}};
  }
  const stresses=[
    stress("15 min later",{minutes:t.minutes+15}),
    stress("70% of move",{},spot+(target-spot)*.7),
    stress("IV −5 pts",{shift:t.ivShift-5}),
    stress("2× exit spread",{spread:t.spread*2}),
    stress("Entry +3¢",{entry:ask+.03}),
  ];
  const ceiling=maxEntry(atTarget+debit,t.goal,t.fee);
  const askSize=option.ask_size!=null && Number.isSafeInteger(option.ask_size) && option.ask_size>=0?option.ask_size:null;
  return {key:option.symbol, expiry, strike:k, bid, ask, askSize, quoted:option.quoted_at!, wide:option.wide,
    iv, debit, lots, priceForGoal, breakEven, atTarget, flat, atWrong, decay, vol, friction, pnl,simulate,
    ceiling,plan:entryPlan(ceiling,atWrong+debit,t,lots),stresses,
    passed:stresses.filter(s=>s.result?.failures.length===0).length,
    missing:stresses.filter(s=>!s.result).length,
    fits:lots>0 && atTarget>=needed && atWrong>=-t.loss/100*debit};
}
export type Scenario = NonNullable<ReturnType<typeof modelRow>>;
