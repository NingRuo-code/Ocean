import assert from "node:assert/strict";
import {writeFile} from "node:fs/promises";
import {launchBrowser, waitFor} from "./lib/browser-driver.mjs";

const [base, output] = process.argv.slice(2);
const browser = await launchBrowser(process.env.EDGE || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", 30000);
const c = browser.cdp;
const errors = [], checks = [];
c.onEvent(e => { if (e.method === "Runtime.exceptionThrown") errors.push(e.params.exceptionDetails.exception?.description || e.params.exceptionDetails.text); });
const ready = expr => waitFor(c, expr, 35000);
const query = "?day=2024-08-22&lon=124&lat=30&radius_km=20";
async function open(path) {
  await c.send("Page.navigate", {url:base + "/" + path});
  await ready("document.querySelector('.ri[aria-current=page]') !== null");
}
async function click(selector) {
  const pos = await c.evaluate(`(() => {
    const el=document.querySelector(${JSON.stringify(selector)});
    el.scrollIntoView({block:"center",inline:"nearest"});
    const r=el.getBoundingClientRect(); const x=r.x+r.width/2, y=r.y+r.height/2; if(!el.contains(document.elementFromPoint(x,y))) throw Error("Hit outside control "+el.outerHTML+" at "+x+","+y+" actual "+document.elementFromPoint(x,y)?.outerHTML.slice(0,120)); return {x,y};
  })()`);
  for (const type of ["mousePressed","mouseReleased"]) await c.send("Input.dispatchMouseEvent", {type,button:"left",clickCount:1,...pos});
}
try {
  await c.send("Page.enable");
  await c.send("Runtime.enable");
  const release = await (await fetch(base+"/api/release")).json();
  for (const [width,height] of [[1440,900],[1366,768],[390,844]]) {
    await c.send("Emulation.setDeviceMetricsOverride",{width,height,deviceScaleFactor:1,mobile:width<500});
    await open(query+"#home");
    await ready("document.querySelector('#homeDays [data-day]')");
    assert.deepEqual(await c.evaluate("[...document.querySelectorAll('#navTop [data-view]')].map(e=>e.dataset.view)"),["home","map","region","forecast"]);
    assert.equal(await c.evaluate("document.querySelector('[data-view=forecast]').getAttribute('aria-label')"),"数据回放");
    if (await c.evaluate("document.body.classList.contains('ocean-clear-copy')")) {
      assert.deepEqual(await c.evaluate("[...document.querySelectorAll('.home-features [data-go]')].map(el=>el.dataset.go)"),["map","region","forecast"]);
      assert.equal(await c.evaluate("document.querySelector('.home-features [data-go=forecast] h3').textContent"),"数据回放");
      assert.ok(await c.evaluate("document.querySelector('.hero-actions .guide-link')?.href.endsWith('ocean-guide.html')"));
    }
    await click('#homeDays [data-day="2024-08-22"]');
    await ready("location.hash === '#forecast' && !document.querySelector('.replay').hidden && document.getElementById('vText').textContent.includes('300.05')");
    await ready("document.getElementById('frontWeekSummary').textContent.includes('7/7')");
    const front = await c.evaluate("document.getElementById('frontVal').textContent");
    assert.match(front,/0\.933/);
    assert.equal(await c.evaluate("document.getElementById('replaySources').open"),false);
    assert.equal(await c.evaluate("document.documentElement.scrollWidth>innerWidth"),false);
    await click('#weekFront [data-day="2024-08-24"]');
    await ready("location.hash === '#forecast' && document.getElementById('ctxDate').value === '2024-08-24'");
    const next = await (await fetch(base+"/api/effort-replay/2024-08-24?lon=124&lat=30&radius_km=20")).json();
    await ready("document.getElementById('vText').textContent === "+JSON.stringify(next.verdict));
    await click('section.replay [data-go=map]');
    await ready("location.hash==='#map' && document.getElementById('mapFrame').contentWindow.OceanEmbedded");
    assert.equal(await c.evaluate("new URLSearchParams(location.search).get('day')"),"2024-08-24");
    await c.evaluate("history.back()");
    await ready("location.hash==='#forecast' && document.getElementById('replayScopeText').textContent.includes('2024-08-24 · 124°E 30°N · 20 km')");
    await open(query+"#history");
    await ready("!document.querySelector('.replay').hidden && document.getElementById('ctxDate').value==='2024-08-22'");
    await open(query+"#data");
    await ready("document.getElementById('replaySources').open && !document.querySelector('.replay').hidden");
    assert.equal(await c.evaluate("document.querySelectorAll('#replaySources .source-list a[href^=https]').length"),4);
    await click("#replayScope");
    await ready("document.getElementById('scopeDialog').open");
    await c.evaluate("var f=document.getElementById('scopeForm'); f.elements.lon.value=149.875;f.elements.lat.value=44.875;f.elements.radius.value=10;f.requestSubmit()");
    await ready("document.getElementById('vText').textContent.includes('覆盖未知')");
    await open("?day=2024-08-22&lon=118.125&lat=37.875&radius_km=10#forecast");
    await ready("document.getElementById('vText').textContent === '有记录，0.00 船·小时'");
    assert.equal(await c.evaluate("document.querySelector('#weekEffort [aria-pressed=true]').textContent"),"0.00");
    checks.push({width,height,day:"2024-08-22",effort:300.05,front,selectedDay:"2024-08-24",observedZero:"118.125E 37.875N 10 km",unknownCoverage:"149.875E 44.875N 10 km",bookmarks:["history","data"]});
  }
  assert.deepEqual(errors,[]);
  await writeFile(output,JSON.stringify({release:release.release_id,checkedAt:new Date().toISOString(),checks,errors},null,2)+"\n");
  console.log("Verified "+checks.length+" viewports, seven-day replay, scope, bookmarks and chart return.");
} catch (error) {
  console.error(await c.evaluate("({url:location.href,date:document.getElementById('ctxDate').value, scope:document.getElementById('replayScopeText').textContent, focus:document.activeElement.outerHTML.slice(0,260)})"),errors);
  console.error(await c.evaluate("(()=>{let e=document.querySelector('#weekFront button');const a=[];while(e){a.push([e.tagName,e.className,e.hidden,getComputedStyle(e).display,e.offsetWidth]);e=e.parentElement};return a})()"));
  throw error;
} finally { await browser.close(); }
