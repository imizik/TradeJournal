import { expect, test, type Page } from "@playwright/test";
import type { ChainReply } from "../components/copilot/DeskChain";
import { defaults, expirationAt, modelRow, premium, quoteIssue } from "../lib/contractLab";

const at=Date.parse("2026-12-14T15:17:00Z")/1000;
const close=Date.parse("2026-12-14T21:00:00Z")/1000;
const expiries=["2026-12-18","2026-12-24"];

function chain(expiration:string,stamp=at) {
  const rows=[95,97.5,100,102.5,105].map(strike=>{
    function cell(side:"call"|"put") {
      const mid=Number(premium(100,strike,(expirationAt(expiration,close)-stamp)/31536000,0.46,side).toFixed(2));
      return {symbol:expiration+side+strike,bid:mid-0.03,ask:mid+0.03,state:"ok",multiplier:100,reported_multiplier:100,
        quoted_at:stamp-4,wide:false};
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

async function setup(page:Page,path="/contract-lab?symbol=NVDA"){
  await page.clock.install({time:new Date(at*1000)});
  let failed=false, sent=0, polls=0;
  await page.route("**/copilot/status",r=>r.fulfill({json:{enabled:true,backend:"fake",evidence:"fixture",model:"fake",
    tools:[],capabilities:{},limits:{max_rounds:4,max_tool_calls:8,tool_timeout_s:10,turn_timeout_s:120,turn_budget_usd:0.25}}}));
  await page.route("**/copilot/investigations?*",r=>r.fulfill({json:{investigations:[]}}));
  await page.route("**/copilot/chat",r=>{sent++;return r.abort();});
  await page.route("**/market-context/lens",r=>r.fulfill({json:{state:"active",now:"2026-12-14T10:17:00-05:00",session:"2026-12-14",
    delayed:true,panels:{6:{NVDA:{move:.63,both:.14}}},bars:{NVDA:Array(6).fill([100,101,99,100,5000])}}}));
  await page.route("**/copilot/chain?*",async r=>{
    const url=new URL(r.request().url());
    polls++;
    const stamp=Math.floor((await page.evaluate(()=>Date.now()))/1000);
    if(failed) return r.fulfill({status:503,json:{detail:"Price feed interrupted"}});
    return r.fulfill({json:chain(url.searchParams.get("expiration")||expiries[0],stamp)});
  });
  await page.goto(path);
  return {fail:()=>{failed=true;},sent:()=>sent,polls:()=>polls};
}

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
  await page.getByRole("button",{name:"Challenge with Copilot"}).click();
  const draft=page.getByRole("dialog").getByLabel("Message",{exact:true});
  await expect(draft).toHaveValue(/Selected 2026-12-24 \$100 put/);
  await expect(draft).toHaveValue(/Alternative/);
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
  await page.getByRole("button",{name:"Track decision",exact:true}).click();
  await expect(page.getByText(/Save unconfirmed/)).toBeVisible();
  await page.getByLabel("Target price $").fill("98");
  await page.getByRole("button",{name:"Retry original snapshot"}).click();
  await expect(page.getByText(/Saved NVDA/)).toBeVisible();
  expect(writes).toHaveLength(2);
  expect(writes[1]).toEqual(writes[0]);
  expect(writes[0]).toMatchObject({symbol:"NVDA",side:"put",target:98.5,fee:.4,minutes:15,lens:{move:.63,both:.14,delayed:true}});
  expect(writes[0].legs).toHaveLength(3);
  expect((writes[0].legs as object[])[0]).toMatchObject({strike:100,expiry:expiries[1]});
  await page.reload();
  await page.getByRole("button",{name:"Tracked decisions",exact:true}).click();
  await page.locator("summary").filter({hasText:"15m pending"}).click();
  await expect(page.getByText(/Target \$98.50/)).toBeVisible();
  await page.getByRole("button",{name:"5m",exact:true}).click();
  await expect(page.getByText(/Partial quotes/)).toBeVisible();
  await expect(page.getByText(/12\.63 \/ \$100/)).toBeVisible();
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
    const quote=(price:number)=>({bid:price,ask:price+.05,net:999});
    const record={...p,saved:at,marks:{1:{state:"observed",quotes:[quote(1.95),quote(2.95)]},
      5:{state:"partial",quotes:[null,quote(3.5)]},15:{state:"observed",quotes:[quote(1.5),quote(3.5)]},
      30:{state:"missed"},60:{state:"closed"}}};
    history=[record];
    return route.fulfill({json:record});
  });
  const lab=await setup(page,"/contract-lab?symbol=NVDA&mode=first&side=call&expiry=2026-12-18&strike=95");
  const button=page.getByRole("button",{name:"Lock pick & compare"});
  await expect(page.getByLabel("Original contract")).toHaveValue("2026-12-18call95");
  await expect(button).toBeDisabled();
  await expect(page.getByRole("table")).toHaveCount(0);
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
  await button.click();
  await expect(page.getByText("Locked comparison · NVDA call")).toBeVisible();
  expect(requests[0]).toMatchObject({intent:{match:"alternative",prior_help:false},lens:null,minutes:15});
  expect((requests[0].legs as object[])[0]).toMatchObject({strike:105});
  await page.setViewportSize({width:390,height:844});
  await page.screenshot({path:info.outputPath("choose-phone.png"),fullPage:true});
  await page.getByRole("button",{name:"Switch",exact:true}).click();
  await expect(page.getByText("Recorded · Switch")).toBeVisible();
  expect(requests[1]).toEqual({operation:requests[0].operation,choice:"switch"});
  await page.reload();
  await page.getByRole("button",{name:"Tracked decisions",exact:true}).click();
  await page.locator("summary").filter({hasText:"First pick"}).click();
  // 4 original lots at -50.80 vs 3 at +49.20.
  await expect(page.getByText(/Switch vs original/)).toContainText("+$350.80");
  await expect(page.getByText(/999.00/)).toHaveCount(0);
  await page.screenshot({path:info.outputPath("first-result.png"),fullPage:true});
  await page.getByRole("button",{name:"5m",exact:true}).click();
  await expect(page.getByText(/Switch vs original/)).toHaveCount(0);
  await expect(page.getByText(/No exit mark/)).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  expect(lab.sent()).toBe(0);
  expect(requests).toHaveLength(2);
});
