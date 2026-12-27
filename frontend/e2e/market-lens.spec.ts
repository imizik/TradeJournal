import { expect, test } from "@playwright/test";
import { pageSeconds } from "./desk-fixtures";
import { lensDistance, lensLevels, lensPrice, lensWindow } from "../lib/lensWindow";

const bars = Array.from({length: 6}, (_,i) => [100+i+(i%2?0.6:-0.6), 101+i, 99+i, 100+i, 5000+i*100]);
const score = { move: 0.74, both: 0.46, volume: 1.23 };
const morning = {
  now:"2026-12-14T10:17:00-05:00", session:"2026-12-14", delayed:true, state:"active",
  symbols:["NVDA","AMD"],
  panels:{3:{NVDA:score,AMD:score},6:{NVDA:score,AMD:{...score,move:0.88}}},
  bars:{NVDA:bars,AMD:bars,SPY:bars,QQQ:bars},
};

test("levels keep sub-cent precision and an hour never restarts at delivery",()=>{
  const now=Date.parse(morning.now)/1000, start=now-17*60;
  expect(lensWindow(morning,6,now)).toEqual({start,end:start+3600,left:43});
  expect(lensWindow({...morning,now:"2026-07-14T10:17:00-04:00",session:"2026-07-14"},6,
    Date.parse("2026-07-14T14:17:00Z")/1000)?.left).toBe(43);
  for(const changed of [{state:"expired"},{state:"review"},{session:"2026-12-13"},{now:"bad"},{now:"2026-12-14T09:59:50-05:00"}]){
    expect(lensWindow({...morning,...changed},6,now)).toBeNull();
  }
  expect(lensWindow(morning,6,now+61)).toBeNull();
  expect(lensWindow(morning,6,now-4)).toBeNull();
  expect(lensWindow({...morning,now:"2026-12-14T10:59:59-05:00"},6,start+3600)).toBeNull();
  const {lower,upper}=lensLevels(105);
  expect([lensPrice(lower),lensPrice(upper),lensPrice(100.5)]).toEqual(["$104.475","$105.525","$100.50"]);
  expect(lensDistance(105,start,105.52,now,now)?.upperGap).toBe("$0.005 to upper");
  expect(lensDistance(105,start,upper,now,now)?.upperGap).toBe("At upper");
  expect(lensDistance(105,start,104,now,now)).toMatchObject({position:0,lowerGap:"$0.475 past lower"});
  for(const stamp of [null,undefined,now-46,now+3,NaN])
    expect(lensDistance(105,start,105.52,stamp,now)).toBeNull();
  expect(lensDistance(105,start,105.52,start-1,start+1)).toBeNull();
  expect(lensDistance(105,start,105.52,start+3600,start+3599)).toBeNull();
});

test("only recent trades position price inside the fixed forecast window",async({page},info)=>{
  const at=Date.parse(morning.now)/1000;
  await page.clock.install({time:new Date((at-60)*1000)});
  await page.clock.pauseAt(new Date(morning.now));
  await page.setViewportSize({width:1440,height:960});
  let last=105.52,mode="fresh",requests=0;
  await page.route("**/api/backend/market-context/lens",route=>route.fulfill({json:morning}));
  await page.route("**/api/backend/copilot/desk/ticks?*",async route=>{
    requests++;
    const now=await pageSeconds(page);
    const tick={at:now,last,trade_at:mode==="old"?now-60:mode==="missing"?undefined:now-1};
    return route.fulfill({json:{state:mode==="failed"?"unavailable":"ok",rows:mode==="omitted"?{}:{NVDA:tick},poll_seconds:5}});
  });
  await page.goto("/market-lens");
  const group=page.getByRole("group",{name:"From the checkpoint"});
  await expect(group).toContainText("43 min left");
  // The shared ticker waits 300 ms to batch the initial subscriptions.
  await page.clock.fastForward(1000);
  await expect(group).toContainText("$0.005 to upper");
  await expect(group).toContainText("+$0.52 since 10:00");
  await expect(page.getByText(/Finish at or below \$104\.475 or at or above \$105\.525/)).toBeVisible();
  await page.screenshot({path:info.outputPath("reference-desktop.png"),fullPage:true});
  last=105.70;
  await page.clock.fastForward(6000);
  await expect(group).toContainText("$0.175 past upper");
  await expect(page.getByText("74%").first()).toBeVisible();
  await page.setViewportSize({width:390,height:844});
  await group.evaluate(el=>el.scrollIntoView({block:"center"}));
  await page.screenshot({path:info.outputPath("reference-phone.png")});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  for(const state of ["old","fresh","omitted","fresh","missing","fresh","failed","fresh"]){
    mode=state;
    const seen=requests;
    await page.clock.fastForward(6000);
    await expect.poll(()=>requests).toBeGreaterThan(seen);
    await expect(group).toContainText(state==="fresh"?"past upper":"Waiting for a recent stock trade");
    if(state!=="fresh")await expect(group).not.toContainText("past upper");
  }
  await page.clock.fastForward(65000);
  expect(await page.evaluate(()=>Date.now()/1000)).toBeGreaterThan(at+60);
  await expect(group).toHaveCount(0);
  await expect(page.getByText(/Original window only/)).toBeVisible();
});

