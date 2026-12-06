import assert from "node:assert/strict";
import {writeFile} from "node:fs/promises";
import {dirname,join} from "node:path";
import {waitFor} from "./lib/browser-driver.mjs";

export async function checkSharedChart(c,{base,output,width,height,publicDays}) {
  const run=async code=>{
    try {return await c.evaluate(code);} catch(error) {throw Error(code.slice(0,130),{cause:error});}
  }, ready=code=>waitFor(c,code,30000);
  const id=name=>"document.getElementById("+JSON.stringify(name)+")";
  const frame=id("mapFrame")+".contentWindow", svg=frame+".document.getElementById('mapSvg')";
  const nav=view=>run("document.querySelector('.ri[data-view="+view+"]').click()");
  const date=async day=>run(id("ctxDate")+".value="+JSON.stringify(day)+";"+id("ctxDate")+".dispatchEvent(new Event('change'))");
  const grid=async n=>{
    await ready(id("region-result")+".textContent==='推荐格 "+n+"' && "+svg+"?.querySelector('[data-region-cell=\""+n+"\"]')");
  };
  async function area(preset,radius=50,lon,lat) {
    await run("document.querySelector('#scopeShortcut, #scopeToggle').click()");
    await ready(id("scopeDialog")+".open");
    await run("(()=>{const f="+id("scopeForm")+",e=f.elements;e.area.value="+JSON.stringify(preset)+";e.area.dispatchEvent(new Event('change'));"+
      (lon==null?"":"e.lon.value="+lon+";e.lat.value="+lat+";")+"e.radius.value="+radius+";f.requestSubmit()})()");
  }
  async function clickGeo(x,y) {
    await run("(()=>{const w="+frame+",m=w.document.getElementById('map'),r=m.getBoundingClientRect(),p=w.screenOf("+x+","+y+");"+
      "m.dispatchEvent(new w.MouseEvent('click',{bubbles:true,clientX:r.left+p.x,clientY:r.top+p.y}));})()");
  }
  assert.equal(await run(id("heroTitle")+".textContent"),"Ocean · 渔场向导");
  assert.equal(await run("document.querySelectorAll('.view[data-view=home] .area-card .bottom,.view[data-view=home] .lead,.view[data-view=home] .sec,.view[data-view=home] .foot').length"),0);
  assert.equal(await run("document.querySelector('.feature[data-go=map] p').textContent"),"查看水温、锋面和捕捞活动。");
  const first=width===1440?"map":"region", second=first==="map"?"region":"map";
  await nav(first);
  const ctx=frame+".OceanEmbedded.context()";
  await ready(svg+"?.dataset.renderDate==='2024-08-22' && "+svg+".querySelector('[data-observed-cell=\"5012\"] [data-effort-hours]')");
  assert.deepEqual(await run(ctx),{day:"2024-08-22",lon:123.125,lat:27.875,radius:50});
  const visibleLayers=await run("['[data-layer=sst]','[data-layer=front-line]','[data-effort-hours]'].map(selector=>[..."+svg+".querySelectorAll(selector)].some(el=>{const b=el.getBoundingClientRect(),m="+svg+".getBoundingClientRect();return b.width>0&&b.height>0&&b.left<m.right&&b.top<m.bottom&&b.right>m.left&&b.bottom>m.top}))");
  assert.deepEqual(visibleLayers,[true,true,true]);
  if(first==="region") await grid(5139);
  async function pointerCenter(x,y) {
    assert.equal(await run(id("region-action")+".value"),"center");
    // Wait for the actual click target to settle, including its projection after a scope change.
    const position="(()=>{const f="+id("mapFrame")+",p=f.contentWindow.screenOf("+x+","+y+"),b=f.getBoundingClientRect();return [b.x,b.y,p.x,p.y]})()";
    let last=await run(position);
    for(let attempt=0;attempt<20;attempt++){
      await new Promise(resolve=>setTimeout(resolve,80));
      const next=await run(position);
      if(next.every((v,i)=>Math.abs(v-last[i])<.25)) break;
      last=next;
    }
    const client=await run("(()=>{const f="+id("mapFrame")+",w=f.contentWindow,p=w.screenOf("+x+","+y+"),map=w.document.getElementById('map'),m=map.getBoundingClientRect(),b=f.getBoundingClientRect();window.clickedGeo=null;map.addEventListener('click',e=>window.clickedGeo=w.geoOfScreen(e.clientX,e.clientY),{once:true,capture:true});return {x:b.left+f.clientLeft+m.left+p.x,y:b.top+f.clientTop+m.top+p.y}})()");
    await c.send("Input.dispatchMouseEvent",{type:"mouseMoved",...client});
    await c.send("Input.dispatchMouseEvent",{type:"mousePressed",button:"left",buttons:1,clickCount:1,...client});
    await c.send("Input.dispatchMouseEvent",{type:"mouseReleased",button:"left",buttons:0,clickCount:1,...client});
    await ready("window.clickedGeo && Math.abs("+ctx+".lon-clickedGeo[0])<.0001 && Math.abs("+ctx+".lat-clickedGeo[1])<.0001 && Number(new URLSearchParams(location.search).get('lon'))==="+ctx+".lon");
    const actual=await run(ctx);
    assert.ok(Math.abs(actual.lon-x)<.075 && Math.abs(actual.lat-y)<.075);
    return actual;
  }
  const moved=await pointerCenter(123.375,28.125);
  await nav(second);await ready("location.hash==='#"+second+"'");
  assert.deepEqual(await run(ctx),moved);
  await pointerCenter(123.375,27.875);
  if(second==="region") await ready(id("region-result")+".textContent.startsWith('推荐格 ')");
  await nav("region");await area("comparison");await date("2024-09-02");await grid(3331);
  assert.match(await run(id("region-hours")+".textContent"),/677\.80.+1032\.02/);
  await ready(svg+".dataset.renderDate==='2024-09-02' && !"+id("ctxDate")+".closest('.ctx').hidden");
  assert.equal(await run("document.querySelectorAll('#mapFrame,#region-map').length"),1);
  assert.equal(await run(id("ctxDate")+".getBoundingClientRect().width>0"),true);
  assert.equal(await run(id("region-result")+".getBoundingClientRect().top>="+id("mapWrap")+".getBoundingClientRect().bottom"),true);
  await run(id("region-locate")+".click()");
  await ready("!"+id("region-coordinates")+".hidden");
  const coord=await run(id("region-coordinates")+".querySelector('output').textContent");
  const center=await run("JSON.parse("+svg+".dataset.viewKey).slice(1,3)");
  assert.equal(coord,center[0].toFixed(3)+"°E, "+center[1].toFixed(3)+"°N");
  await run(id("region-detail")+".open=true");
  assert.equal(await run(id("region-detail")+".querySelectorAll('tr').length"),7);
  await area("main");await grid(6168);
  assert.match(await run(id("region-hours")+".textContent"),/329\.06.+305\.53/);
  assert.equal(await run(id("region-coordinates")+".hidden"),true);
  await area("free",50,119.375,24.875);await grid(3462);
  await area("comparison",20);await ready(id("region-detail")+".textContent.includes('圈内 1 个合格候选')");
  await area("comparison",100);await ready(id("region-detail")+".textContent.includes('圈内 31 个合格候选')");
  await area("comparison");await grid(3331);
  await run(id("region-action")+".value='probe'");await clickGeo(...center);await ready("!"+id("region-coordinates")+".hidden");
  await run(id("region-action")+".value='cell'");await clickGeo(119.125,24.875);
  await ready(id("region-inspect")+".textContent.includes('海格 3460') && "+id("region-inspect")+".querySelectorAll('tr').length===7");
  await run(id("region-inspect")+".querySelector('button').click()");
  await run(id("region-action")+".value='center'");await clickGeo(119.375,24.875);await grid(3462);
  await area("comparison");await grid(3331);
  await run("window.testSharedFrame="+frame+";document.querySelector('[data-layer=sst]').click();document.querySelector('.map-ctrl button').click()");
  const camera=await run(svg+".dataset.viewKey");
  const layers=await run(frame+".OceanEmbedded.layers()");
  await nav("map");await ready("location.hash==='#map' && !document.body.hasAttribute('data-region-chart') && !"+svg+".querySelector('[data-region-cell]')");
  assert.equal(await run(frame+"===window.testSharedFrame"),true);
  assert.equal(await run(svg+".dataset.viewKey"),camera);
  assert.deepEqual(await run(frame+".OceanEmbedded.layers()"),layers);
  await date("2024-09-03");await nav("region");await grid(3332);
  assert.equal(await run(id("ctxDate")+".value"),"2024-09-03");
  await date("2024-08-31");await grid(3460);
  await area("main",20);await date("2024-07-18");
  await run("(()=>{const b=document.querySelector('[data-layer=sst]');if(b.getAttribute('aria-pressed')==='false')b.click()})()");
  await ready(svg+".dataset.renderDate==='2024-07-18' && "+svg+".querySelector('[data-layer=sst]')");
  if(publicDays["2024-07-18"]) {
    const point=await run("fetch('/api/classroom/dates/2024-07-18/recommendation?lon=124&lat=30&radius_km=20').then(r=>r.json()).then(r=>r.recommendation)");
    if(point) await grid(point.cell);
    else await ready(id("region-result")+".textContent.includes('此圈内没有合格推荐格')");
  } else await ready(id("region-result")+".textContent.includes('尚未开放') && "+id("region-locate")+".disabled");
  await nav("map");await ready("location.hash==='#map' && "+id("ctxDate")+".value==='2024-07-18' && "+frame+".OceanEmbedded.context().radius===20");
  await nav("region");await area("comparison");
  const all=Object.keys(publicDays).sort();
  const catalog=await run("fetch('/api/classroom/dates').then(r=>r.json()).then(r=>r.days)");
  assert.deepEqual(catalog,all);
  const samples=all.filter((d,i)=>!i || d.slice(0,7)!==all[i-1].slice(0,7));
  for (const day of new Set([...samples,all.at(-1)])) {
    await date(day);
    if(publicDays[day].comparison!=null) await grid(publicDays[day].comparison);
    else await ready(id("region-result")+".textContent.includes('此圈内没有合格推荐格')");
  }
  if(publicDays["2024-07-18"]?.example) {
    const [day,ref]=Object.entries(publicDays).find(([,r])=>r.main===null || r.comparison===null);
    await date(day);await area(ref.main===null?"main":"comparison");
    await ready(id("region-result")+".textContent.includes('此圈内没有合格推荐格') && !"+id("region-example")+".hidden");
    await run(id("region-example")+".click()");await grid(ref.example.cell);
    assert.deepEqual(await run(ctx),{day,lon:ref.example.lon,lat:ref.example.lat,radius:ref.example.radius_km});
    assert.equal(await run(id("region-example")+".hidden"),true);
    const partial=Object.entries(publicDays).find(([,r])=>r.comparison===3459 && !r.q76);
    await date(partial[0]);await area("comparison");await grid(3459);
    await ready(id("region-detail")+".textContent.includes('同格事后锋面强度') && !"+id("region-example")+".hidden");
  }
  await ready(id("hotspotDates")+".options.length>1");
  await run(id("hotspotDates")+".selectedIndex=1;"+id("hotspotDates")+".dispatchEvent(new Event('change'))");
  await ready(id("region-result")+".textContent.includes('尚未开放') && "+id("region-locate")+".disabled && !"+svg+".querySelector('[data-region-cell]') && !"+id("hotspotLegend")+".hidden");
  await nav("map");await ready("location.hash==='#map' && "+id("ctxDate")+".value==="+id("hotspotDates")+".value");
  await c.send("Page.navigate",{url:base+"/?day=2024-08-22&region_day=2024-09-02&region_area=comparison&region_radius=50#region"});
  await grid(3331);assert.equal(await run(id("ctxDate")+".value"),"2024-09-02");
  await ready("!location.search.includes('region_')");
  await ready(svg+".querySelector('[data-observed-cell=\"3331\"]') && "+frame+".document.getElementById('mapEmpty').hidden");
  for (const layer of ["sst","acts"]) await run("(()=>{const b=document.querySelector('[data-layer="+layer+"]');if(b.getAttribute('aria-pressed')==='false')b.click()})()");
  await ready(svg+".querySelector('[data-observed-cell=\"3331\"] [data-value-c]') && "+svg+".querySelector('[data-observed-cell=\"3331\"] [data-effort-hours]')");
  const sample=await run("Promise.all(['/chart-observations?lon=119.125&lat=24.875&radius_km=50','/cells/3331'].map(s=>fetch('/api/classroom/dates/2024-09-02'+s).then(r=>r.json())))");
  const recommended=sample[0].cells.find(r=>r.cell===3331);
  assert.deepEqual(recommended.environment,sample[1].environment);
  assert.equal(recommended.observed_hours,sample[1].observed_hours);
  assert.equal(recommended.prediction,undefined);
  assert.equal(await run("fetch('/api/classroom/dates/2020-01-18/chart-observations?lon=124&lat=30&radius_km=50').then(r=>r.status)"),404);
  assert.equal(await run("document.documentElement.scrollWidth<=innerWidth"),true);
  assert.equal(await run(id("region-result")+".getBoundingClientRect().bottom <= innerHeight"),true,"推荐格在桌面首屏下方可见");
  if (width===1440) {
    const shot=await c.send("Page.captureScreenshot",{format:"png",captureBeyondViewport:false});
    await writeFile(join(dirname(output),"region-desktop.png"),Buffer.from(shot.data,"base64"));
  }
  return {width,height,days:all.length,comparison:3331,main:6168,free:3462,radius_candidates:[1,31],
    history:7,inspected:3460,annualDays:samples,shared_frame:true,archive_and_unpublished:true,legacy_bookmark:true,
    first_view:first,default_layers:visibleLayers,clicked_views:[first,second]};
}
