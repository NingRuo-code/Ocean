import assert from "node:assert/strict";
import {mkdir, writeFile} from "node:fs/promises";
import {join} from "node:path";
import {launchBrowser, waitFor} from "./lib/browser-driver.mjs";

const [base, output] = process.argv.slice(2);
const entry = new URL("/?day=2024-08-20&lon=124.3485&lat=29.8266&radius_km=50#home", base);
await mkdir(output, {recursive: true});
const browser = await launchBrowser(process.env.EDGE || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe");
const c = browser.cdp;
const errors = [];
c.onEvent(event => {
  if (event.method === "Runtime.exceptionThrown") errors.push(event.params.exceptionDetails.exception?.description || event.params.exceptionDetails.text);
});
const ready = "document.querySelectorAll('#homeDays [data-state=measured]').length === 7";
const readings = () => c.evaluate(`[...document.querySelectorAll('#homeDays button')].map(b => ({
  date:b.dataset.day, value:b.querySelector('.effort-reading').textContent, width:b.clientWidth,
  height:b.clientHeight, percent:parseFloat(b.style.getPropertyValue('--effort-size')),
  current:b.getAttribute('aria-current'), name:b.getAttribute('aria-label')
}))`);
try {
  await c.send("Runtime.enable");
  await c.send("Page.enable");
  await c.send("Emulation.setDeviceMetricsOverride", {width:1440,height:900,deviceScaleFactor:1,mobile:false});
  await c.send("Page.navigate", {url:entry.href});
  await waitFor(c, ready, 30000);
  const days = await readings();
  const api = new URLSearchParams(entry.search);
  api.delete("day");
  const expected = await Promise.all(days.map(async ({date}) => {
    const r = await fetch(new URL("/api/effort-replay/"+date+"?"+api, base));
    assert.equal(r.status, 200);
    return (await r.json()).evidence.reported_hours;
  }));
  for (const [i, day] of days.entries()) {
    assert.equal(day.value, expected[i].toLocaleString("zh-CN",{minimumFractionDigits:2,maximumFractionDigits:2}));
    assert.ok(Math.abs(day.percent - expected[i] / Math.max(...expected) * 100) < 0.001);
    assert.equal(day.current, day.date === "2024-08-20" ? "date" : null);
    assert.ok(day.name.includes(day.date) && day.name.includes("船·小时"));
  }
  for (const [width,height,theme] of [[1440,900,"dark"],[1366,768,"light"],[390,844,"dark"]]) {
    await c.send("Emulation.setDeviceMetricsOverride",{width,height,deviceScaleFactor:1,mobile:width<600});
    await c.evaluate(`if(document.documentElement.dataset.theme!==${JSON.stringify(theme)})document.querySelector('#themeBtn').click();
      document.querySelector('.effort-week').scrollIntoView({block:'center',behavior:'instant'})`);
    const layout = await c.evaluate(`(()=>{
      const card=document.querySelector('.effort-week'), buttons=[...card.querySelectorAll('button')];
      return {cols:getComputedStyle(document.querySelector('#homeDays')).gridTemplateColumns.split(' ').length,
        unitCopies:card.innerText.split('船·小时').length-1,
        fits:buttons.every(b=>b.scrollWidth <= b.clientWidth+1 && b.offsetWidth>=32 && b.offsetHeight>=32),
        overflow:card.scrollWidth>card.clientWidth+1, theme:document.documentElement.dataset.theme};
    })()`);
    assert.deepEqual(layout,{cols:width<600?1:7,unitCopies:1,fits:true,overflow:false,theme});
    const shot=await c.send("Page.captureScreenshot",{format:"png"});
    await writeFile(join(output,`overview-${width}-${theme}.png`),Buffer.from(shot.data,"base64"));
  }
  await c.evaluate("document.querySelector('#homeDays [data-day=\"2024-08-17\"]').focus()");
  await c.send("Input.dispatchKeyEvent",{type:"keyDown",key:"Enter",code:"Enter",text:"\r",unmodifiedText:"\r",windowsVirtualKeyCode:13});
  await c.send("Input.dispatchKeyEvent",{type:"keyUp",key:"Enter",code:"Enter",windowsVirtualKeyCode:13});
  await waitFor(c,"location.hash==='#forecast' && document.querySelector('#ctxDate').value==='2024-08-17'");
  const target = new URL(await c.evaluate("location.href"));
  for(const key of ["lon","lat","radius_km"]) assert.equal(target.searchParams.get(key),entry.searchParams.get(key));
  await c.evaluate("document.querySelector('#navTop [data-view=home]').click()");
  await waitFor(c,ready+" && document.querySelector('#homeDays [aria-current=date]').dataset.day==='2024-08-17'");

  // Feed known boundary states through the same reader and UI as the live totals above.
  await c.send("Page.addScriptToEvaluateOnNewDocument",{source:`{
    const realFetch=window.fetch;
    window.fetch=async (...args)=>{
      const res=await realFetch(...args);
      const path=new URL(res.url).pathname;
      if(!path.startsWith('/api/effort-replay/')) return res;
      const day=path.slice(-2);
      if(day==='18') return new Response('',{status:503});
      if(!['15','16','17'].includes(day)) return res;
      const row=await res.json();
      const states={
        '15':['recorded_zero',0,'0.00 船·小时'],
        '16':['unknown',null,'圈内无作业记录'],
        '17':['estimate_only',null,'估算 12.34 船·小时']
      };
      [row.status,row.evidence.reported_hours,row.verdict]=states[day];
      row.evidence.estimated_hours=day==='17'?12.34:null;
      return Response.json(row);
    };
  }`});
  await c.send("Page.navigate",{url:entry.href});
  await waitFor(c,"document.querySelector('#homeDays [data-day=\"2024-08-18\"] .effort-reading')?.textContent==='读取失败'");
  const states=await c.evaluate(`[...document.querySelectorAll('#homeDays button')].slice(0,4).map(b=>[b.dataset.state,b.firstChild.textContent])`);
  assert.deepEqual(states,[["zero","0.00"],["unmeasured","无记录"],["unmeasured","估 12.34"],["unmeasured","读取失败"]]);
  assert.deepEqual(errors,[]);
  console.log("Verified seven API totals and bar scales, both themes, three screen sizes, keyboard replay and return, and four boundary states.");
} catch (error) {
  console.error(await c.evaluate("({url:location.href, date:document.querySelector('#ctxDate').value, focused:document.activeElement.outerHTML.slice(0,200)})"), errors);
  throw error;
} finally {
  await browser.close();
}
