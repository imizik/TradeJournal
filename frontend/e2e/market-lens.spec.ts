import { expect, test } from "@playwright/test";

const bars = Array.from({length: 6}, (_,i) => [100+i+(i%2?0.6:-0.6), 101+i, 99+i, 100+i, 5000+i*100]);
const score = { move: 0.74, both: 0.46, volume: 1.23 };
const morning = {
  now:"2026-12-14T10:17:00-05:00", session:"2026-12-14", delayed:true, state:"active",
  symbols:["NVDA","AMD"],
  panels:{3:{NVDA:score,AMD:score},6:{NVDA:score,AMD:{...score,move:0.88}}},
  bars:{NVDA:bars,AMD:bars,SPY:bars,QQQ:bars},
};

test("Market Lens distinguishes desk quotes from delayed checkpoints and drops failed snapshots", async ({page}, info)=>{
  await page.setViewportSize({width:1440,height:960});
  await page.clock.install();
  let step=0;
  await page.route("**/api/backend/copilot/desk/ticks?*", route=>route.fulfill({json:{
    state:"ok", poll_seconds:5, rows:{NVDA:{last:111.1,at:Date.now()/1000}},
  }}));
  await page.route("**/api/backend/market-context/lens",route=>{
    if(step===2)return route.abort();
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
});
