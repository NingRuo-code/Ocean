import assert from "node:assert/strict";
import {writeFile} from "node:fs/promises";
import {launchBrowser,waitFor} from "./lib/browser-driver.mjs";

const [base,output]=process.argv.slice(2);
const browser=await launchBrowser(process.env.EDGE_PATH || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe");
const c=browser.cdp, results=[];
const setup="const f=document.querySelector('#mapFrame'),w=f.contentWindow,e=w.OceanEmbedded,s=e.context(),m=w.document.querySelector('#map'),fr=f.getBoundingClientRect(),mr=m.getBoundingClientRect();";
const inspect=body=>c.evaluate("(()=>{"+setup+body+"})()");
const ready=expr=>waitFor(c,expr,20000);
async function click(x,y) {
  await c.send("Input.dispatchMouseEvent",{type:"mouseMoved",x,y});
  await c.send("Input.dispatchMouseEvent",{type:"mousePressed",x,y,button:"left",clickCount:1});
  await c.send("Input.dispatchMouseEvent",{type:"mouseReleased",x,y,button:"left",clickCount:1});
}
const nativeVisible = (lon,lat) => inspect(`const p=w.screenOf(${lon},${lat}),geo=w.OFData.sstCell(s.day,${lon},${lat});
  const svg=w.document.getElementById('mapSvg'),loc=svg.createSVGPoint();loc.x=p.x+mr.left;loc.y=p.y+mr.top;
  const visible=p.x>=0 && p.y>=0 && p.x<mr.width && p.y<mr.height;
  return visible && Array.from(svg.querySelectorAll('[data-layer=sst]')).some(path=>
    Number(path.dataset.valueC)===geo?.valueC && path.isPointInFill(loc.matrixTransform(path.getScreenCTM().inverse())));`);
try {
  await c.send("Page.enable");
  for (const [width,height,view] of [[1440,900,"region"],[1440,900,"map"],[1366,768,"region"],[1366,768,"map"]]) {
    await c.send("Emulation.setDeviceMetricsOverride",{width,height,deviceScaleFactor:1,mobile:false});
    await c.send("Storage.clearDataForOrigin",{origin:new URL(base).origin,storageTypes:"local_storage"});
    await c.send("Page.navigate",{url:base+"/#"+view});
    await ready("document.getElementById('mapFrame')?.contentWindow?.OceanEmbedded && location.hash==='#"+view+"'");
    if (view==="map") {
      await c.evaluate("document.querySelector('.ri[data-view=region]').click()");
      await ready("location.hash==='#region'");
      await c.evaluate("document.querySelector('.ri[data-view=map]').click()");
      await ready("location.hash==='#map'");
    }
    await c.evaluate("const d=document.getElementById('ctxDate');d.value='2024-08-15';d.dispatchEvent(new Event('change'))");
    await ready("document.getElementById('mapFrame').contentWindow.OFData?.sstSources('2024-08-15').length>0");
    const start=await inspect("return {lon:s.lon,lat:s.lat,temp:w.OFData.sstCell(s.day,s.lon,s.lat)?.valueC??null};");
    const visible=await nativeVisible(start.lon,start.lat);
    const pick=await inspect("const x=Math.round(fr.left+mr.left+mr.width*.60),y=Math.round(fr.top+mr.top+mr.height*.56),geo=w.geoOfScreen(x-fr.left,y-fr.top);return {x,y,lon:geo[0],lat:geo[1]};");
    await click(pick.x,pick.y);
    const after=await inspect("return {day:s.day,lon:s.lon,lat:s.lat,radius:s.radius,url:location.search};");
    const moved=Math.abs(after.lon-pick.lon)<.001 && Math.abs(after.lat-pick.lat)<.001;
    const url=new URLSearchParams(after.url);
    assert.equal(after.lon,Number(url.get("lon")));assert.equal(after.lat,Number(url.get("lat")));
    results.push({width,height,view,start,visible,requested:[pick.lon,pick.lat],after,moved});
  }
  await writeFile(output,JSON.stringify(results,null,2));
  console.log(results.map(({view,start,moved})=>({view,...start,moved})));
  assert.ok(results.every(r=>Number.isFinite(r.start.temp) && r.visible && r.moved),"Visible SST at the automatic center and a real click to move it on both charts");
  for (const view of ["map","region"]) {
    await c.send("Page.navigate",{url:base+"/?day=2024-08-15&lon=119.125&lat=24.875&radius_km=50#"+view});
    await ready("document.getElementById('mapFrame')?.contentWindow?.OFData?.sstSources('2024-08-15').some(r=>r.sst.runs.length) && !document.getElementById('waterCenter').hidden");
    assert.deepEqual(await inspect("return [s.lon,s.lat,s.radius]"),[119.125,24.875,50]);
    assert.equal(await nativeVisible(124,30),true,"Explicit center and valid SST in the same opening view");
    await c.evaluate("document.getElementById('waterCenter').click()");
    await ready("new URLSearchParams(location.search).get('lon')==='124' && document.getElementById('waterCenter').hidden");
    const p=await inspect("return {x:fr.left+mr.left+mr.width*.64,y:fr.top+mr.top+mr.height*.53}");
    await c.send("Input.dispatchMouseEvent",{type:"mousePressed",...p,button:"left",clickCount:1});
    await c.send("Input.dispatchMouseEvent",{type:"mouseMoved",x:p.x+65,y:p.y+25,buttons:1});
    await c.send("Input.dispatchMouseEvent",{type:"mouseReleased",x:p.x+65,y:p.y+25,button:"left",clickCount:1});
    assert.deepEqual(await inspect("return [s.lon,s.lat,s.radius]"),[124,30,50],"Dragging only pans the view");
    await c.evaluate("const a=document.getElementById('region-action');a.value='probe';a.dispatchEvent(new Event('change'))");
    await click(p.x,p.y);
    assert.deepEqual(await inspect("return [s.lon,s.lat,s.radius]"),[124,30,50],"Probe mode preserves the chosen center");
  }
  await c.send("Page.navigate",{url:base+"/?day=2024-09-02&lon=119.125&lat=24.875&radius_km=50#region"});
  await ready("document.getElementById('region-result')?.textContent==='推荐格 3331' && document.getElementById('mapFrame').contentWindow.document.querySelector('[data-region-cell]')");
  const p=await inspect("const g=w.screenOf(119.375,24.875);return {x:fr.left+mr.left+g.x,y:fr.top+mr.top+g.y};");
  await click(p.x,p.y);
  await ready("document.getElementById('region-result').textContent==='推荐格 3462' && document.getElementById('region-detail').querySelectorAll('tr').length===7");
  const selected=await inspect("return s;");
  const errorPixels=await inspect("const a=w.screenOf(s.lon,s.lat),b=w.screenOf(119.375,24.875);return Math.hypot(a.x-b.x,a.y-b.y);");
  assert.ok(errorPixels<1.6,"Chosen center matches the clicked screen pixel: "+JSON.stringify({selected,errorPixels}));
  await c.evaluate("document.querySelector('.ri[data-view=map]').click()");
  await ready("location.hash==='#map'");
  assert.deepEqual(await inspect("return s;"),selected);
  assert.equal(selected.radius,50);assert.equal(selected.day,"2024-09-02");
  await writeFile(output,JSON.stringify({checks:results,explicit_water_link:true,drag_keeps_center:true,probe_keeps_center:true,click_recommendation:3462},null,2));
} finally {await browser.close();}
