import { delayedCheck } from "../app/contract-lab/PlanCheck";
import { evaluate, readIdea } from "../app/contract-lab/ideas";
import { expect, test, type Page } from "@playwright/test";
import { pageSeconds } from "./desk-fixtures";
import type { ChainReply } from "../components/copilot/DeskChain";
import type { RecordView } from "../app/contract-lab/Decisions";
import { comparePicks, delayedResult } from "../app/contract-lab/outcomes";
import { defaults, expirationAt, levels, maxEntry, modelRow, premium, quoteBreakdown, quoteIssue, salePrices } from "../lib/contractLab";

const at=Date.parse("2026-12-14T15:17:00Z")/1000;
const close=Date.parse("2026-12-14T21:00:00Z")/1000;
const expiries=["2026-12-18","2026-12-24"];

function chain(expiration:string,stamp=at) {
  const rows=[95,97.5,100,102.5,105].map(strike=>{
    function cell(side:"call"|"put") {
      const mid=Number(premium(100,strike,(expirationAt(expiration,close)-stamp)/31536000,0.46,side).toFixed(2));
      return {symbol:expiration+side+strike,bid:mid-0.03,ask:mid+0.03,state:"ok",multiplier:100,reported_multiplier:100,
        quoted_at:stamp-4,wide:false,bid_size:70,ask_size:strike===100?2:strike===105?0:null};
    }
    return {strike,call:cell("call"),put:cell("put")};
  });
  return {symbol:"NVDA",root:"NVDA",spot_type:"stock",state:"ok",spot:100,spot_at:stamp,trade_at:stamp-1,session:"open",
    fetched_at:stamp,close_at:close,poll_seconds:15,expiries:expiries.map(date=>({date})),expiration,rows} as ChainReply;
}

test("premium, IV inversion, expiry clock, debit sizing, stress, inverse goal and refusal boundaries",()=>{
  expect(premium(100,100,1,0.2,"call")).toBeCloseTo(7.96557,4);
  expect(premium(105,100,0,0.2,"put")).toBe(0);
  expect(expirationAt("2026-12-14",close-10800)).toBe(close-10800);
  expect(expirationAt("2027-03-19",close)).toBe(Date.parse("2027-03-19T20:00:00Z")/1000);
  const c=chain(expiries[0]), row=c.rows[2];
  for(const side of ["call","put"] as const){
    const t={...defaults,side};
    const r=modelRow(c,row,100,t,at)!;
    expect(r.iv).toBeCloseTo(0.46,2);
    expect(r.pnl(r.priceForGoal!)).toBeGreaterThanOrEqual(0.2*r.debit);
    expect(r.pnl(r.priceForGoal!+(side==="call"?-0.01:0.01))).toBeLessThan(0.2*r.debit);
    expect(r.atTarget).toBeGreaterThan(r.flat);
    expect(r.flat).toBeGreaterThan(r.atWrong);
    expect(r.friction).toBeCloseTo(-6.80,4);
    expect(r.debit*r.lots).toBeLessThanOrEqual(t.budget);
    expect(modelRow(c,row,100,{...t,budget:r.debit-0.01},at)!.lots).toBe(0);
    expect(modelRow(c,row,100,{...t,budget:r.debit},at)!.lots).toBe(1);
    const stress=modelRow(c,row,100,{...t,spread:2,ivShift:-5},at)!;
    expect(stress.flat).toBeLessThan(r.flat);
    expect(stress.vol+stress.decay+stress.friction).toBeCloseTo(stress.flat,6);
    expect(stress.pnl(side==="put"?10000:0)).toBe(-r.debit);
  }
  expect(modelRow(c,row,100,defaults,close-60)).toBeNull();
  expect(modelRow(c,row,100,defaults,at+91)).toBeNull();
  for (const change of [{reported_multiplier:null},{reported_multiplier:10},{bid:0},{bid:999},{quoted_at:null}])
    expect(modelRow(c,{...row,call:{...row.call!,...change}},100,defaults,at)).toBeNull();
  for(const change of [{symbol:"AMD"},{root:"NVDA1"},{spot_type:"index"},{simulated:true},{trade_at:at-90},{session:"closed" as const},{stale:true}])
    expect(quoteIssue({...c,...change},"NVDA",null,at)).toBeTruthy();
  expect(quoteIssue(c,"NVDA",expiries[1],at)).toBeTruthy();
});

test("the stock goal is the last passing penny even for cheap puts, shifted IV and exact intrinsic exits",()=>{
  const c=chain(expiries[0]);
  function put(spot:number,strike:number,bid:number,ask:number,ivShift=0,goal=20) {
    return modelRow(c,{...c.rows[0],strike,put:{...c.rows[0].put!,bid,ask}},spot,
      {...defaults,side:"put",ivShift,goal},at)!;
  }
  for(const [r,level,rate] of [[put(250,225,.02,.05),246.48,20],[put(250,240,.02,.05,100,1),329.68,1]] as const){
    expect(r.priceForGoal).toBe(level);
    expect(r.pnl(level)).toBeGreaterThanOrEqual(r.debit*rate/100);
    expect(r.pnl(level+.01)).toBeLessThan(r.debit*rate/100);
  }
  const impossible=put(50,100,50,51,0,100);
  expect(impossible.pnl(0)).toBeLessThan(impossible.debit);
  expect(impossible.priceForGoal).toBeNull();
  const stamp=close-15*60, sameDay=chain("2026-12-14",stamp);
  for(const side of ["call","put"] as const) {
    const row=sameDay.rows[2];
    const r=modelRow(sameDay,{...row,[side]:{...row[side]!,bid:.49,ask:.51}},100,
      {...defaults,side,fee:0,goal:100},stamp)!;
    expect(r.priceForGoal).toBe(side==="call"?101.03:98.97);
    expect(r.pnl(r.priceForGoal!)).toBeCloseTo(r.debit,8);
  }
});

test("IV precision preserves the cent boundary and refuses an exactly intrinsic midpoint",()=>{
  expect(premium(100,100,1,.2,"call")).toBeCloseTo(7.965567455405804,10);
  const c=chain(expiries[0]);
  const intrinsic={...c.rows[0],strike:1.6,call:{...c.rows[0].call!,bid:.39,ask:.41}};
  expect(modelRow(c,intrinsic,2,defaults,at)).toBeNull();
  const now=Date.parse("2026-03-12T14:15:00Z")/1000;
  const chain8={...c,expiration:"2026-03-20",close_at:Date.parse("2026-03-12T20:00:00Z")/1000};
  const row={...c.rows[0],strike:405,call:{...c.rows[0].call!,bid:6.70,ask:6.83,quoted_at:now}};
  const r=modelRow(chain8,row,404.4,defaults,now)!;
  expect(r.iv).toBeCloseTo(.29110384836,9);
  expect(r.plan.limit).toBe(6.91);
  const target=levels(404.4,defaults).target;
  const last=r.simulate({entry:6.91})!, next=r.simulate({entry:6.92})!;
  expect(last.pnl(target)).toBeGreaterThanOrEqual(.2*last.debit);
  expect(next.pnl(target)).toBeLessThan(.2*next.debit);
});

async function setup(page:Page,path="/contract-lab?symbol=NVDA",checkpoint=100){
  await page.clock.install({time:new Date(at*1000)});
  let failed=false, sent=0, polls=0;
  await page.route("**/copilot/status",r=>r.fulfill({json:{enabled:true,backend:"fake",evidence:"fixture",model:"fake",
    tools:[],capabilities:{},limits:{max_rounds:4,max_tool_calls:8,tool_timeout_s:10,turn_timeout_s:120,turn_budget_usd:0.25}}}));
  await page.route("**/copilot/investigations?*",r=>r.fulfill({json:{investigations:[]}}));
  await page.route("**/copilot/chat",r=>{sent++;return r.abort();});
  await page.route("**/market-context/lens",r=>r.fulfill({json:{state:"active",now:"2026-12-14T10:17:00-05:00",session:"2026-12-14",
    delayed:true,panels:{6:{NVDA:{move:.63,both:.14}}},bars:{NVDA:Array(6).fill([100,checkpoint+1,99,checkpoint,5000])}}}));
  await page.route("**/copilot/chain?*",async r=>{
    const url=new URL(r.request().url());
    polls++;
    const stamp=Math.floor(await pageSeconds(page));
    if(failed) return r.fulfill({status:503,json:{detail:"Price feed interrupted"}});
    return r.fulfill({json:chain(url.searchParams.get("expiration")||expiries[0],stamp)});
  });
  await page.goto(path);
  return {fail:()=>{failed=true;},sent:()=>sent,polls:()=>polls};
}

