import assert from "node:assert/strict";
import {readFile, writeFile} from "node:fs/promises";
import {dirname, join} from "node:path";
import {launchBrowser, waitFor} from "./lib/browser-driver.mjs";

const [base, output, countString, referencePath] = process.argv.slice(2);
const count = Number(countString);
const reference = referencePath ? JSON.parse(await readFile(referencePath,"utf8")) : null;
const publicDays = ["Q76","annual-regional-2024"].includes(reference?.authorization) ? reference.days : null;
const school = count===366 && reference && !publicDays ? reference.days : null;
assert.ok([1,2,3].includes(count) || school || (publicDays && Object.keys(publicDays).length===count));
const browser = await launchBrowser(process.env.EDGE_PATH || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",30000);
const c = browser.cdp, checks = [];
const el = name => "document.getElementById("+JSON.stringify("region-"+name)+")";
const control = name => el("controls")+".elements."+name;
async function change(name,value) {
  await c.evaluate(control(name)+".value="+JSON.stringify(value));
  await c.evaluate(control(name)+".dispatchEvent(new Event('change',{bubbles:true}))");
}
const ready = expression => waitFor(c,expression,25000);
const grid = cell => ready(el("result")+".textContent==='推荐格 "+cell+"'");
try {
  await c.send("Page.enable");
  for (const [width,height] of [[1440,900],[1366,768]]) {
    await c.send("Emulation.setDeviceMetricsOverride",{width,height,deviceScaleFactor:1,mobile:false});
    if (publicDays) await c.send("Storage.clearDataForOrigin",{origin:new URL(base).origin,storageTypes:"local_storage"});
    await c.send("Page.navigate",{url:base+"/"});
    const nav = "document.querySelector('button.ri[data-view=region]')";
    await ready("location.hash==='#home' && document.readyState==='complete' && typeof "+nav+"?.onclick==='function'");
    if (await c.evaluate("!!window.OceanPublicRegion")) {
      const {checkSharedChart}=await import("./check-shared-region-chart.mjs");
      checks.push(await checkSharedChart(c,{base,output,width,height,publicDays}));
      continue;
    }
    await c.evaluate(nav+".click()");
    await grid(3331);
    assert.match(await c.evaluate(el("hours")+".textContent"),/677\.80.+1032\.02/);
    await c.evaluate(el("locate")+".click()");
    await ready("!"+el("coordinates")+".hidden");
    await c.evaluate(el("detail")+".open=true");
    assert.equal(await c.evaluate(el("detail")+".querySelectorAll('tr').length"),7);
    assert.equal(await c.evaluate(control("day")+".options.length"),count);
    await change("area","main");await grid(6168);
    assert.match(await c.evaluate(el("hours")+".textContent"),/329\.06.+305\.53/);
    await change("area","free");await grid(3462);
    await change("area","comparison");await grid(3331);
    for(const [radius,n] of [["10",1],["100",31]]) {
      await change("radius",radius);
      await ready(el("detail")+".textContent.includes('圈内 "+n+" 个合格候选')");
    }
    await change("area","main");
    assert.equal(await c.evaluate(control("radius")+".value"),"50","A preset must return to 50 km");
    await grid(6168);
    await change("area","comparison");await grid(3331);
    if(count>=2){
      await c.evaluate(el("locate")+".click()");
      await change("day","2024-09-03");await grid(3332);
      await c.evaluate(el("action")+".value='cell'");
      await c.evaluate("(()=>{const m="+el("map")+",r=m.getBoundingClientRect();m.dispatchEvent(new MouseEvent('click',{clientX:r.left+r.width/2,clientY:r.top+r.height/2}));})()");
      await ready(el("inspect")+".querySelectorAll('tr').length===7");
      assert.match(await c.evaluate(el("inspect")+".textContent"),/海格 3331/,"Changing only the day preserves the view");
    }
    if(count>=3){await change("day","2024-08-31");await grid(3460);}
    if(count>=3){
      await change("day","2024-09-02");await grid(3331);
      await change("area","main");await grid(6168);
      await change("area","comparison");await grid(3331);
      await c.evaluate(el("action")+".value='cell'");
      await c.evaluate("(()=>{const m="+el("map")+",r=m.getBoundingClientRect();m.dispatchEvent(new MouseEvent('click',{clientX:r.left+r.width/2,clientY:r.top+r.height/2}));})()");
      await ready(el("inspect")+".querySelectorAll('tr').length===7");
      assert.match(await c.evaluate(el("inspect")+".textContent"),/海格 3460/);
      if(width===1440){
        const screenshot=await c.send("Page.captureScreenshot",{format:"png",captureBeyondViewport:false});
        await writeFile(join(dirname(output),"region-desktop.png"),Buffer.from(screenshot.data,"base64"));
      }
    }
    const annualDays = [];
    if (publicDays) {
      const all = Object.keys(publicDays).sort();
      assert.deepEqual(await c.evaluate("Array.from("+control("day")+".options,o=>o.value)"),all);
      const samples = all.filter((d,i)=>i===0 || d.slice(0,7)!==all[i-1].slice(0,7));
      for (const day of new Set([...samples,all.at(-1)])) {
        await change("day",day);
        await grid(publicDays[day].comparison);
        await ready(el("detail")+".textContent.includes("+JSON.stringify(day)+")");
        annualDays.push(day);
      }
      await change("day","2024-09-02");await grid(3331);
    }
    if (school) {
      for (const day of ["2024-01-01","2024-02-29","2024-06-30","2024-10-01","2024-12-31"]) {
        const row=school[day], best=row.circles[0].recommendation;
        await change("day",day);
        await grid(best.cell);
        await ready(el("detail")+".textContent.includes("+JSON.stringify(row.cutoff)+") && "+
          el("detail")+".textContent.includes("+JSON.stringify(day)+")");
        assert.match(await c.evaluate(el("hours")+".textContent"),new RegExp(best.forecast_hours.toFixed(2).replace(".","\\.")));
        annualDays.push(day);
      }
      await change("day","2024-09-02");await grid(3331);
    }
    assert.equal(await c.evaluate("document.documentElement.scrollWidth<=innerWidth"),true);
    checks.push({width,height,days:count,comparison:3331,main:6168,free:3462,radius_candidates:[1,31],history:7,inspected:count>=3?3460:null,...(school||publicDays?{annualDays}:{})});
  }
  await writeFile(output,JSON.stringify({utc:new Date().toISOString(),checks},null,2));
  console.log(checks);
} catch(error) {
  console.error(await c.evaluate("({view:location.hash, message:document.getElementById('region-result')?.textContent, days:document.querySelector('[name=day]')?.options?.length, details:document.getElementById('region-hours')?.textContent})"));
  throw error;
} finally {await browser.close();}