test("a revised candle keeps its first reading, flags the new price and identifies a later request",async({page},info)=>{
  const revised={...morning,reads:{
    3:{requested:"2026-12-14T10:01:12-05:00",prices:{NVDA:101.8125,AMD:102}},
    6:{requested:"2026-12-14T10:16:47-05:00",prices:{NVDA:105,AMD:105}},
  }};
  let review=false;
  await page.route("**/api/backend/copilot/desk/ticks?*",r=>r.fulfill({json:{state:"closed",rows:{}}}));
  await page.route("**/api/backend/market-context/lens",r=>r.fulfill({json:review?
    {...revised,state:"review",now:"2026-12-15T06:05:30-05:00",reads:{
      ...revised.reads,6:{...revised.reads[6],requested:"2026-12-15T06:05:30-05:00"},
    }}:revised}));
  await page.goto("/market-lens");
  const table=page.getByRole("table",{name:"Morning changes"});
  const first=table.getByRole("row",{name:/09:45/});
  await expect(first).toContainText("$101.8125");
  await expect(first).toContainText("74%");
  await expect(first).toContainText("10:01");
  const latest=table.getByRole("row",{name:/10:00/});
  await expect(latest).toContainText("$105.00");
  await expect(latest).toContainText("10:16");
  const notice=page.getByText(/09:45 close revised to \$102.00 on the chart/);
  await expect(notice).toBeVisible();
  await table.locator("..").screenshot({path:info.outputPath("reads-desktop.png")});
  await page.getByLabel("Select AMD").click();
  await expect(first).toContainText("$102.00");
  await expect(notice).toHaveCount(0);
  review=true;
  await page.setViewportSize({width:360,height:800});
  await page.reload();
  await expect(latest.locator("time")).toHaveAttribute("datetime","2026-12-15T06:05:30-05:00");
  await expect(latest).toContainText("12/15");
  await expect(latest).toContainText("06:05");
  await expect(notice).toBeVisible();
  await table.evaluate(el=>el.scrollIntoView({block:"center"}));
  await page.screenshot({path:info.outputPath("reads-phone.png")});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  expect(await table.evaluate(el=>Array.from(el.querySelectorAll("td,th")).every(cell=>cell.scrollWidth<=cell.clientWidth+1))).toBeTruthy();
});

test("Market Lens distinguishes desk quotes from delayed checkpoints and drops failed snapshots", async ({page}, info)=>{
  await page.setViewportSize({width:1440,height:960});
  await page.clock.install();
  let step=0;
  await page.route("**/api/backend/copilot/desk/ticks?*", route=>route.fulfill({json:{
    state:"ok", poll_seconds:5, rows:{NVDA:{last:111.1,at:Date.now()/1000}},
  }}));
  await page.route("**/api/backend/market-context/lens",route=>{
    if(step===2)return route.abort();
    if(step===4)return route.fulfill({json:{now:"2027-01-04T10:17:00-05:00",symbols:["NVDA","AMD"],period:"Q4 2026",
      state:"unavailable",note:"Odds expired. The Q4 2026 model stopped after December 31, 2026 and needs a refit."}});
    if(step===3)return route.fulfill({json:{...morning,state:"review"}});
    return route.fulfill({json:step?morning:{...morning,state:"waiting",panels:{},bars:{}}});
  });
  await page.goto("/market-lens");
  await expect(page.getByText("Waiting for the first checkpoint")).toBeVisible();
  await expect(page.getByText("$111.10")).toBeVisible();
  step=1;
  await page.clock.fastForward(16000);
  await expect(page.getByText("Forecast · 10:00–11:00 ET")).toBeVisible();
  await expect(page.getByText(/Delayed SIP/)).toBeVisible();
  await expect(page.getByText("$105.00").first()).toBeVisible();
  await expect(page.getByRole("img",{name:/Five-minute/})).toBeVisible();
  await expect(page.getByRole("columnheader",{name:"Read",exact:true})).toHaveCount(0);
  await expect(page.getByText(/close revised to/)).toHaveCount(0);
  await expect(page.getByText("10:30",{exact:true})).toHaveCount(0);
  await page.screenshot({path:info.outputPath("lens-desktop.png"),fullPage:true});
  await page.getByRole("searchbox",{name:"Find a stock"}).fill("amd");
  await page.getByLabel("Select AMD").click();
  await expect(page.getByRole("link",{name:/Open chart/})).toHaveAttribute("href","/charts?symbol=AMD");
  await expect(page.getByRole("link",{name:"Contract Lab →"})).toHaveAttribute("href","/contract-lab?symbol=AMD");
  await expect(page.getByText("$111.10")).toHaveCount(0);
  await page.setViewportSize({width:390,height:844});
  await expect(page.getByText("88%").first()).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  await page.screenshot({path:info.outputPath("lens-phone.png"),fullPage:true});
  step=2;
  await page.clock.fastForward(16000);
  await expect(page.getByText(/Refresh failed/)).toBeVisible();
  await expect(page.getByText("Forecast · 10:00–11:00 ET")).toHaveCount(0);
  step=3;
  await page.clock.fastForward(16000);
  await expect(page.getByText(/Review · Forecast window closed/)).toBeVisible();
  step=4;
  await page.clock.fastForward(61000);
  await expect(page.getByRole("status")).toContainText("Odds expired");
  await expect(page.getByText("No forecast to show.",{exact:false})).toBeVisible();
  await expect(page.getByText(/P\(move\)|Forecast · 10:00/)).toHaveCount(0);
  await expect(page.getByText(/Fixed Q4 2026 model/)).toBeVisible();
  await page.screenshot({path:info.outputPath("lens-expired.png"),fullPage:true});
});