test("a reachable put goal agrees across detail, strike table and unsent Copilot draft",async({page},info)=>{
  const lab=await setup(page,"/contract-lab?symbol=NVDA&side=put");
  const c=chain(expiries[0]), row=c.rows[2];
  const put={...row.put!,symbol:"NVDA261218P00225000",bid:.02,ask:.05,wide:true};
  await page.route("**/copilot/chain?*",r=>r.fulfill({json:{...c,spot:250,expiries:c.expiries.slice(0,1),
    rows:[{...row,strike:225,call:null,put}]}}));
  await page.reload();
  await expect(page.getByText(/NVDA needs ≤ \$246\.48/)).toBeVisible();
  await expect(page.getByRole("row").filter({hasText:"$225 · 12-18"})).toContainText("$246.48");
  await page.screenshot({path:info.outputPath("reachable-put.png")});
  await page.getByRole("button",{name:"Challenge with Copilot"}).click();
  await expect(page.getByRole("dialog").getByLabel("Message",{exact:true})).toHaveValue(/goal stock \$246\.48/);
  expect(lab.sent()).toBe(0);
});

test("the Lens clock and exact levels reach the heatmap and editable challenge",async({page},info)=>{
  const lab=await setup(page,undefined,105);
  const context=page.getByRole("region",{name:"Market data"});
  await expect(context).toContainText("43 min left");
  await expect(context).toContainText("$104.475 / $105.525");
  await expect(context).toContainText("$4.475 past lower");
  await page.screenshot({path:info.outputPath("lab-reference.png")});
  await page.getByRole("button",{name:/Lens \+ \$105\.525 in 15 min/}).click();
  await page.getByRole("button",{name:"Ask about this cell"}).click();
  const message=page.getByRole("dialog").getByLabel("Message",{exact:true});
  await expect(message).toHaveValue(/Lens \+ at \$105\.525 in 15 min/);
  await expect(message).toHaveValue(/43 min left. Original hour/);
  expect((await message.inputValue()).length).toBeLessThan(4000);
  await page.keyboard.press("Escape");
  lab.fail();
  await page.clock.fastForward(16000);
  await expect(context).toContainText("Price feed interrupted");
  await expect(context).not.toContainText("past lower");
  expect(lab.sent()).toBe(0);
});

test("sale thresholds clear the chosen net return and a penny less fails",()=>{
  expect(salePrices(2.01,defaults)).toEqual({loss:1.52,even:2.02,goal:2.43});
  expect(salePrices(1.95,defaults)).toEqual({loss:1.47,even:1.96,goal:2.35});
  expect(salePrices(1.05,{fee:0,goal:20,loss:0})).toEqual({loss:1.05,even:1.05,goal:1.26});
  expect(salePrices(.01,{fee:0,goal:.1,loss:100})).toEqual({loss:null,even:.01,goal:.02});
  for(const entry of [.01,.09,.70,2.03,41.5,340.25]){
    for(const fee of [0,.4,.5,.65,20])for(const pct of [0.1,15,25,99.9,100]){
      const s=salePrices(entry,{fee,goal:pct,loss:pct})!;
      const debit=entry*100+fee;
      for(const [price,rate] of [[s.goal,pct],[s.even,0],[s.loss,-pct]] as const){
        if(price===null){expect(rate).toBe(-100);continue;}
        const net=(v:number)=>Math.max(0,100*v-fee)-debit;
        expect(net(price)).toBeGreaterThanOrEqual(rate*debit/100-1e-8);
        expect(net(price-.01)).toBeLessThan(rate*debit/100-1e-8);
      }
    }
  }
  expect(salePrices(0,defaults)).toBeNull();
  expect(salePrices(Infinity,defaults)).toBeNull();
  for(const invalid of [{goal:NaN},{loss:101},{loss:-1},{fee:-1}])
    expect(salePrices(2,{...defaults,...invalid})).toBeNull();
});

test("a rising option midpoint can lose at the bid and the history costs reconcile",()=>{
  const q={bid:1.90,ask:2.10},next={bid:2,ask:2.2};
  const parts=quoteBreakdown(q,next,.4)!;
  expect(parts.midpoint).toBeCloseTo(10);
  expect(parts.cost).toBeCloseTo(20.8);
  expect(parts.net).toBeCloseTo(-10.8);
  expect(quoteBreakdown(q,{bid:2,ask:1.99},.4)).toBeNull();
  expect(quoteBreakdown(q,{bid:2,ask:NaN},.4)).toBeNull();
  expect(quoteBreakdown({...q,bid:0},next,.4)).toBeNull();
  expect(quoteBreakdown(q,next,-1)).toBeNull();
  for(const fee of [0,.40,2,20]){
    for(const bid of [.01,.10,2,3.18])for(const ask of [bid,bid+.02,bid+1]){
      const r=quoteBreakdown(q,{bid,ask},fee)!;
      expect(r.net).toBeCloseTo(Math.max(0,100*bid-fee)-210-fee,8);
      expect(r.midpoint-r.cost).toBeCloseTo(r.net,8);
    }
  }
});

test("entry ceilings include both fees and each stress changes just one input",()=>{
  expect(maxEntry(240.48,20,.4)).toBe(2);
  expect(maxEntry(240.4799,20,.4)).toBe(1.99);
  expect(maxEntry(1,20,.4)).toBeNull();
  const c=chain(expiries[0]), row=c.rows[2];
  for(const side of ["call","put"] as const){
    const t={...defaults,side,fee:.73,spread:1.5,ivShift:2,goal:10,loss:90,budget:202};
    const r=modelRow(c,row,100,t,at)!;
    const {target,wrong}=levels(100,t);
    const best=r.simulate({entry:r.ceiling!})!, above=r.simulate({entry:r.ceiling!+.01})!;
    expect(best.pnl(target)/best.debit).toBeGreaterThanOrEqual(.1);
    expect(above.pnl(target)/above.debit).toBeLessThan(.1);
    expect(r.simulate()!.pnl(target)).toBeCloseTo(r.atTarget,9);
    expect(best.pnl(target)+best.debit).toBeCloseTo(r.atTarget+r.debit,9);
    expect(r.simulate({entry:0})).toBeNull();
    expect(r.simulate({shift:-100})).toBeNull();
    expect(r.lots).toBe(1);
    const [late,partial,iv,spread,worse]=r.stresses.map(s=>s.result!);
    const later=modelRow(c,row,100,{...t,minutes:30},at)!;
    expect(late.gain).toBeCloseTo(later.atTarget*100/r.debit,7);
    expect(late.adverse).toBeCloseTo(later.atWrong*100/r.debit,7);
    expect(partial.gain).toBeCloseTo(100*r.pnl(100+(target-100)*.7)/r.debit,7);
    expect(partial.adverse).toBeCloseTo(100*r.pnl(wrong)/r.debit,7);
    expect(iv.gain).toBeCloseTo(100*modelRow(c,row,100,{...t,ivShift:-3},at)!.atTarget/r.debit,7);
    expect(spread.gain).toBeCloseTo(100*(r.atTarget-4.5)/r.debit,7);
    expect(worse.gain).toBeCloseTo(100*(r.atTarget-3)/(r.debit+3),7);
    expect(worse.lots).toBe(0);
    expect(worse.failures).toContain("Budget");
    expect(r.missing).toBe(0);
  }
  const near=chain("2026-12-14",close-900);
  const end=modelRow(near,near.rows[2],100,defaults,close-900)!;
  expect(end.simulate({minutes:15})!.pnl(100)).toBe(-end.debit);
  expect(end.simulate({minutes:16})).toBeNull();
  expect(end.stresses[0].result).toBeNull();
  expect(end.missing).toBe(1);
  const low=modelRow(c,row,100,{...defaults,ivShift:-45},at)!;
  expect(low.stresses[2].result).toBeNull();
  expect(low.missing).toBe(1);
});

