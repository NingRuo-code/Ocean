import assert from "node:assert/strict";
import {readFile, writeFile} from "node:fs/promises";
import {launchBrowser, waitFor} from "./lib/browser-driver.mjs";

const [base, reference, output, screenshot] = process.argv.slice(2);
const controls = JSON.parse(await readFile(reference,"utf8"));
const browser = await launchBrowser(process.env.EDGE_PATH || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe");
const c = browser.cdp;
const results = [];
try {
  await c.send("Page.enable");
  for(const [width,height] of [[1440,900],[1366,768]]) {
    await c.send("Emulation.setDeviceMetricsOverride",{width,height,deviceScaleFactor:1,mobile:false});
    for(const [day,area] of [["2024-07-18",0],["2024-07-18",2],["2024-07-18",3],
                              ["2024-02-29",0],["2024-12-31",0]]) {
      const [lon,lat,km]=controls.areas[area];
      const query=new URLSearchParams({day,lon,lat,radius_km:km,advice:"real"});
      await c.send("Page.navigate",{url:base+"/?"+query+"#history"});
      await waitFor(c,"document.querySelectorAll('#bars [title*=\"有效格心\"]').length===7 && !document.querySelector('[data-view=history].view').hidden",30000);
      const rows=await c.evaluate("[...document.querySelectorAll('#bars button')].map(b=>[b.dataset.day,b.lastElementChild.textContent,b.title])");
      assert.equal(rows.length,7);
      assert(rows.some(([iso])=>iso===day));
      for(const [iso,label,title] of rows) {
        const [total,valid,mean]=controls.days[iso][area];
        assert.equal(label,mean===null?"无有效格心":mean.toFixed(3));
        assert(title.includes("有效格心 "+valid+" / "+total));
      }
      if(screenshot && width===1440 && area===0 && day==="2024-07-18"){
        const png=await c.send("Page.captureScreenshot",{format:"png"});
        await writeFile(screenshot,Buffer.from(png.data,"base64"));
      }
      const [,value]=rows[0];
      await c.evaluate("document.querySelector('#bars button').click()");
      await waitFor(c,"location.hash==='#forecast' && document.getElementById('frontVal').textContent==="+JSON.stringify(value==="无有效格心"?value:value+" °C/100 km"));
      results.push({width,height,day,area,labels:rows.map(r=>r[1])});
    }
  }
  await writeFile(output,JSON.stringify({checks:results},null,2));
} finally {await browser.close();}
