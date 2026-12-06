import assert from "node:assert/strict";
import {writeFile} from "node:fs/promises";
import {launchBrowser, waitFor} from "./lib/browser-driver.mjs";

const [base, output, variant] = process.argv.slice(2);
const browser = await launchBrowser(process.env.EDGE || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", 30000);
const c = browser.cdp;
const requests = [], errors = [], results = [];
c.onEvent(e => {
  if (e.method === "Network.requestWillBeSent") requests.push(new URL(e.params.request.url));
  if (e.method === "Runtime.exceptionThrown") errors.push(e.params.exceptionDetails.exception?.description || e.params.exceptionDetails.text);
});
const run = code => c.evaluate(code);
const ready = code => waitFor(c,code,35000);
const query = "?day=2024-09-02&lon=119.125&lat=24.875&radius_km=";
const w = "document.getElementById('mapFrame')?.contentWindow";
const ctx = w+".OceanEmbedded.context()";
const svg = w+".document.getElementById('mapSvg')";
const form = "document.getElementById('scopeForm')";
async function open(view,km) {
  await c.send("Page.navigate",{url:base+"/"+(km ? query+km : "")+"#"+view});
  await ready("location.hash==='#"+view+"' && "+w+"?.OceanEmbedded && "+ctx+".day===document.getElementById('ctxDate').value");
  if (variant === "--toolbar") {
    const toolbar = await run(`(() => {
      const mode = document.querySelector(".topbar #region-action");
      const area = document.querySelector("#scopeShortcut");
      const choice = mode?.getBoundingClientRect(), button = area.getBoundingClientRect();
      return {
        sameRow: !!choice && choice.width > 0 && choice.right <= button.left &&
          Math.min(choice.bottom, button.bottom) > Math.max(choice.top, button.top),
        oldButton: !!document.getElementById("scopeToggle"),
        hasIcon: !!mode?.closest("label")?.querySelector("svg")
      };
    })()`);
    assert.deepEqual(toolbar, {sameRow:true, oldButton:false, hasIcon:true});
  }
}
async function rings(km) {
  await ready(ctx+".radius==="+km+" && "+svg+".querySelector('path[data-selected=true]')?.dataset.radiusKm==='"+km+"'");
  const values = await run("[..."+svg+".querySelectorAll('path[data-radius-km]')].map(el=>[+el.dataset.radiusKm,el.dataset.selected,el.getBBox().width])");
  assert.deepEqual(values.map(r=>r[0]),[...new Set([20,50,100,km])]);
  assert.deepEqual(values.filter(r=>r[1]==="true").map(r=>r[0]),[km]);
  assert.ok(values[0][2]>0 && values[0][2]<values[1][2] && values[1][2]<values[2][2]);
  assert.deepEqual(await run("[..."+svg+".querySelectorAll('text[data-radius-label]')].map(t=>t.textContent)"),values.map(r=>r[0]+" km"));
}
async function dialog() {
  await run("document.querySelector('#scopeShortcut, #scopeToggle').click()");
  await ready("document.getElementById('scopeDialog').open");
  assert.deepEqual(await run("[..."+form+".elements.radius.options].filter(o=>!o.hidden).map(o=>+o.value)"),[20,50,100]);
}
async function pick(km) {
  await dialog();
  await run(form+".elements.radius.value='"+km+"';"+form+".requestSubmit()");
  await rings(km);
}
async function point() {
  const pos = await run("(()=>{const f=document.querySelector('#mapFrame'),m=f.contentDocument.querySelector('#map'),r=m.getBoundingClientRect(),b=f.getBoundingClientRect();return {x:b.x+f.clientLeft+r.x+.67*r.width,y:b.y+f.clientTop+r.y+.48*r.height}})()");
  const old = await run(ctx);
  for (const type of ["mouseMoved","mousePressed","mouseReleased"]) await c.send("Input.dispatchMouseEvent",{type,button:type==="mouseMoved"?"none":"left",clickCount:type==="mouseMoved"?0:1,...pos});
  await ready(ctx+".lon!=="+old.lon+" && Number(new URLSearchParams(location.search).get('lon'))==="+ctx+".lon");
  await rings(old.radius);
}
try {
  await c.send("Page.enable");await c.send("Runtime.enable");await c.send("Network.enable");
  const release = await (await fetch(base+"/api/health")).json();
  for(const [width,height] of [[1440,900],[1366,768],[390,844]]){
    await c.send("Emulation.setDeviceMetricsOverride",{width,height,deviceScaleFactor:1,mobile:width<500});
    // Isolate first-visit defaults from the preceding viewport.
    await c.send("Storage.clearDataForOrigin",{origin:new URL(base).origin,storageTypes:"local_storage"});
    await open("map");await rings(50);
    await open("map",50);
    for(const km of [20,100,50]) await pick(km);
    await point();
    await open("region",50);
    const cases=[];
    for(const km of [20,50,100]){
      const from=requests.length;
      await pick(km);
      const suffix="?lon=119.125&lat=24.875&radius_km="+km;
      const rec = await (await fetch(base+"/api/classroom/dates/2024-09-02/recommendation"+suffix)).json();
      await ready("document.querySelector('#region-result').textContent==='推荐格 "+rec.recommendation.cell+"' && document.querySelector('#region-detail').textContent.includes('圈内 "+rec.eligible_count+" 个')");
      const hit=(path)=>requests.slice(from).some(u=>u.pathname.endsWith(path)&&u.searchParams.get("radius_km")===String(km));
      assert.ok(hit("/recommendation") && hit("/effort-replay/2024-09-02"));
      assert.ok(rec.recommendation.distance_km<=km);
      cases.push({km,candidates:rec.eligible_count,cell:rec.recommendation.cell});
    }
    assert.ok(cases[0].candidates<cases[1].candidates && cases[1].candidates<cases[2].candidates);
    await point();
    for(const [view,legacy] of [["map",10],["region",30]]){
      await open(view,legacy);await rings(legacy);await dialog();
      assert.equal(await run(form+".elements.radius.value"),String(legacy));
      await run(form+".requestSubmit()");await rings(legacy);
      await pick(20);
    }
    results.push({width,height,cases});
  }
  assert.deepEqual(errors,[]);
  await writeFile(output,JSON.stringify({release:release.data_version,checkedAt:new Date().toISOString(),results,errors},null,2)+"\n");
  console.log(JSON.stringify(results));
} finally {await browser.close();}