test("the highest whole-cent plan entry passes every constraint and the next cent fails",()=>{
  const c=chain(expiries[0]), row=c.rows[2];
  for (const side of ["call","put"] as const) {
    for (const change of [
      {goal:10,loss:5},{goal:10,loss:0},{goal:10,loss:100},{budget:60.73,fee:.73},
      {spread:2,ivShift:-5,fee:0},{goal:10,loss:0,ivShift:-45},{budget:1,fee:.4},
    ]) {
      const t={...defaults,side,...change};
      const r=modelRow(c,row,100,t,at)!;
      const {target,wrong}=levels(100,t);
      const fits=(entry:number)=>{
        const sim=r.simulate({entry})!;
        return sim.lots>=1 && sim.pnl(target)>=sim.debit*t.goal/100-1e-8 && sim.pnl(wrong)>=-sim.debit*t.loss/100-1e-8;
      };
      if (r.plan.limit!==null) expect(fits(r.plan.limit)).toBe(true);
      expect(fits((r.plan.limit??0)+.01)).toBe(false);
      expect(r.fits).toBe(fits(r.ask));
      expect(r.plan.limit===null || r.plan.limit<=r.ceiling!).toBe(true);
      if (t.loss===100) expect(r.plan.limit).toBe(r.ceiling);
    }
  }
  const budget=(amount:number)=>modelRow(c,row,100,{...defaults,budget:amount,goal:10},at)!;
  expect(budget(201.40).plan).toEqual({limit:2.01,binding:"Budget",forSize:null});
  expect(budget(201.39).plan.limit).toBe(2);
  expect(budget(213.40).plan.binding).toBe("Gain goal + Budget");
  const four=budget(805.60);
  expect(four.plan).toEqual({limit:2.13,binding:"Gain goal",forSize:2.01});
  expect(four.simulate({entry:four.plan.forSize!})!.lots).toBe(4);
  expect(four.simulate({entry:four.plan.forSize!+.01})!.lots).toBe(3);
  const none=modelRow(c,row,100,{...defaults,loss:0,ivShift:-45},at)!;
  expect(none.plan.limit).toBeNull();
  expect(none.ceiling).toBeGreaterThan(0);
});

test("loss and quantity limits reach the map, strike comparison and unsent Copilot draft",async({page},info)=>{
  await page.setViewportSize({width:1440,height:960});
  const lab=await setup(page);
  const strike=page.getByRole("button",{name:/^\$100 · 12-18/});
  await strike.click();
  await page.getByLabel("Gain goal %").fill("10");
  await page.getByLabel("Loss limit %").fill("5");
  const limits=page.getByRole("group",{name:"Entry limits"});
  await expect(limits).toContainText("Max entry $1.85");
  await expect(limits).toContainText("Need 16¢ better · Below bid");
  await expect(limits).toContainText("Set by loss limit · Gain alone $2.13");
  await expect(limits).toContainText("Ask size 2 · Below modeled qty of 4");
  await expect(page.getByRole("row").filter({has:strike})).toContainText("4 / 2");
  await expect(page.getByRole("columnheader",{name:"Qty / Ask size"})).toBeVisible();
  await expect(page.getByRole("row").filter({has:strike})).toContainText("$1.85");
  await page.getByRole("button",{name:"Try $1.85 base limit"}).click();
  await expect(page.getByRole("slider",{name:"Map entry"})).toHaveValue("1.85");
  const sale=page.getByRole("group",{name:"Option sale prices"});
  await expect(sale).toContainText("Hypothetical entry below bid $1.95");
  await expect(sale).toContainText("$2.05");
  await expect(limits).toContainText("Ask $2.01");
  await page.getByRole("button",{name:"Challenge with Copilot"}).click();
  const message=page.getByRole("dialog").getByLabel("Message",{exact:true});
  await expect(message).toHaveValue(/All limits for 1 contract \$1.85 \(loss limit, below bid\)/);
  await expect(message).toHaveValue(/Displayed ask size 2, below modeled qty/);
  expect((await message.inputValue()).length).toBeLessThan(4000);
  await page.keyboard.press("Escape");
  await page.getByLabel("Loss limit %").fill("100");
  await expect(sale).toContainText("No floor");
  await page.getByLabel("Max debit $").fill("805.60");
  await expect(limits).toContainText("Max $2.01 to keep 4 contracts");
  await expect(limits).toContainText("12¢ to limit");
  await page.setViewportSize({width:390,height:844});
  await limits.evaluate(el=>el.scrollIntoView({block:"center"}));
  await expect(limits).toBeInViewport();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  await page.screenshot({path:info.outputPath("entry-size-phone.png")});
  await page.getByLabel("Max debit $").fill("202");
  await expect(limits).toContainText("Ask size 2");
  await expect(limits).not.toContainText("Below modeled qty");
  await expect(limits).toContainText("Ask at limit");
  await expect(limits).toContainText("Set by budget");
  await page.getByRole("slider",{name:"Map entry"}).press("End");
  await expect(sale).toContainText("Over budget for one contract");
  await page.getByLabel("Loss limit %").fill("0");
  await page.getByLabel(/IV change/).fill("-45");
  await expect(limits).toContainText("No positive cent price");
  await expect(page.getByRole("button",{name:/Try .*base limit/})).toHaveCount(0);
  expect(lab.sent()).toBe(0);
});

test("explore entry, price and time without changing the thesis or the selected contract",async({page},info)=>{
  await setup(page);
  const map=page.getByRole("table",{name:/Modeled return/});
  await expect(map).toBeVisible();
  const exits=page.getByRole("group",{name:"Option sale prices"});
  await expect(exits).toContainText("Entry $2.01");
  await expect(exits).toContainText("Current bid $1.95");
  await expect(exits.locator("b")).toHaveText(["Option exit · Entry $2.01","$1.52","$2.02","$2.43"]);
  await exits.evaluate(el=>el.scrollIntoView({block:"center"}));
  await page.screenshot({path:info.outputPath("exit-desktop.png")});
  await expect(page.getByText("Need 6¢ better")).toBeVisible();
  await expect(map.getByRole("row",{name:/Lens \+/})).toContainText("$100.50");
  await expect(map.getByRole("button",{name:/Target .* in 15 min/})).toHaveText("+16.6%");
  await page.getByRole("button",{name:"Try $1.95"}).click();
  await expect(exits.locator("b")).toHaveText(["Option exit · Entry $1.95","$1.47","$1.96","$2.35"]);
  await expect(map.getByRole("button",{name:/Target .* in 15 min/})).toHaveText("+20.2%");
  await page.getByLabel("Minutes",{exact:true}).fill("23");
  const other=map.getByRole("button",{name:/Flat .* in 23 min/});
  await other.click();
  await expect(other).toHaveAttribute("aria-pressed","true");
  await page.getByRole("slider",{name:"Map spread"}).press("End");
  await page.getByRole("slider",{name:"Map IV shift"}).press("ArrowLeft");
  await expect(exits.locator("b")).toHaveText(["Option exit · Entry $1.95","$1.47","$1.96","$2.35"]);
  await page.getByRole("slider",{name:"Map entry"}).press("ArrowRight");
  await expect(page.getByRole("slider",{name:"Map entry"})).toHaveValue("1.96");
  await expect(page.getByLabel(/IV change/)).toHaveValue("0");
  await expect(page.getByLabel(/Exit spread/)).toHaveValue("1");
  await page.setViewportSize({width:390,height:844});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  const last=map.getByRole("button",{name:/Wrong .* in 60 min/});
  await last.scrollIntoViewIfNeeded();
  await expect(last).toBeInViewport();
  await last.click();
  await expect(page.getByText("Wrong · $99.65 in 60m")).toBeVisible();
  await page.getByRole("button",{name:"Reset map"}).click();
  await expect(exits).toContainText("$2.43");
  await exits.evaluate(el=>el.scrollIntoView({block:"center"}));
  await page.screenshot({path:info.outputPath("exit-phone.png")});
  await expect(page.getByRole("slider",{name:"Map entry"})).toHaveValue("2.01");
  await page.getByRole("button",{name:"Pin contract"}).click();
  await expect(page.getByText("Pinned $100 · 2026-12-18 · Quotes still update")).toBeVisible();
  await page.getByLabel("Gain goal %").fill("10");
  await expect(exits).toContainText("$2.22");
  await page.clock.fastForward(16000);
  await expect(exits).toContainText("Entry $2.01");
  await page.getByRole("button",{name:"Follow ranking"}).click();
  await expect(page.getByText("Auto · The top affordable contract can change")).toBeVisible();
  await expect(exits).toContainText("Entry $5.41");
  await expect(exits).toContainText("$5.96");
  await page.getByRole("button",{name:/^Stress /}).click();
  const stress=page.getByRole("table",{name:"Stress tests"});
  await expect(stress.getByRole("row")).toHaveCount(6);
  await expect(stress.getByRole("row",{name:/IV −5 pts/})).toContainText("Gain");
  const scenarios=page.getByRole("group",{name:"Contract scenarios"});
  await scenarios.evaluate(el=>el.scrollIntoView({block:"center"}));
  await scenarios.screenshot({path:info.outputPath("stress-phone.png")});
  const heading=page.getByRole("heading",{name:/NVDA \$/});
  const selected=await heading.innerText();
  await page.getByRole("button",{name:"Sort by stress passes"}).click();
  const scores=(await page.locator("table:has(th:text('Max entry')) tbody td:nth-child(4)").allTextContents()).map(v=>Number(v[0]));
  expect(scores).toHaveLength(10);
  expect(scores).toEqual([...scores].sort((a,b)=>b-a));
  await expect(heading).toHaveText(selected);
  await page.getByRole("button",{name:"Payoff",exact:true}).click();
  await expect(page.getByRole("img",{name:/Modeled profit/})).toBeVisible();
});

