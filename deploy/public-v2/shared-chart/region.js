const OceanPublicRegion = (() => {
  const byId = name => document.getElementById("region-"+name);
  const form=document.getElementById("scopeForm"), fields=form.elements;
  const panel=byId("detail"), details=panel.querySelector("div"), result=byId("result");
  const coords=byId("coordinates"), locate=byId("locate"), action=byId("action");
  const exampleButton=byId("example");
  const inspect=byId("inspect"), inspectionBody=inspect.querySelector("div");
  const presets={comparison:[119.125,24.875], main:[124,30]};
  const initial={day:"2024-08-22",lon:123.125,lat:27.875,radius:50};
  const key="ocean-public-region-scope", entry=new URLSearchParams(location.search);
  let first=true, chartActive=false;
  let scope, best, catalog, queryRequest, cellRequest, change, fitPending=false;
  const engine=()=>document.getElementById("mapFrame").contentWindow?.OceanEmbedded;
  const inArea=(x,y)=>x>=118 && x<150 && y>=18 && y<45;
  const amount=x=>x==null?"无记录，覆盖未知":x.toFixed(2)+" 船·小时";
  function text(tag,value,parent) {
    const el=document.createElement(tag);el.textContent=value;parent.append(el);return el;
  }
  async function read(url,signal) {
    const response=await fetch(url,{signal,cache:"no-store"});
    if (!response.ok) throw Error(String(response.status));
    return response.json();
  }
  function defaults(valid) {
    if (["day","lon","lat","radius_km","advice"].some(k=>entry.has(k))) return initial;
    try {
      const saved=JSON.parse(localStorage.getItem(key));
      // Older releases also saved their automatic comparison circle as though it had been chosen.
      if (saved && valid(saved) && (saved.selected || saved.lon!==119.125 || saved.lat!==24.875)) return saved;
    } catch {}
    return initial;
  }
  function enter(view,selection,valid) {
    if (first && view==="region" && [...entry.keys()].some(k=>k.startsWith("region_"))) {
      const picked={...selection};
      for (const k of ["day","lon","lat","radius"]) if (entry.has("region_"+k))
        picked[k]=k==="day"?entry.get("region_day"):Number(entry.get("region_"+k));
      const preset=presets[entry.get("region_area")];
      if (preset) [picked.lon,picked.lat]=preset;
      if (valid(picked)) selection=picked;
    }
    first=false;
    return selection;
  }
  function remember({day,lon,lat,radius,rehearsal}) {
    if (!rehearsal) try {localStorage.setItem(key,JSON.stringify({day,lon,lat,radius,selected:true}));} catch {}
  }
  function clearInspection() {
    cellRequest?.abort();inspect.hidden=true;inspectionBody.replaceChildren();
  }
  function paint() {
    const chart=engine();
    if (!chart) return;
    chart.region.set(scope,best,fitPending);
    fitPending=false;
  }
  function coordinates() {
    if (!best) return;
    coords.querySelector("output").textContent=best.lon.toFixed(3)+"°E, "+best.lat.toFixed(3)+"°N";
    coords.hidden=false;
  }
  function showCell(cell,host,signal) {
    if (cell.estimated_hours!=null) text("p","历史图层估算 "+amount(cell.estimated_hours),host);
    const e=cell.environment;
    if (e?.water_pixels) {
      const front=e.front_missing_pixels?"覆盖不足（缺 "+e.front_missing_pixels+" 个水面像元）":e.front_positive_pixels?"检出":"有效未检出";
      text("p","格心水温 "+(e.sst_center_c==null?"缺测":e.sst_center_c.toFixed(e.sst_bin_c===0.01?2:1)+" °C")+"　·　原始锋线 "+front+"，检出 "+e.front_positive_pixels+" 个像元",host);
      if (e.front_missing_pixels && catalog?.examples) {
        const supplement=text("p","正在读取同格补充观测…",host);
        read("/api/classroom/dates/"+cell.day+"/cells/"+cell.cell+"/front-observations",signal).then(row=>{
          if (signal.aborted) return;
          if (row.day!==cell.day || row.cell!==cell.cell || row.release_id!==cell.release_id) throw Error("版本已更新");
          const labels=[];
          if (row.valid_pixels) labels.push("同格事后锋面强度 "+row.mean.toFixed(3)+" °C/100 km（"+row.valid_pixels+"/"+row.total_pixels+" 个格心有效）");
          if (row.thermal) labels.push("NOAA 独立热锋在原缺位置检出 "+row.thermal.detected+"、有效未检出 "+row.thermal.negative+" 个像元，余缺 "+row.thermal.remaining+" 个");
          supplement.textContent=labels.join("　·　") || "同格暂无补充锋面观测";
        }).catch(()=>{if(!signal.aborted) supplement.textContent="补充锋面观测暂时无法读取";});
      }
    } else text("p","该格缺少适用水面环境资料",host);
    const table=document.createElement("table");host.append(table);text("caption","同格七天实测作业量",table);
    for (const h of cell.history) {
      const row=table.insertRow();text("th",h.date,row);text("td",h.status==="unavailable"?"该日资料未取得":amount(h.hours),row);
    }
  }
  async function query() {
    queryRequest?.abort();clearInspection();
    queryRequest=new AbortController();
    const {signal}=queryRequest;
    best=null;locate.disabled=true;coords.hidden=true;coords.querySelector("button").textContent="复制格心坐标";
    byId("hours").textContent="";panel.hidden=true;details.replaceChildren();byId("retry").hidden=true;
    exampleButton.hidden=true;
    paint();
    if (!scope) return;
    const {day,lon,lat,radius}=scope;
    result.textContent="正在读取推荐格…";
    try {
      if (!catalog) {
        const next=await read("/api/classroom/dates",signal);
        if (signal.aborted) return;
        catalog=next;
      }
      if (scope.rehearsal || !catalog.days.includes(day)) {result.textContent=day+" 尚未开放区域推荐";return;}
      const example=catalog.examples?.[day];
      if (!inArea(lon,lat)) {result.textContent="所选位置超出区域推荐范围";exampleButton.hidden=!example;return;}
      const path="/api/classroom/dates/"+day;
      const r=await read(path+"/recommendation?"+new URLSearchParams({lon,lat,radius_km:radius}),signal);
      const p=r.recommendation, cell=p && await read(path+"/cells/"+p.cell,signal);
      if (signal.aborted) return;
      if (r.release_id!==catalog.release_id || (cell && cell.release_id!==r.release_id)) throw Error("版本已更新");
      if (!p) {result.textContent="此圈内没有合格推荐格";exampleButton.hidden=!example;return;}
      best=p;result.textContent="推荐格 "+p.cell;locate.disabled=false;
      byId("hours").textContent="模型预计 "+amount(p.hours)+"　·　事后实测 "+amount(cell.observed_hours);
      text("p","圈内 "+r.eligible_count+" 个合格候选中，该格预计作业量最高，其中 "+r.observed_count+" 格有实测记录。",details);
      text("p","出现作业的预测概率 "+(100*p.prob).toFixed(1)+"%　·　资料截止 "+r.cutoff,details);
      const e=cell.environment;
      exampleButton.hidden=!example || (e?.water_pixels>0 && e.sst_center_c!=null && e.sst_valid_pixels===e.water_pixels
        && e.front_missing_pixels===0 && cell.history.every(h=>h.status==="observed" && h.hours!=null));
      showCell(cell,details,signal);panel.hidden=false;paint();
    } catch {if (!signal.aborted) {catalog=null;result.textContent="推荐资料暂时无法读取";byId("retry").hidden=false;}}
  }
  async function inspectCell(lon,lat) {
    clearInspection();
    inspect.hidden=false;
    if (!catalog?.days.includes(scope.day) || !inArea(lon,lat)) {
      inspectionBody.textContent="该日期或位置暂无公开区域格点查询";return;
    }
    cellRequest=new AbortController();
    const {signal}=cellRequest, cell=Math.floor((lat-18)*4)*128+Math.floor((lon-118)*4);
    inspectionBody.textContent="正在读取海格 "+cell;
    try {
      const row=await read("/api/classroom/dates/"+scope.day+"/cells/"+cell,signal);
      if (signal.aborted) return;
      if (row.release_id!==catalog.release_id) throw Error("版本已更新");
      inspectionBody.replaceChildren();text("h3","海格 "+row.cell+"　"+row.lon+"°E，"+row.lat+"°N",inspectionBody);
      text("p","模型预计 "+(row.prediction?amount(row.prediction.hours):"本格不满足预测条件")+"　·　事后实测 "+amount(row.observed_hours),inspectionBody);
      showCell(row,inspectionBody,signal);
    } catch {if (!signal.aborted) inspectionBody.textContent="该格查询未完成，请重新点选";}
  }
  function activate(view,selection,onChange,fit,keepCamera=false) {
    const previous=scope;
    chartActive=view==="region" || view==="map";
    change=onChange;
    scope=view==="region"?selection:null;
    document.body.toggleAttribute("data-region-chart",!!scope);
    action.querySelector('[value="cell"]').disabled=!scope;
    if (!scope && action.value==="cell") action.value="probe";
    if (!previous && !scope) return;
    fitPending=!keepCamera && !!scope && (previous?["lon","lat","radius"].some(k=>previous[k]!==scope[k]):fit);
    query();
  }
  function click(lon,lat) {
    if (!chartActive) return false;
    if (action.value==="center") {change({lon:+lon.toFixed(4),lat:+lat.toFixed(4)},false,true);return true;}
    if (!scope) return false;
    if (action.value==="cell") {inspectCell(lon,lat);return true;}
    if (best && Math.abs(lon-best.lon)<=.125 && Math.abs(lat-best.lat)<=.125) {coordinates();return true;}
    return false;
  }
  function dialog() {
    fields.area.value=Object.keys(presets).find(k=>+fields.lon.value===presets[k][0] && +fields.lat.value===presets[k][1])||"free";
  }
  fields.area.onchange=()=>{
    const p=presets[fields.area.value];
    if (p) {fields.lon.value=p[0];fields.lat.value=p[1];fields.radius.value=50;}
    else fields.lon.focus();
  };
  fields.lon.oninput=fields.lat.oninput=()=>{fields.area.value="free";};
  inspect.querySelector("button").onclick=clearInspection;
  exampleButton.onclick=()=>{
    const example=catalog?.examples?.[scope?.day];
    if (example) change({lon:example.lon,lat:example.lat,radius:example.radius_km});
  };
  byId("retry").onclick=query;
  locate.onclick=()=>{engine()?.region.locate();coordinates();document.getElementById("mapWrap").scrollIntoView({block:"nearest"});};
  coords.querySelector("button").onclick=async e=>{
    const button=e.currentTarget;
    try {await navigator.clipboard.writeText(coords.querySelector("output").textContent);button.textContent="已复制";}
    catch {button.textContent="请选择坐标文字复制";}
  };
  return {enter,defaults,activate,click,paint,dialog,remember};
})();
window.OceanPublicRegion=OceanPublicRegion;
