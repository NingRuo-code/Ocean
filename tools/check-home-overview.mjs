import assert from "node:assert/strict";
import {launchBrowser, waitFor} from "./lib/browser-driver.mjs";

const base = process.argv[2];
const browser = await launchBrowser(process.env.EDGE || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe");
const c = browser.cdp, errors = [];
c.onEvent(e => { if (e.method === "Runtime.exceptionThrown") errors.push(e.params.exceptionDetails.exception?.description); });
const click = selector => c.evaluate(`document.querySelector(${JSON.stringify(selector)}).click()`);
const expectCell = cell => waitFor(c,`document.querySelector('#homePickCell')?.textContent === '${cell} 格'`,20000);
async function selectArea(name,radius) {
  await click("#scopeShortcut");
  await waitFor(c,"document.querySelector('#scopeDialog').open");
  await c.evaluate(`(() => {
    const form=document.querySelector('#scopeForm'), f=form.elements;
    f.area.value=${JSON.stringify(name)}; f.area.dispatchEvent(new Event('change'));
    f.radius.value=${JSON.stringify(String(radius))}; form.requestSubmit();
  })()`);
}
try {
  await c.send("Runtime.enable"); await c.send("Page.enable");
  await c.send("Emulation.setDeviceMetricsOverride",{width:1440,height:900,deviceScaleFactor:1,mobile:false});
  await c.send("Page.navigate",{url:base+"/?day=2024-09-02&lon=119.125&lat=24.875&radius_km=50#home"});
  await expectCell(3331);
  assert.equal(await c.evaluate("document.querySelectorAll('.area-card,.home-features,.hero-actions .guide-link').length"),0);
  assert.ok(await c.evaluate("document.querySelector('.rail-guide').offsetWidth>0"));
  assert.equal((await fetch(base+"/ocean-guide.html")).status,200);
  await click("#homeOpenRegion");
  await waitFor(c,"location.hash==='#region' && document.querySelector('#region-result').textContent.includes('3331')",25000);
  await click('#navTop [data-view="home"]'); await expectCell(3331);
  await selectArea("main",50); await expectCell(6168);
  await waitFor(c,"location.hash==='#home' && document.querySelector('#homeDays [data-day=\"2024-09-02\"]').dataset.state==='measured'");
  const current = await fetch(base+"/api/effort-replay/2024-09-02?lon=124&lat=30&radius_km=50").then(r=>r.json());
  const number = await c.evaluate("document.querySelector('#homeDays [data-day=\"2024-09-02\"] .effort-reading').textContent");
  assert.equal(number,current.evidence.reported_hours.toLocaleString("zh-CN",{minimumFractionDigits:2,maximumFractionDigits:2}));
  await c.evaluate("const date=document.querySelector('#ctxDate');date.value='2024-01-26';date.dispatchEvent(new Event('change'));");
  await waitFor(c,"document.querySelector('#homePickLabel').textContent==='当前选区暂无推荐格'");
  await click("#homeChangeScope");
  assert.ok(await c.evaluate("document.querySelector('#scopeDialog').open && document.querySelector('#scopeForm').elements.lon.valueAsNumber===124"));
  await click("#scopeDialog [data-dismiss]");
  await selectArea("comparison",20);
  await waitFor(c,"location.hash==='#home' && document.querySelector('#ctxRadius').textContent==='20 km'");
  assert.equal(new URL(await c.evaluate("location.href")).searchParams.get("day"),"2024-01-26");
  await click('.hero-actions [data-go=map]');
  await waitFor(c,"location.hash==='#map' && document.querySelector('#ctxRadius').textContent==='20 km'");

  // Delay an old answer past a newer one even if the transport ignores cancellation.
  // Also check a failed read can be retried without changing the selection.
  await c.send("Page.addScriptToEvaluateOnNewDocument",{source:`{
    const realFetch=window.fetch;
    window.fetch=async (url,options)=>{
      if(!String(url).includes('/recommendation?')) return realFetch(url,options);
      if(window.failOnce){window.failOnce=false;return new Response('',{status:503});}
      if(String(url).includes('lon=119.125')) {
        const res=await realFetch(url,{...options,signal:undefined});
        await new Promise(resolve=>window.finishOld=resolve);return res;
      }
      return realFetch(url,options);
    };
  }`});
  await c.send("Page.navigate",{url:base+"/?day=2024-09-02&lon=119.125&lat=24.875&radius_km=50#home"});
  await waitFor(c,"typeof window.finishOld==='function'");
  await selectArea("main",50); await expectCell(6168);
  await c.evaluate("window.finishOld(); new Promise(r=>setTimeout(r,100))"); await expectCell(6168);
  await c.evaluate("window.failOnce=true");
  await selectArea("main",20);
  await waitFor(c,"!document.querySelector('#homeRetry').hidden && document.querySelector('#homePickCell').textContent===''");
  const retryResult=await fetch(base+"/api/classroom/dates/2024-09-02/recommendation?lon=124&lat=30&radius_km=20").then(r=>r.json());
  await click("#homeRetry"); await expectCell(retryResult.recommendation.cell);
  await c.send("Emulation.setDeviceMetricsOverride",{width:390,height:844,deviceScaleFactor:1,mobile:true});
  assert.ok(await c.evaluate("['#ctxDate','#scopeShortcut','#moreBtn'].every(s=>document.querySelector(s).offsetWidth>0) && !document.querySelector('.rail-guide').offsetWidth"));
  await click("#moreBtn");
  assert.ok(await c.evaluate("document.querySelector('#extraNav a[href=\"ocean-guide.html\"]').offsetWidth>0"));
  assert.deepEqual(errors,[]);
  console.log("Verified scope and date changes, both formal circles, empty selection, stale/error recovery, map, region and help.");
} finally { await browser.close(); }