test("compare two dates, change thesis, hold an unsent snapshot during refresh and fail closed",async({page},info)=>{
  const errors:string[]=[];
  page.on("pageerror",e=>errors.push(e.message));
  await page.setViewportSize({width:1440,height:960});
  const lab=await setup(page);
  await expect(page.getByText(/of 10 fit/)).toBeVisible();
  await expect(page.getByText(/Delayed SIP/)).toBeVisible();
  await page.screenshot({path:info.outputPath("contract-desktop.png"),fullPage:true});
  await page.getByRole("button",{name:"Bearish · Puts"}).click();
  await page.getByRole("button",{name:/^\$100 · 12-24/}).click();
  await expect(page.getByRole("heading",{name:"NVDA $100 put · 2026-12-24"})).toBeVisible();
  await page.getByText("Pin $ levels").click();
  await expect(page.getByLabel("Target price $")).toHaveValue("99.25");
  await page.getByLabel("Target price $").fill("98.5");
  await page.getByLabel("Max debit $").fill("50");
  await expect(page.getByText("Selected contract exceeds the debit cap.")).toBeVisible();
  await page.getByLabel("Max debit $").fill("750");
  await page.getByText("−5 IV pts · 2× spread").click();
  await expect(page.getByLabel(/IV change/)).toHaveValue("-5");
  await page.setViewportSize({width:390,height:844});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  await page.screenshot({path:info.outputPath("contract-phone.png"),fullPage:true});
  await page.getByRole("slider",{name:"Map entry"}).press("Home");
  await page.getByRole("button",{name:"Challenge with Copilot"}).click();
  const draft=page.getByRole("dialog").getByLabel("Message",{exact:true});
  await expect(draft).toHaveValue(/Selected 2026-12-24 \$100 put/);
  await expect(draft).toHaveValue(/Alternative/);
  await expect(draft).toHaveValue(/2 contracts, debit \$620\.80/);
  await expect(draft).toHaveValue(/Delayed SIP/);
  await draft.fill("Keep my edited question");
  await page.clock.fastForward(16000);
  await expect.poll(lab.polls).toBeGreaterThanOrEqual(4);
  await expect(draft).toHaveValue("Keep my edited question");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  expect(lab.sent()).toBe(0);
  lab.fail();
  await page.clock.fastForward(16000);
  await expect(page.getByText("Price feed interrupted")).toBeVisible();
  await expect(page.getByRole("table")).toHaveCount(0);
  await expect(page.getByRole("button",{name:"Challenge with Copilot"})).toHaveCount(0);
  await expect(page.getByRole("group",{name:"Option sale prices"})).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("save the chosen thesis exactly once, then compare the observed bid and missing marks after reload",async({page},info)=>{
  const writes:Record<string,unknown>[]=[];
  const history:unknown[]=[];
  await page.route("**/copilot/contract-decisions",async route=>{
    if(route.request().method()==="GET")return route.fulfill({json:{decisions:history}});
    const p=route.request().postDataJSON();
    writes.push(p);
    const record={...p,saved:at,legs:p.legs.map((r:object)=>({...r,delta:-.4,gamma:.08,theta:-.15,vega:.1,greeks_at:null})),
      marks:{5:{state:"partial",observed:at+314,spot:99,quotes:[{bid:3.5,net:100*((350-p.fee)/(p.legs[0].ask*100+p.fee)-1)},null,null]},
        15:{state:"pending"},30:{state:"missed"},60:{state:"closed"}}};
    if(!history.length){history.push(record);return route.abort();}
    return route.fulfill({json:record});
  });
  const lab=await setup(page);
  await page.getByRole("button",{name:"Tracked decisions",exact:true}).click();
  await expect(page.getByText("No tracked decisions yet.")).toBeVisible();
  await page.getByRole("button",{name:"Bearish · Puts"}).click();
  await page.getByRole("button",{name:/^\$100 · 12-24/}).click();
  await page.getByText("Pin $ levels").click();
  await page.getByLabel("Target price $").fill("98.5");
  await page.getByRole("slider",{name:"Map entry"}).press("Home");
  await page.getByRole("slider",{name:"Map spread"}).press("End");
  await page.getByRole("button",{name:"Track decision",exact:true}).click();
  await expect(page.getByText(/Save unconfirmed/)).toBeVisible();
  await page.getByLabel("Target price $").fill("98");
  await page.getByRole("button",{name:"Retry original snapshot"}).click();
  await expect(page.getByText(/Saved NVDA/)).toBeVisible();
  expect(writes).toHaveLength(2);
  expect(writes[1]).toEqual(writes[0]);
  expect(writes[0]).toMatchObject({symbol:"NVDA",side:"put",target:98.5,fee:.4,minutes:15,lens:{move:.63,both:.14,delayed:true}});
  expect(writes[0]).toMatchObject({spread:1,ivShift:0});
  expect((writes[0].legs as {ask:number}[])[0].ask).toBeCloseTo(3.10,5);
  expect(writes[0].legs).toHaveLength(3);
  expect((writes[0].legs as object[])[0]).toMatchObject({strike:100,expiry:expiries[1]});
  expect((writes[0].legs as object[])[0]).not.toHaveProperty("max_entry_cents");
  await page.reload();
  await page.getByRole("button",{name:"Tracked decisions",exact:true}).click();
  await page.locator("summary").filter({hasText:"15m pending"}).click();
  await expect(page.getByText(/Target \$98.50/)).toBeVisible();
  await page.getByRole("button",{name:"5m",exact:true}).click();
  await expect(page.getByText(/Partial quotes/)).toBeVisible();
  await expect(page.getByText(/12\.63 \/ \$100/)).toBeVisible();
  await expect(page.getByText(/Sale needed from saved ask/).first()).toBeVisible();
  await expect(page.getByText("No exit mark")).toHaveCount(2);
  await page.screenshot({path:info.outputPath("tracker.png"),fullPage:true});
  await page.setViewportSize({width:390,height:844});
  await page.screenshot({path:info.outputPath("tracker-phone.png"),fullPage:true});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  await page.getByRole("button",{name:"30m",exact:true}).click();
  await expect(page.getByText("Missed window")).toBeVisible();
  await page.getByRole("button",{name:"60m",exact:true}).click();
  await expect(page.getByText("Outside session")).toBeVisible();
  expect(lab.sent()).toBe(0);
  expect(writes).toHaveLength(2);
});

test("tracked decisions waits for the first chain, which moves it, and still opens when the feed is down",async({page})=>{
  await page.route("**/copilot/contract-decisions",r=>r.fulfill({json:{decisions:[]}}));
  const lab=await setup(page);
  let arrive!:()=>void;
  const held=new Promise<void>(done=>{arrive=done;});
  await page.route("**/copilot/chain?*",async r=>{await held;await r.fallback();});
  await page.reload();
  const button=page.getByRole("button",{name:"Tracked decisions",exact:true});
  await expect(button).toBeDisabled();
  arrive();
  await button.click();
  await expect(page.getByText("No tracked decisions yet.")).toBeVisible();
  lab.fail();
  await page.reload();
  await expect(page.getByText("Price feed interrupted")).toBeVisible();
  await button.click();
  await expect(page.getByText("No tracked decisions yet.")).toBeVisible();
});

test("first pick stays blind until saved, then a switch uses the one-minute ask, with missing quotes explicit",async({page},info)=>{
  const requests:Record<string,unknown>[]=[];
  let history:Record<string,unknown>[]=[];
  await page.route("**/copilot/contract-decisions",async route=>{
    if(route.request().method()==="GET")return route.fulfill({json:{decisions:history}});
    const p=route.request().postDataJSON();
    requests.push(p);
    if(p.choice){
      const record={...history[0],choice:p.choice,chosen_at:at+25};
      history=[record];
      return route.fulfill({json:record});
    }
    const quote=(price:number,bid_size:number|null,ask_size:number|null)=>({bid:price,ask:price+.05,net:999,bid_size,ask_size});
    const record={...p,saved:at,legs:p.legs.map((leg:object,i:number)=>({...leg,ask_size:i?null:0})),
      marks:{1:{state:"observed",observed:at+72,quotes:[quote(1.95,30,2),quote(2.95,0,4)]},
      5:{state:"partial",quotes:[null,quote(3.5,null,9)]},15:{state:"observed",quotes:[quote(1.5,4,0),quote(3.5,1,30)]},
      30:{state:"missed"},60:{state:"closed"}}};
    history=[record];
    return route.fulfill({json:record});
  });
  const lab=await setup(page,"/contract-lab?symbol=NVDA&mode=first&side=call&expiry=2026-12-18&strike=95");
  const button=page.getByRole("button",{name:"Lock pick & compare"});
  await expect(page.getByLabel("Original contract")).toHaveValue("2026-12-18call95");
  await expect(button).toBeDisabled();
  await expect(page.getByText("Build with Copilot")).toHaveCount(0);
  await expect(page.getByRole("table")).toHaveCount(0);
  await expect(page.getByText(/Heatmap|Max entry|Sort by stress/)).toHaveCount(0);
  await expect(page.getByRole("button",{name:/Pin contract|Follow ranking/})).toHaveCount(0);
  await expect(page.getByRole("group",{name:"Option sale prices"})).toHaveCount(0);
  await expect(page.getByText(/Delayed SIP|Lab alternative|Fits/)).toHaveCount(0);
  await expect(page.getByRole("button",{name:/Challenge with Copilot/})).toHaveCount(0);
  await page.getByRole("button",{name:"No",exact:true}).click();
  await page.getByLabel("Minutes",{exact:true}).fill("1");
  await expect(button).toBeDisabled();
  await page.getByLabel("Minutes",{exact:true}).fill("15");
  await page.getByLabel("Loss limit %").fill("95");
  await page.getByLabel("Gain goal %").fill("2");
  await page.getByLabel("Target move %").fill("3");
  await page.getByLabel("Original contract").selectOption("2026-12-18call105");
  await expect(button).toBeEnabled();
  await page.screenshot({path:info.outputPath("first-pick.png"),fullPage:true});
  await page.setViewportSize({width:390,height:844});
  await button.click();
  await expect(page.getByText("Locked comparison · NVDA call")).toBeVisible();
  expect(requests[0]).toMatchObject({intent:{match:"alternative",prior_help:false},lens:null,minutes:15});
  expect((requests[0].legs as object[])[0]).toMatchObject({strike:105,max_entry_cents:115});
  expect((requests[0].legs as object[])[0]).not.toHaveProperty("ask_size");
  const locked=page.getByRole("table",{name:"Locked contracts"});
  await expect(locked.getByRole("row",{name:/Ask size/})).toContainText("0 of 21 shown");
  await expect(locked.getByRole("row",{name:/Ask size/})).toContainText("Unknown");
  await expect(locked.getByRole("columnheader",{name:/Original pick/})).toBeInViewport();
  const choose=page.getByRole("button",{name:"Switch",exact:true});
  await expect(choose).toBeInViewport({ratio:1});
  expect(await choose.evaluate(el=>el.getBoundingClientRect().bottom<=innerHeight-60)).toBeTruthy();
  await page.screenshot({path:info.outputPath("locked-viewport.png")});
  await page.screenshot({path:info.outputPath("choose-phone.png"),fullPage:true});
  await page.getByRole("button",{name:"Switch",exact:true}).click();
  await expect(page.getByText("Recorded · Switch")).toBeVisible();
  expect(requests[1]).toEqual({operation:requests[0].operation,choice:"switch"});
  await page.reload();
  await page.getByRole("button",{name:"Tracked decisions",exact:true}).click();
  await expect(page.getByRole("button",{name:/Review first picks/})).toHaveCount(0);
  await page.locator("summary").filter({hasText:"First pick"}).click();
  // 4 original lots at -50.80 vs 3 at +49.20.
  await expect(page.getByText(/Switch vs original/)).toContainText("+$350.80");
  await expect(page.getByText("Quote comparison only · above original limit · size shortfall")).toBeVisible();
  await expect(page.getByText("Original max for 1 · $1.15 · Above limit")).toBeVisible();
  await expect(page.getByText(/Original max for 1 .*Within limit/)).toBeVisible();
  await expect(page.getByText("Affordable qty · 21 → 4")).toBeVisible();
  await expect(page.getByText(/Sale needed from 1m ask · \$2.01 to break even · \$2.05 for \+2% \(was/)).toBeVisible();
  await expect(page.getByText(/Sale needed from 1m ask · \$3.01 to break even · \$3.07 for \+2%/)).toBeVisible();
  await expect(page.getByText("Per contract · Midpoint move −$45.00 · Spread and fees $5.80 · Net −$50.80")).toBeVisible();
  await expect(page.getByText("Per contract · Midpoint move +$55.00 · Spread and fees $5.80 · Net +$49.20")).toBeVisible();
  await expect(page.getByText("Ask size 2 · Exit bid size 4 · Entry below modeled qty of 4")).toBeVisible();
  await expect(page.getByText("Ask size 4 · Exit bid size 1 · Exit below modeled qty of 3")).toBeVisible();
  await expect(page.getByText(/999.00/)).toHaveCount(0);
  await page.screenshot({path:info.outputPath("first-result.png"),fullPage:true});
  await page.getByRole("button",{name:"1m · entry"}).click();
  await expect(page.getByText(/Switch vs original|Exit bid|\+\$350.80/)).toHaveCount(0);
  await expect(page.getByText(/Per contract · Midpoint move/)).toHaveCount(0);
  await expect(page.getByText("Ask size 2 · Entry below modeled qty of 4")).toBeVisible();
  await page.getByRole("button",{name:"5m",exact:true}).click();
  await expect(page.getByText(/Switch vs original/)).toHaveCount(0);
  await expect(page.getByText("Ask size 4 · Exit bid size unknown")).toBeVisible();
  await expect(page.getByText(/Per contract · Midpoint move/)).toHaveCount(1);
  await expect(page.getByText(/No exit mark/)).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  expect(lab.sent()).toBe(0);
  expect(requests).toHaveLength(2);
});

test("history separates a profitable midpoint move from a loss against the displayed bid",async({page},info)=>{
  const leg={strike:100,expiry:expiries[0],quoted:at,bid:1.9,ask:2.1,iv:.5,key:"test"};
  const record={operation:"demo",symbol:"NVDA",side:"call",saved:at,minutes:15,goal:20,
    spot:100,target:102,wrong:99,fee:.4,budget:1000,loss:25,spread:1,ivShift:0,legs:[leg],
    marks:{1:{state:"observed",quotes:[{bid:1.85,ask:1.88,net:100*(184.6/210.4-1)}]},
      15:{state:"observed",quotes:[{bid:2,ask:2.2,net:100*(199.6/210.4-1)}]}}};
  await page.route("**/copilot/contract-decisions",r=>r.fulfill({json:{decisions:[record]}}));
  await page.setViewportSize({width:390,height:844});
  await setup(page);
  await page.getByRole("button",{name:"Tracked decisions",exact:true}).click();
  const history=page.getByRole("region",{name:"Tracked decisions"});
  await history.locator("summary").click();
  await expect(history.getByText("Sale needed from saved ask · $2.11 to break even · $2.53 for +20%")).toBeVisible();
  const costs=history.getByText("Per contract · Midpoint move +$10.00 · Spread and fees $20.80 · Net −$10.80");
  await expect(costs).toBeVisible();
  await costs.evaluate(el=>el.scrollIntoView({block:"center"}));
  await page.screenshot({path:info.outputPath("exit-review-phone.png")});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
});

test("first-pick review keeps missing entries, missing limits, zero prices and unaffordable asks distinct",async({page})=>{
  const decisions=[null,0,200,200,200].map((cap,i)=>{
    const leg={strike:95+i,expiry:expiries[0],quoted:at,bid:1.95,ask:2,iv:.5,key:String(i)};
    const entry={ask:i===3?2.01:2,ask_size:i===2?1:null};
    return {operation:String(i),symbol:"NVDA",side:"call",choice:"keep",saved:at,minutes:15,goal:20,
      spot:100,target:102,wrong:99,fee:.4,budget:200.4,loss:20,spread:1,ivShift:0,intent:{match:"same",prior_help:false},
      legs:[cap==null?leg:{...leg,max_entry_cents:cap}],marks:{
        1:i===4?{state:"unavailable"}:{state:"observed",quotes:[entry]},
        15:{state:"observed",quotes:[{bid:2.5,bid_size:1}]}}};
  });
  await page.route("**/copilot/contract-decisions",r=>r.fulfill({json:{decisions}}));
  await setup(page);
  await page.getByRole("button",{name:"Tracked decisions",exact:true}).click();
  const history=page.getByRole("region",{name:"Tracked decisions"});
  await expect(history.locator("summary")).toHaveCount(5);
  for(const summary of await history.locator("summary").all())await summary.click();
  await expect(history.getByText("Original max for 1 · Unknown")).toBeVisible();
  await expect(history.getByText("Original max for 1 · No positive cent price")).toBeVisible();
  await expect(history.getByText("Original max for 1 · $2.00 · Within limit")).toBeVisible();
  await expect(history.getByText("1m ask · Unavailable")).toBeVisible();
  await expect(history.getByText("Over budget at entry")).toBeVisible();
  await expect(history.getByText(/Keep vs original/)).toHaveCount(3);
  await expect(history.getByText(/Sale needed from 1m ask · \$2.01 to break even · \$2.41 for \+20%/)).toHaveCount(3);
  await expect(history.getByText(/Sale needed/)).toHaveCount(3);
  await expect(history.getByText(/Per contract · Midpoint move/)).toHaveCount(0);
  await expect(history.getByText(/size shortfall/)).toHaveCount(0);
});

function firstPickRows(){
  const quote=(bid:number,ask:number,size:number|null=10)=>({bid,ask,bid_size:size,ask_size:size,
    bid_at:at,ask_at:at,spread:ask-bid,net:999});
  const common={symbol:"NVDA",side:"call" as const,saved:at,trade_at:at-1,minutes:15,spot:100,
    target:101,wrong:99,loss:25,spread:1,ivShift:0,goal:20,lens:null,fee:.4,budget:1000};
  const leg=(strike:number,max_entry_cents?:number)=>({key:String(strike),expiry:expiries[0],strike,
    bid:1.55,ask:1.60,iv:.5,quoted:at,delta:null,gamma:null,theta:null,vega:null,greeks_at:null,max_entry_cents});
  const plan={state:"observed" as const,quotes:[quote(1.50,1.55),quote(3.50,3.55)]};
  const original:RecordView={...common,operation:"one",intent:{prior_help:false,match:"alternative"},
    legs:[leg(95,200),leg(100,301)],choice:"switch",chosen_at:at+22,marks:{
      1:{state:"observed",quotes:[quote(1.95,2),quote(2.95,3)]},
      5:{state:"observed",quotes:[quote(50,51),quote(1,2)]},15:plan}};
  const exact:RecordView={...original,operation:"two",budget:300.40,legs:[leg(95,0),leg(100)],
    marks:{...original.marks,15:{state:"observed",quotes:[quote(2.5,2.55,0),quote(3,3.05,null)]}}};
  const pass:RecordView={...original,operation:"pass",choice:"pass",legs:[leg(95,250)],
    intent:{prior_help:false,match:"none"},minutes:5,budget:500,
    marks:{1:{state:"observed",quotes:[quote(2.45,2.5)]},5:{state:"observed",quotes:[quote(2.2,2.25)]}}};
  const picks:RecordView[]=[original,exact,pass,
    {...original,operation:"no entry",marks:{1:{state:"missed"},15:{state:"pending"}}},
    {...original,operation:"waiting",marks:{...original.marks,15:{state:"pending"}}},
    {...original,operation:"partial",marks:{...original.marks,15:{state:"partial",quotes:[plan.quotes[0],null]}}},
    {...original,operation:"unaffordable",budget:280},
    {...original,operation:"kept",choice:"keep",saved:at-86400},
    {...original,operation:"uncertain",choice:"undecided"},
    {...original,operation:"silent",choice:undefined,chosen_at:undefined},
    {...pass,operation:"assisted",intent:{prior_help:true,match:"same"},choice:"keep"},
    {...original,operation:"explore",intent:undefined,choice:undefined,chosen_at:undefined}];
  return picks;
}

test("first pick comparisons use whole contracts, paired stress and separate coverage at the planned exit",()=>{
  const rows=firstPickRows().filter(r=>!r.intent?.prior_help);
  const s=comparePicks(rows,"switch");
  expect(s).toMatchObject({count:6,priced:2,days:1,higher:1,lower:1,same:0,pending:1,overBudget:1,missing:2,
    thin:1,over:1,unknown:1,stressN:1});
  // 4 originals at −50.80 vs 3 at +49.20, then 1 at +49.20 vs 1 at −0.80.
  expect(s.original).toBeCloseTo(-77,8);
  expect(s.other).toBeCloseTo(73.4,8);
  expect(s.change).toBeCloseTo(150.4,8);
  expect(s.paired).toBeCloseTo(350.8,8);
  expect(s.stressed).toBeCloseTo(356.8,8);
  expect(comparePicks(rows,"pass").change).toBeCloseTo(30.8,8);
  expect(comparePicks(rows,"alternative")).toMatchObject({count:9,priced:5,days:2,higher:4,lower:1});
  expect(comparePicks([rows[1]],"switch")).toMatchObject({stressN:0,paired:null,stressed:null});
  expect(comparePicks(rows.slice(3,7),"switch")).toMatchObject({priced:0,original:null,change:null,stressed:null});
  const p=rows[0];
  p.budget=401;
  expect(delayedResult(p,0,15)?.lots).toBe(2);
  expect(delayedResult(p,0,15,.03)?.lots).toBe(1);
  p.marks[15].quotes![0]!.bid=.01;
  expect(delayedResult(p,0,15,.03)?.total).toBeCloseTo(-203.4,8);
  p.marks[15].quotes![0]!.bid=0;
  expect(delayedResult(p,0,15)).toBeNull();
});

test("review first picks separates prior help, passes and unchosen alternatives without saving",async({page},info)=>{
  const decisions=firstPickRows();
  const methods:string[]=[];
  await page.route("**/copilot/contract-decisions",r=>{
    methods.push(r.request().method());
    return r.fulfill({json:{decisions}});
  });
  const lab=await setup(page);
  await page.getByRole("button",{name:"Tracked decisions",exact:true}).click();
  const review=page.getByRole("region",{name:"First pick review"});
  const show=review.getByRole("button",{name:"Review first picks · 11"});
  await expect(show).toHaveAttribute("aria-expanded","false");
  await show.click();
  const blind=review.getByRole("region",{name:"No prior help reported"});
  const assisted=review.getByRole("region",{name:"Previously assisted"});
  await expect(assisted).toContainText("No switches, passes or alternative contracts");
  await expect(blind).toContainText("1 kept · 6 switched · 1 passed · 1 undecided · 1 without a recorded choice");
  const switches=blind.getByRole("region",{name:"Switches"});
  await expect(switches).toContainText("2 of 6 priced · 1 day");
  await expect(switches).toContainText("1 pending · 1 over budget · 2 missing quotes");
  await expect(switches).toContainText("1 above entry limit · 1 short on size · 1 missing limits or sizes");
  await expect(switches).toContainText("+$150.40");
  await expect(switches).toContainText("1 of 2 still affordable");
  await expect(switches).toContainText("+$350.80 → +$356.80");
  await expect(blind.getByRole("region",{name:"Passes"})).toContainText("+$30.80");
  await expect(blind.getByRole("region",{name:"All Lab alternatives"})).toContainText("5 of 9 priced · 2 days");
  await review.screenshot({path:info.outputPath("review-desktop.png")});
  await page.setViewportSize({width:360,height:800});
  await switches.evaluate(n=>n.scrollIntoView({block:"center"}));
  await expect(switches).toBeInViewport({ratio:1});
  await page.screenshot({path:info.outputPath("review-phone.png")});
  expect(await review.evaluate(n=>[n,...n.querySelectorAll("section")].every(x=>x.scrollWidth<=x.clientWidth+1))).toBeTruthy();
  await review.getByRole("button",{name:/Hide first pick review/}).click();
  await expect(blind).toHaveCount(0);
  expect(methods.length).toBeGreaterThan(0);
  expect(methods.every(m=>m==="GET")).toBeTruthy();
  expect(lab.sent()).toBe(0);
});

test("a smaller average loss still shows both losses and no stressed price when one leg exceeds budget",async({page},info)=>{
  const r=firstPickRows()[1];
  r.marks[15].quotes![0]!.bid=1.5;
  r.marks[15].quotes![1]!.bid=2.9;
  await page.route("**/copilot/contract-decisions",route=>route.fulfill({json:{decisions:[r]}}));
  await setup(page);
  await page.getByRole("button",{name:"Tracked decisions",exact:true}).click();
  await page.getByRole("button",{name:/Review first picks/}).click();
  const card=page.getByRole("region",{name:"Switches"});
  await expect(card).toContainText("−$50.80");
  await expect(card).toContainText("−$10.80");
  await expect(card).toContainText("+$40.00");
  await expect(card).toContainText("Smaller loss. Both choices lost money on average.");
  await expect(card).toContainText("No comparable picks at stressed prices.");
  await expect(page.getByRole("region",{name:"Passes"})).toHaveCount(0);
  await card.screenshot({path:info.outputPath("review-smaller.png")});
});

const ideaLine="- LAB NVDA put target 98.50 wrong 100.40 minutes 45 budget 500 goal 20";

test("only one bounded proposal on the loaded ticker can be priced",()=>{
  const c=chain(expiries[0]);
  const proposal=readIdea("Verdict: Wait — Check the debit.\n"+ideaLine+"\nAgainst: IV may fall.","NVDA")!;
  expect(proposal.settings).toEqual({side:"put",minutes:45,budget:500,goal:20});
  const preview=evaluate([c],100,at,{...defaults,...proposal.settings},proposal.prices);
  expect(preview.rows).toHaveLength(5);
  expect(preview.rows[0].debit*preview.rows[0].lots).toBeLessThanOrEqual(500);
  for(const line of [ideaLine+" fee 0",ideaLine.replace("NVDA","AMD"),ideaLine+"\n"+ideaLine,
    ideaLine.replace("put","sell"),ideaLine.replace("500","0"),ideaLine.replace("45","2.5"),ideaLine.replace("98.50","NaN")]){
    expect(readIdea(line,"NVDA")).toBeNull();
  }
  for(const bad of [{minutes:350},{budget:1000001},{goal:2000},{side:"call" as const}]){
    const result=evaluate([c],100,at,{...defaults,...proposal.settings,...bad},proposal.prices);
    expect(result.invalidText).toBeTruthy();
    expect(result.rows).toEqual([]);
  }
});

async function replies(page:Page,answers:string[]){
  const questions:string[]=[];
  await page.route("**/copilot/investigations",r=>{
    const body=r.request().postDataJSON();
    return r.fulfill({status:201,json:{...body,id:"66666666-6666-4666-8666-666666666666",source:"copilot",status:"open",
      revision:1,evidence:[],message_count:body.transcript.length,created_at:"2026-12-14T15:17:00Z",updated_at:"2026-12-14T15:17:00Z"}});
  });
  await page.route("**/copilot/chat",r=>{
    questions.push(r.request().postDataJSON().messages.at(-1).content);
    const delta=answers.shift();
    const stream=[{type:"text",delta},{type:"done",metrics:{backend:"fake",evidence:"fixture",model:"fake",first_text_ms:1,total_ms:2,
      rounds:1,tool_calls:[],usage:{input_tokens:0,output_tokens:0,cache_read_input_tokens:0,cache_creation_input_tokens:0},cost_usd:0}}];
    return r.fulfill({contentType:"text/event-stream",body:stream.map(e=>"event: "+e.type+"\ndata: "+JSON.stringify(e)+"\n\n").join("")});
  });
  return questions;
}

test("ask about a hypothetical cell separately from the live strike and stress breakdown",async({page})=>{
  const lab=await setup(page);
  await expect(page.getByText(/of 10 fit/)).toBeVisible();
  await page.getByRole("button",{name:/Try \$1.95/}).click();
  await page.getByLabel("Map IV shift").press("ArrowLeft");
  await page.getByLabel("Map spread").press("ArrowRight");
  await page.getByRole("button",{name:/Flat .* in 30 min/}).click();
  await page.getByRole("button",{name:"Ask about this cell"}).click();
  const message=page.getByRole("dialog").getByLabel("Message",{exact:true});
  await expect(message).toHaveValue(/Flat at \$100.00 in 30 min. Entry \$1.95, IV shift -1 pts, exit spread 1.5×/);
  const snapshot=await message.inputValue();
  expect(snapshot).toContain("Same cell at quoted ask");
  expect(snapshot).toContain("Selected cell at $1.95 entry. Minimum whole-cent sale after fees $1.96 to break even, $2.35 for +20%.");
  expect(snapshot).toContain("Max entry for gain only $1.95, need 6¢ better");
  expect(snapshot).toContain("IV −5 pts missed");
  expect(snapshot).toContain("4 contracts, debit $805.60");
  expect(snapshot.length).toBeLessThan(4000);
  await page.clock.fastForward(16000);
  await expect(message).toHaveValue(snapshot);
  await page.keyboard.press("Escape");
  await page.getByRole("button",{name:"Challenge with Copilot"}).click();
  await expect(message).not.toHaveValue(/Hypothetical cell/);
  await expect(message).toHaveValue(/Selected contract at \$2.01 entry.*\$2.02 to break even, \$2.43 for \+20%/);
  expect(lab.sent()).toBe(0);
});

test("describe, preview, apply and restore a fixed-price idea with explicit consent",async({page},info)=>{
  await page.setViewportSize({width:1440,height:960});
  await setup(page);
  const requests=await replies(page,["Verdict: Wait — Check the downside.\nRead: Thesis conditional · Timing open · Contract mixed\n"+ideaLine+"\nAgainst: A smaller move can miss."]);
  let tracked=0;
  await page.route("**/copilot/contract-decisions",r=>{if(r.request().method()==="POST") tracked++;return r.fulfill({json:{decisions:[]}});});
  await page.getByText("Build with Copilot").click();
  await page.getByLabel("Your NVDA idea").fill("Down to $98.50 by 45 minutes. Wrong at $100.40. $500 for 20%.");
  await page.getByRole("button",{name:"Review with Copilot"}).click();
  const dialog=page.getByRole("dialog");
  await expect(dialog.getByLabel("Message",{exact:true})).toHaveValue(/Down to \$98.50/);
  expect(requests).toHaveLength(0);
  await dialog.getByRole("button",{name:"Send",exact:true}).click();
  const preview=dialog.getByRole("region",{name:"Live Lab preview"});
  await expect(preview).toContainText("Pin target $98.50");
  await expect(preview).toContainText("Budget $500.00");
  expect(requests).toHaveLength(1);
  expect(requests[0]).toContain("LAB NVDA");
  await expect(page.getByLabel("Max debit $")).toHaveValue("1000");
  const apply=preview.getByRole("button",{name:/Apply inputs/}).first();
  await preview.evaluate(el=>el.scrollIntoView({block:"center"}));
  await page.screenshot({path:info.outputPath("idea-desktop.png")});
  await page.setViewportSize({width:390,height:844});
  await preview.evaluate(el=>el.scrollIntoView({block:"center"}));
  expect(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth)).toBeTruthy();
  await page.screenshot({path:info.outputPath("idea-phone.png")});
  const question=dialog.getByLabel("Message",{exact:true});
  const followup=preview.getByRole("button",{name:"Draft a challenge for these strikes"});
  await question.fill("Keep my question");
  await expect(followup).toBeDisabled();
  await question.fill("");
  await followup.click();
  await expect(question).toHaveValue(/Selected 2026-12-24 \$100 put/);
  await expect(question).toHaveValue(/Max debit \$500.00/);
  await expect(question).toHaveValue(/Alternative/);
  expect(requests).toHaveLength(1);
  await question.fill("");
  await apply.click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByLabel("Target price $")).toHaveValue("98.5");
  await expect(page.getByLabel("Minutes",{exact:true})).toHaveValue("45");
  await expect(page.getByLabel("Max debit $")).toHaveValue("500");
  await expect(page.getByRole("button",{name:"Bearish · Puts"})).toHaveAttribute("aria-pressed","true");
  await page.getByRole("button",{name:"Restore previous inputs"}).click();
  await expect(page.getByLabel("Max debit $")).toHaveValue("1000");
  await expect(page.getByLabel("Target move %")).toHaveValue("0.75");
  expect(tracked).toBe(0);
  expect(requests).toHaveLength(1);
});

test("a price failure withdraws the current preview without changing the question",async({page})=>{
  const lab=await setup(page);
  const requests=await replies(page,[ideaLine]);
  await page.getByRole("button",{name:"Challenge with Copilot"}).click();
  const dialog=page.getByRole("dialog");
  await dialog.getByRole("button",{name:"Send",exact:true}).click();
  await expect(dialog.getByRole("button",{name:/Apply inputs/}).first()).toBeVisible();
  lab.fail();
  await page.clock.fastForward(16000);
  await expect(dialog.getByText(/Preview paused/)).toBeVisible();
  await expect(dialog.getByRole("button",{name:/Apply inputs/})).toHaveCount(0);
  expect(requests).toHaveLength(1);
});

test("a mismatched reply offers an unsent formatting request and never an apply action",async({page})=>{
  await setup(page);
  const questions=await replies(page,[ideaLine.replace("NVDA","AMD")]);
  await page.getByRole("button",{name:"Challenge with Copilot"}).click();
  const dialog=page.getByRole("dialog");
  await dialog.getByRole("button",{name:"Send",exact:true}).click();
  await dialog.getByRole("button",{name:"Draft a preview request"}).click();
  await expect(dialog.getByLabel("Message",{exact:true})).toHaveValue(/LAB NVDA/);
  await expect(dialog.getByRole("button",{name:/Apply inputs/})).toHaveCount(0);
  expect(questions).toHaveLength(1);
});

test("plan check inverts break-even on cents and combines a late mark with two worse fills",()=>{
  for(const side of ["call","put"] as const){
    const data=chain(expiries[0]);
    const t={...defaults,side,budget:300,goal:1,target:2,loss:100};
    const r=modelRow(data,data.rows[2],100,t,at)!;
    const even=r.breakEven!;
    expect(r.pnl(even)).toBeGreaterThanOrEqual(-1e-9);
    expect(r.pnl(even+(side==="call"?-.01:.01))).toBeLessThan(0);
    const {target,wrong}=levels(100,t);
    const check=delayedCheck(r,t,target,wrong)!;
    const late=modelRow(data,data.rows[2],100,{...t,minutes:t.minutes+15},at)!;
    expect(check.gain).toBeCloseTo(100*(late.atTarget-6)/(r.debit+3),8);
    expect(check.loss).toBeCloseTo(100*(late.atWrong-6)/(r.debit+3),8);
    expect(check.failures).toEqual([]);
    expect(delayedCheck({...r,askSize:null},t,target,wrong)!.failures).toContain("unconfirmed size");
    expect(delayedCheck(r,{...t,budget:r.debit+1},target,wrong)!.failures).toContain("debit cap");
    expect(delayedCheck(r,t,target,side==="call"?0:500)!.loss).toBeCloseTo(-100);
    expect(delayedCheck(r,{...t,minutes:340},target,wrong)).toBeNull();
  }
});

test("plan check keeps Lens on its clock and inspects only a sized alternative",async({page})=>{
  await setup(page);
  const check=page.getByRole("region",{name:"Plan check"});
  await expect(check).toContainText("No loaded contract");
  await expect(check).toContainText("Lens upper level ($100.50)");
  await expect(check).toContainText("No goal odds inferred");
  await page.getByLabel("Max debit $").fill("450");
  await page.getByLabel("Gain goal %").fill("1");
  await page.getByLabel("Target move %").fill("2");
  await page.getByLabel("Loss limit %").fill("100");
  await page.getByRole("button",{name:/^\$102\.5 · 12-18/}).click();
  await check.getByRole("button",{name:/Inspect .*\$100/}).click();
  await expect(check).toContainText("· Selected");
  await expect(page.getByText(/Pinned \$100/)).toBeVisible();
  await page.getByLabel("Minutes",{exact:true}).fill("340");
  await expect(check).toContainText("Late exit outside session");
  await expect(check.getByText("15m late")).toHaveCount(0);
});

for(const side of ["down","pass"] as const)test("morning call locks "+side+" only on confirmation before viewing any rankings",async({page})=>{
  await page.setViewportSize({width:side==="pass"?1280:390,height:850});
  const watch="a".repeat(64), day="2026-12-21";
  const now=Date.parse(day+"T10:03:00-05:00")/1000;
  const base={day,watch,now,start:now-50,cutoff:now+80};
  const prices=Object.fromEntries(["ABC","DEF","GHI","JKL"].map((s,i)=>[s,Array.from({length:16},(_,j)=>100+Math.sin(j/3+i)*.6)]));
  let reads=0;
  const posts:unknown[]=[];
  const symbol=side==="pass"?null:"ABC";
  await page.route("**/copilot/desk/ticks?*",r=>r.fulfill({json:{state:"ok",rows:{ABC:{last:102,at:now,trade_at:now-2}},poll_seconds:5}}));
  await page.route("**/copilot/contract-decisions*",r=>{
    if(r.request().method()==="POST")posts.push(r.request().postDataJSON());
    return r.fulfill({json:posts.length?{...base,state:"locked",saved:now,symbol,side}:
      {...base,state:reads++?"open":"collecting",prices}});
  });
  const h=await setup(page,"/contract-lab?mode=morning");
  await expect(page.getByText(/Waiting for the opening/)).toBeVisible();
  await page.clock.fastForward(2000);
  await expect(page.getByRole("img",{name:/Open .* at 9:45/})).toHaveCount(4);
  await expect(page.getByText("$102.00",{exact:false})).toBeVisible();
  await expect(page.getByRole("button",{name:"Lock call"})).toBeDisabled();
  await page.getByRole("button",{name:"ABC bullish"}).click();
  await page.getByRole("button",{name:side==="pass"?"Pass":"ABC bearish",exact:true}).click();
  expect(posts).toHaveLength(0);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true);
  const confirm=page.getByRole("button",{name:/Lock (ABC bearish|Pass)/});
  if(side==="down"){
    const tabs=await page.getByRole("navigation",{name:"Main tabs"}).boundingBox();
    const box=await confirm.boundingBox();
    expect(box!.y+box!.height).toBeLessThan(tabs!.y);
  }
  await confirm.click();
  await expect(page.getByText(/Locked at/)).toBeVisible();
  expect(posts).toEqual([{kind:"morning",day,watch,symbol,side}]);
  await page.reload();
  await expect(page.getByText(/Locked at/)).toBeVisible();
  await expect(page.getByRole("button",{name:"ABC bullish"})).toHaveCount(0);
  if(symbol)await expect(page.getByRole("link",{name:"Explore ABC puts"})).toHaveAttribute("href","/contract-lab?symbol=ABC&side=put");
  expect(h.polls()).toBe(0);
  expect(h.sent()).toBe(0);
});
