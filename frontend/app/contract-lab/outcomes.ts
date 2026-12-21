import type { RecordView } from "./Decisions";

export function affordable(r:RecordView,ask:number) {
  return Math.floor((r.budget+1e-8)/(ask*100+r.fee));
}

// Assess the original price and displayed quantity without changing the quote-only comparison.
export function entryCheck(r:RecordView,index:number,minutes:number) {
  const leg=r.legs[index], cap=leg.max_entry_cents;
  const entry=r.marks[1]?.quotes?.[index];
  const exit=minutes>1?r.marks[minutes]?.quotes?.[index]:null;
  const lots=entry?affordable(r,entry.ask):null;
  const over=entry && cap!=null && entry.ask*100>cap+1e-8;
  const askShort=lots!=null && entry?.ask_size!=null && entry.ask_size<lots;
  const bidShort=lots!=null && exit?.bid_size!=null && exit.bid_size<lots;
  const thin=askShort?(bidShort?"Both sides":"Entry"):bidShort?"Exit":null;
  return {entry,exit,lots,over,thin,cap,unknown:entry?.ask_size==null || exit?.bid_size==null};
}

// Quote comparison only. A missing or unaffordable entry is never a zero return.
export function delayedResult(r:RecordView,index:number,minutes:number,worse=0){
  const entry=r.marks[1]?.quotes?.[index], exit=r.marks[minutes]?.quotes?.[index];
  if(!entry || !exit || minutes<=1 || !(entry.ask>0) || !(exit.bid>0))return null;
  const ask=entry.ask+worse;
  const debit=ask*100+r.fee;
  const lots=affordable(r,ask);
  const profit=Math.max(0,(exit.bid-worse)*100-r.fee)-debit;
  if(!Number.isFinite(profit)||!(debit>0)||!Number.isFinite(lots)||lots<1)return null;
  return {per100:profit*100/debit,total:profit*lots,lots};
}

const dayET=new Intl.DateTimeFormat("en-US",{timeZone:"America/New_York",year:"numeric",month:"2-digit",day:"2-digit"});

export type Comparison="switch"|"pass"|"alternative";

// Use one pair per save at the planned time. The alternative comparison also
// includes unchosen alternatives and overlaps switches. Never add the groups.
export function comparePicks(rows:RecordView[], comparison:Comparison) {
  const pass=comparison==="pass";
  const sample=rows.filter(r=>r.intent &&
    (comparison==="alternative"?r.intent.match==="alternative":r.choice===comparison));
  const dates=new Set<string>();
  let priced=0, pending=0, overBudget=0, higher=0, lower=0;
  let over=0,thin=0,unknown=0,original=0,other=0;
  let stressN=0, paired=0, stressed=0;
  for(const r of sample) {
    const checks=(pass?[0]:[0,1]).map(i=>entryCheck(r,i,r.minutes));
    if(checks.some(c=>c.lots===0)){overBudget++;continue;}
    if(r.marks[1]?.state==="pending" || (checks.every(c=>c.entry) && r.marks[r.minutes]?.state==="pending")){
      pending++;continue;
    }
    const first=delayedResult(r,0,r.minutes);
    const next=pass?{total:0}:delayedResult(r,1,r.minutes);
    if(!first || !next)continue;
    priced++;
    dates.add(dayET.format(new Date(r.saved*1000)));
    original+=first.total;
    other+=next.total;
    const change=next.total-first.total;
    if(change>1e-8)higher++;
    if(change< -1e-8)lower++;
    if(checks.some(c=>c.over))over++;
    if(checks.some(c=>c.thin))thin++;
    if(checks.some(c=>c.cap==null || c.unknown))unknown++;
    // Match the normal and stressed differences on exactly the same picks.
    // Re-size each leg at its more expensive entry. Never turn a lost pair into cash.
    const a=delayedResult(r,0,r.minutes,.03);
    const b=pass?{total:0}:delayedResult(r,1,r.minutes,.03);
    if(a && b){
      stressN++;
      paired+=change;
      stressed+=b.total-a.total;
    }
  }
  const avg=(n:number,count=priced)=>count===0?null:Math.abs(n/count)<1e-8?0:n/count;
  return {count:sample.length,priced,pending,overBudget,missing:sample.length-priced-pending-overBudget,
    days:dates.size,higher,lower,same:priced-higher-lower,over,thin,unknown,
    original:avg(original),other:avg(other),change:avg(other-original),
    stressN,paired:avg(paired,stressN),stressed:avg(stressed,stressN)};
}
