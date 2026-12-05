import assert from "node:assert/strict";
import {writeFile} from "node:fs/promises";
import {launchBrowser, waitFor} from "./lib/browser-driver.mjs";

const [base, expectedRelease, output] = process.argv.slice(2);
const paused = ["ai", "evidence", "cases", "status"];
const query = "?day=2024-09-02&lon=119.125&lat=24.875&radius_km=50";
const browser = await launchBrowser(process.env.EDGE_PATH || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", 30000);
const c = browser.cdp;
const errors = [];
const checks = [];
c.onEvent(event => {
  if (event.method === "Runtime.exceptionThrown") errors.push(event.params.exceptionDetails.text);
});

const ready = expression => waitFor(c, expression, 30000);
async function open(path, view) {
  await c.send("Page.navigate", {url: base + path});
  await ready("location.hash === '#" + view + "' && document.querySelector('.ri[aria-current=page]')?.dataset.view === '" + view + "'");
}
async function click(selector) {
  const rect = await c.evaluate(`(() => {
    const r = document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect();
    return {x: r.x + r.width / 2, y: r.y + r.height / 2};
  })()`);
  await c.send("Input.dispatchMouseEvent", {type:"mousePressed", button:"left", clickCount:1, ...rect});
  await c.send("Input.dispatchMouseEvent", {type:"mouseReleased", button:"left", clickCount:1, ...rect});
}
try {
  await c.send("Page.enable");
  await c.send("Runtime.enable");
  for (const [width,height] of [[1440,900],[390,844]]) {
    await c.send("Emulation.setDeviceMetricsOverride", {width,height,deviceScaleFactor:1,mobile:width < 500});
    await open("/" + query, "home");
    assert.equal(await c.evaluate("fetch('/api/release').then(r=>r.json()).then(v=>v.release_id)"), expectedRelease);
    const nav = await c.evaluate("[...document.querySelectorAll('.ri[data-view]')].map(b=>b.dataset.view)");
    assert.deepEqual(nav, ["home","map","region","forecast","history","data","user"]);
    assert.deepEqual(await c.evaluate("[...document.querySelectorAll('.home-features button')].map(b=>b.dataset.go)"), ["map","forecast"]);
    let more;
    if (width < 500) {
      await click("#moreBtn");
      await ready("document.getElementById('moreDialog').open");
      more = await c.evaluate("[...document.querySelectorAll('#extraNav button')].map(b=>b.textContent)");
      assert.deepEqual(more.slice(0,-1), ["区域预测","历史","数据说明"]);
      await click("#extraNav button:nth-child(3)");
    } else {
      await click("#railToggle");
      await click('.ri[data-view="data"]');
    }
    await ready("location.hash==='#data' && !document.querySelector('section[data-view=data]').hidden");
    const sources = await c.evaluate("[...document.querySelectorAll('section[data-view=data] .card b')].map(el=>el.textContent)");
    assert.deepEqual(sources, ["锋面强度","表观捕捞活动","海表水温","底图"]);
    for (const key of paused) {
      await open("/" + query + "#" + key, "home");
      assert.equal(await c.evaluate("new URLSearchParams(location.search).get('day')"), "2024-09-02");
      assert.ok(await c.evaluate("document.querySelectorAll('section.view:not([hidden])').length === 1"));
      assert.ok(await c.evaluate("!document.querySelector('.module-host iframe')"));
    }
    await open("/prototype-fishing.html" + query + "&embedded=cases", "home");
    await open("/prototype-fishing.html#ownerRuns", "home");
    await open("/" + query + "#region", "region");
    await ready("document.getElementById('region-result').textContent==='推荐格 3331'");
    checks.push({width, height, nav, more, sources, oldLinksToHome:paused, comparisonCell:3331});
  }
  assert.deepEqual(errors, []);
  const receipt = {release:expectedRelease, checkedAt:new Date().toISOString(), checks, errors};
  await writeFile(output, JSON.stringify(receipt,null,2));
  console.log(JSON.stringify(receipt));
} finally {
  await browser.close();
}
