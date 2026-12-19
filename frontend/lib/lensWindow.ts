// Reference levels belong to a fixed one-hour SIP forecast. A newer trade
// only describes where price is now. Never reset the clock or reuse its odds.
const exact=(n:number)=>Math.round(n*1e8)/1e8;
export const lensPrice=(n:number)=>"$"+n.toFixed(8).replace(/(\.\d\d\d*?)0+$/,"$1");
export function lensLevels(base:number) {
  return {lower:exact(base*.995),upper:exact(base*1.005)};
}

type Snapshot={state:string;now:string;session?:string};
export function lensWindow(data:Snapshot,k:number,now:number) {
  if(data.state!=="active" || ![3,6,12].includes(k) || !data.session || typeof data.now!=="string" ||
    data.session!==data.now.slice(0,10) || !/-0[45]:00$/.test(data.now))return null;
  const checked=Date.parse(data.now)/1000;
  const start=Date.parse(data.session+"T09:30:00"+data.now.slice(-6))/1000+k*300;
  const end=start+3600;
  if(![checked,now,start].every(Number.isFinite) || checked<start || checked>=end ||
    now<checked-3 || now>checked+60 || now<start || now>=end)return null;
  return {start,end,left:Math.ceil((end-now)/60)};
}

export function lensDistance(base:number,start:number,price:number,trade:number|null|undefined,now:number) {
  if(trade==null || ![base,start,price,trade,now].every(Number.isFinite) || base<=0 || price<=0 ||
    now<start || now>=start+3600 || trade<start || trade>=start+3600 || now<trade-2 || now-trade>45)return null;
  const {lower,upper}=lensLevels(base);
  if(upper<=lower)return null;
  const fromLow=exact(price-lower), fromHigh=exact(upper-price);
  const position=Math.max(0,Math.min(100,100*(price-lower)/(upper-lower)));
  const gap=(value:number,side:string)=>value===0?"At "+side:
    value>0?lensPrice(value)+" to "+side:lensPrice(-value)+" past "+side;
  const delta=exact(price-base);
  const change=(delta>0?"+":delta<0?"−":"")+lensPrice(Math.abs(delta));
  return {position,change,lowerGap:gap(fromLow,"lower"),upperGap:gap(fromHigh,"upper"),trade};
}
