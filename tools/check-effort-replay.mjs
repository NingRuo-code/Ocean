import assert from "node:assert/strict";
import {writeFile} from "node:fs/promises";
import {dirname, join} from "node:path";
import {launchBrowser, waitFor} from "./lib/browser-driver.mjs";

const [base, output, mode] = process.argv.slice(2);
const annual = mode === "--annual";
const browser = await launchBrowser(process.env.EDGE_PATH || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe");
const c = browser.cdp;
const results = [];
const weekly = ["300.05","657.77","1,275.07","1,829.85","1,252.80","1,173.06","1,070.84"];
const view = id => "document.getElementById(" + JSON.stringify(id) + ")";
const ready = expr => waitFor(c, expr, 30000);
try {
  await c.send("Page.enable");
  for (const [width, height] of [[1440,900], [1366,768]]) {
    await c.send("Emulation.setDeviceMetricsOverride", {width,height,deviceScaleFactor:1,mobile:false});
    await c.send("Page.navigate", {url:base + "/?day=2024-08-22&lon=124&lat=30&radius_km=20#forecast"});
    await ready(view("vText") + "?.textContent.includes('300.05 船·小时')");
    assert.match(await c.evaluate(view("vReason") + ".textContent"), /602 个格有记录，其中 259 个记录为零.*650 个格无记录/);
    assert.match(await c.evaluate(view("frontVal") + ".textContent"), /0\.933/);
    if (width === 1440) {
      const screenshot = await c.send("Page.captureScreenshot", {format:"png",captureBeyondViewport:false});
      await writeFile(join(dirname(output),"effort-replay-desktop.png"),Buffer.from(screenshot.data,"base64"));
    }
    for (const [i, hours] of weekly.entries()) {
      await c.evaluate("document.querySelector('#days [data-day=\"2024-08-" + (22+i) + "\"]').click()");
      await ready(view("vText") + ".textContent.includes(" + JSON.stringify(hours + " 船·小时") + ")");
    }
    await c.evaluate("document.querySelector('#days [data-day=\"2024-08-22\"]').click()");
    await ready(view("vText") + ".textContent.includes('300.05')");
    await c.evaluate("document.querySelector('button.ri[data-view=map]').click()");
    const frame = view("mapFrame") + ".contentDocument";
    const label = frame + "?.getElementById('loadStatusText')?.textContent";
    await ready(label + "?.includes('圈内归档 300.05 船·小时')");
    await ready(label + "?.includes('日资料：就绪') && " + label + ".includes('视野：') && !" + label + ".includes('加载中')");
    assert.doesNotMatch(await c.evaluate(label), /整日缺资料/);
    await ready(frame + "?.getElementById('retryData')?.hidden");
    const mapLabel = await c.evaluate(label);
    const gridCalls = await c.evaluate(view("mapFrame") + ".contentWindow.performance.getEntriesByType('resource').filter(e=>new URL(e.name).pathname.startsWith('/api/fishing/')).length");
    assert.equal(gridCalls, 0);
    await c.send("Page.navigate", {url: base + "/?day=2024-08-27&lon=124&lat=30&radius_km=10#forecast"});
    const radiusVerdict = annual ? "圈内没有 0.25° 海格格心" : "所选范围暂无公开汇总";
    await ready(view("vText") + "?.textContent.includes(" + JSON.stringify(radiusVerdict) + ")");
    assert.doesNotMatch(await c.evaluate(view("vText")+".textContent"), /1,173/);
    await c.send("Page.navigate", {url:base+"/prototype-fishing.html?day=2024-08-22&lon=124&lat=30&radius_km=20&advice=real#prediction"});
    await ready(view("adviceVerdict") + "?.textContent.includes('300.05 船·小时')");
    assert.match(await c.evaluate(view("adviceEvidenceLink")+".href"), /day=2024-08-22.*#forecast$/);
    await c.send("Page.navigate", {url:base+"/?day=2024-10-17&lon=122.625&lat=39.375&radius_km=10#forecast"});
    await ready(view("vText") + "?.textContent.includes('0.0008 船·小时')");
    assert.equal(await c.evaluate("document.documentElement.scrollWidth<=innerWidth"), true);
    const annualDates = [];
    if (annual) {
      await c.send("Page.navigate", {url:base+"/?day=2024-02-29&lon=124&lat=30&radius_km=20#forecast"});
      for (const day of ["2024-02-29","2024-03-01","2024-07-01","2024-12-31","2024-01-01"]) {
        await ready(view("ctxDate")+"?.value && document.querySelector('#days [data-day]')");
        await c.evaluate("(()=>{const e="+view("ctxDate")+";e.value="+JSON.stringify(day)+";e.dispatchEvent(new Event('change'))})()");
        const selector = "#days [aria-checked=true][data-day='"+day+"']";
        await ready("document.querySelector("+JSON.stringify(selector)+") && !"+view("verdictLine")+
          ".hasAttribute('aria-busy')");
        assert.equal(await c.evaluate("new URL(location.href).searchParams.get('day')"),day);
        assert.deepEqual(await c.evaluate("["+view("ctxDate")+".min,"+view("ctxDate")+".max]"),["2024-01-01","2024-12-31"]);
        const d = await c.evaluate("[...document.querySelectorAll('#days [data-day]')].map(n=>n.dataset.day)");
        assert.equal(d.length,7);
        assert(d.every(iso=>iso.startsWith("2024-")) && d.includes(day));
        const expected = await (await fetch(base+"/api/effort-replay/"+day)).json();
        await ready(view("vText")+".textContent.includes("+JSON.stringify(expected.verdict)+")");
        annualDates.push({day,first:d[0],last:d[6],hours:expected.evidence.reported_hours});
        if(day==="2024-02-29" && width===1440) {
          const shot=await c.send("Page.captureScreenshot",{format:"png",captureBeyondViewport:false});
          await writeFile(join(dirname(output),"annual-effort-leap-day.png"),Buffer.from(shot.data,"base64"));
        }
        if(day==="2024-02-29") {
          await c.evaluate("document.querySelector('button.ri[data-view=map]').click()");
          await ready(label+"?.includes('海况图层：当日暂无资料') && "+label+".includes('圈内归档 1,406.62 船·小时')");
          await ready(frame+"?.getElementById('retryData')?.hidden");
          assert.doesNotMatch(await c.evaluate(label),/整日缺资料/);
          await c.evaluate("document.querySelector('button.ri[data-view=forecast]').click()");
          await ready(view("vText")+".textContent.includes('1,406.62')");
        }
      }
    }
    results.push({width,height,weekly,mapLabel,gridCalls,changed_radius:annual?"no_grid_center":"fixed_circle_only",legacy_link:true,small_positive:0.0008,annualDates});
  }
  await writeFile(output,JSON.stringify({utc:new Date().toISOString(),checks:results},null,2));
} catch (err) {
  console.error(await c.evaluate("({url:location.hash,verdict:document.getElementById('vText')?.textContent,map:document.getElementById('mapFrame')?.contentDocument?.getElementById('loadStatusText')?.textContent})"));
  throw err;
} finally { await browser.close(); }
