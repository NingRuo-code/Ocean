import assert from "node:assert/strict";
import {launchBrowser, waitFor} from "./lib/browser-driver.mjs";

const base = process.argv[2];
const browser = await launchBrowser(process.env.EDGE || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe");
const c = browser.cdp, errors = [], queries = [], researchFrames = [];
c.onEvent(event => {
  if (event.method === "Runtime.exceptionThrown") errors.push(event.params.exceptionDetails.exception?.description);
  if (event.method === "Network.requestWillBeSent" && new URL(event.params.request.url).searchParams.get("embedded") === "user") {
    researchFrames.push(event.params.request.url);
  }
  if (event.method === "Network.requestWillBeSent" && new URL(event.params.request.url).pathname.endsWith("/recommendation")) {
    queries.push(new URL(event.params.request.url));
  }
});
const click = selector => c.evaluate(`document.querySelector(${JSON.stringify(selector)}).click()`);
const ready = "document.querySelectorAll('#homeDays [data-state=measured]').length===7";
async function home() {
  await click('#navTop [data-view="home"]');
  await waitFor(c, "location.hash==='#home' && " + ready);
}
async function selectArea(name, radius) {
  await click("#scopeShortcut");
  await waitFor(c,"document.querySelector('#scopeDialog').open");
  await c.evaluate(`(() => {
    const form=document.querySelector('#scopeForm'), f=form.elements;
    f.area.value=${JSON.stringify(name)}; f.area.dispatchEvent(new Event('change'));
    f.radius.value=${JSON.stringify(String(radius))}; form.requestSubmit();
  })()`);
}

try {
  for (const domain of ["Runtime","Page","Network"]) await c.send(domain+".enable");
  await c.send("Emulation.setDeviceMetricsOverride",{width:1440,height:900,deviceScaleFactor:1,mobile:false});
  await c.send("Page.navigate",{url:base+"/?day=2024-09-02&lon=119.125&lat=24.875&radius_km=50#home"});
  await waitFor(c,ready,20000);
  const texts=await c.evaluate("[...document.querySelectorAll('.overview-card')].map(b=>b.querySelector('.card-title').textContent)");
  assert.deepEqual(texts,["查看区域预测","打开海图","AI 分析"]);
  assert.equal(await c.evaluate("document.querySelectorAll('#homePick,.area-card,.home-features,.hero-actions').length"),0);
  assert.ok(await c.evaluate("document.querySelector('.rail-guide').offsetWidth>0"));
  assert.equal((await fetch(base+"/ocean-guide.html")).status,200);
  const rects = () => c.evaluate("[...document.querySelectorAll('.overview-card')].map(b=>b.getBoundingClientRect().toJSON())");
  const desktop = await rects();
  assert.equal(desktop[0].y,desktop[1].y);
  assert.ok(desktop[0].height>=150 && desktop[1].left>desktop[0].right);
  assert.ok(desktop[2].top>desktop[0].bottom);
  assert.equal(desktop[2].left,desktop[0].left);
  assert.equal(desktop[2].right,desktop[1].right);
  assert.equal(queries.length,0);

  // Clicking the card background outside its text opens the selected region.
  const mouse={x:desktop[0].right-14,y:desktop[0].top+12,button:"left",clickCount:1};
  await c.send("Input.dispatchMouseEvent",{type:"mousePressed",...mouse});
  await c.send("Input.dispatchMouseEvent",{type:"mouseReleased",...mouse});
  await waitFor(c,"location.hash==='#region' && document.querySelector('#region-result').textContent.includes('3331')",25000);
  assert.ok(queries.length>0);
  const before=queries.length;
  await home(); await selectArea("main",50);
  await waitFor(c,"location.hash==='#home' && new URLSearchParams(location.search).get('lon')==='124' && "+ready);
  const number=await c.evaluate("document.querySelector('#homeDays [data-day=\"2024-09-02\"] .effort-reading').textContent");
  const data=await fetch(base+"/api/effort-replay/2024-09-02?lon=124&lat=30&radius_km=50").then(r=>r.json());
  assert.equal(number,data.evidence.reported_hours.toLocaleString("zh-CN",{minimumFractionDigits:2,maximumFractionDigits:2}));
  assert.equal(queries.length,before);
  await click('.overview-card[data-go=region] .card-description');
  await waitFor(c,"location.hash==='#region' && document.querySelector('#region-result').textContent.includes('6168')");
  await home();

  const onHome=queries.length;
  await c.evaluate("const date=document.querySelector('#ctxDate');date.value='2024-08-22';date.dispatchEvent(new Event('change'));");
  await waitFor(c,"document.querySelector('#homeDays [data-day=\"2024-08-22\"]')?.dataset.state==='measured'");
  await selectArea("main",20);
  await waitFor(c,"document.querySelector('#ctxRadius').textContent==='20 km' && "+ready);
  assert.equal(queries.length,onHome);
  await c.send("Emulation.setDeviceMetricsOverride",{width:390,height:844,deviceScaleFactor:1,mobile:true});
  const mobile = await rects();
  assert.equal(mobile[0].x,mobile[1].x);
  assert.ok(mobile[1].top>mobile[0].bottom && mobile[1].right<=390);
  assert.ok(mobile[2].top>mobile[1].bottom && mobile[2].right<=390);
  await click('.overview-card[data-go=ai] .card-description');
  await waitFor(c,"location.hash==='#ai' && document.querySelector('#ai-question').offsetWidth>0");
  assert.equal(await c.evaluate("document.querySelector('#ctxDate').value"),"2024-08-22");
  assert.equal(await c.evaluate("document.querySelector('#ctxRadius').textContent"),"20 km");
  const aiScope = new URL(await c.evaluate("location.href")).searchParams;
  for(const [key,value] of Object.entries({day:"2024-08-22",lon:"124",lat:"30",radius_km:"20"})) assert.equal(aiScope.get(key),value);
  await c.evaluate("history.back()");
  await waitFor(c,"location.hash==='#home' && "+ready);
  await c.evaluate("document.querySelector('.overview-card[data-go=map]').focus()");
  await c.send("Input.dispatchKeyEvent",{type:"keyDown",key:"Enter",code:"Enter",text:"\r",windowsVirtualKeyCode:13});
  await c.send("Input.dispatchKeyEvent",{type:"keyUp",key:"Enter",code:"Enter",windowsVirtualKeyCode:13});
  await waitFor(c,"location.hash==='#map'");
  const target = new URL(await c.evaluate("location.href"));
  for(const [k,v] of Object.entries({day:"2024-08-22",lon:"124",lat:"30",radius_km:"20"})) assert.equal(target.searchParams.get(k),v);
  await click("#moreBtn");
  assert.ok(await c.evaluate("document.querySelector('#extraNav a[href=\"ocean-guide.html\"]').offsetWidth>0"));
  await click('#moreDialog [data-dismiss]');
  for (const width of [390,1440]) {
    await c.send("Emulation.setDeviceMetricsOverride",{width,height:900,deviceScaleFactor:1,mobile:width===390});
    const accountButton = '.rail button[aria-label="账号"]';
    assert.ok(await c.evaluate(`document.querySelector('${accountButton}').offsetWidth>0`));
    await click(accountButton);
    await waitFor(c,"location.hash==='#user' && document.querySelector('.account-login:disabled')?.offsetWidth>0");
    assert.equal(await c.evaluate("document.querySelector('#crumbView').textContent.trim()"),"/ 账号");
    assert.equal(await c.evaluate("document.querySelector('.account-view').innerText.replace(/\\s/g,'')"),"账号登录开发中");
    assert.equal(await c.evaluate("document.querySelectorAll('.account-view iframe,.account-view input,#personalServiceLink').length"),0);
    await home();
  }
  await c.send("Page.navigate",{url:base+"/#user"});
  await waitFor(c,"document.querySelector('.account-login:disabled')?.offsetWidth>0");
  assert.deepEqual(researchFrames,[]);
  assert.deepEqual(errors,[]);
  console.log("Verified all three overview cards, desktop/phone layout, AI scope and back navigation, zero home recommendation queries and region results 3331/6168.");
} finally { await browser.close(); }
