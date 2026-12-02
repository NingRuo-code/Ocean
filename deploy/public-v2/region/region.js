(() => {
  const id = name => document.getElementById("region-" + name);
  const form = id("controls"), fields = form.elements, canvas = id("map");
  const result = id("result"), details = id("detail").querySelector("div");
  const coords = id("coordinates"), locate = id("locate");
  const presets = {comparison: [119.125, 24.875], main: [124, 30]};
  const storageKey="ocean-public-region-scope";
  const amount = x => x == null ? "无记录，覆盖未知" : x.toFixed(2) + " 船·小时";
  let dates, coast = [], current, focus, controller, serial = 0, projection, inspection;
  const center = () => presets[fields.area.value] || [+fields.lon.value, +fields.lat.value];
  function text(tag, value, host) {
    const el = document.createElement(tag);
    el.textContent = value;
    host.append(el);
    return el;
  }
  async function read(url, signal) {
    const response = await fetch(url, {signal, cache:"no-store"});
    if (!response.ok) throw Error(String(response.status));
    return response.json();
  }
  function coordinates() {
    const p = current?.recommendation;
    if (!p) return;
    coords.querySelector("output").textContent = p.lon.toFixed(3) + "°E, " + p.lat.toFixed(3) + "°N";
    coords.hidden = false;
  }
  function showCell(cell, host) {
    if(cell.estimated_hours!=null) text("p","历史图层估算 "+amount(cell.estimated_hours),host);
    const e=cell.environment;
    if(e && e.water_pixels) {
      const front=e.front_missing_pixels ? "覆盖不足（缺 "+e.front_missing_pixels+" 个水面像元）" : e.front_positive_pixels ? "检出" : "有效未检出";
      text("p","格心水温 "+(e.sst_center_c==null?"缺测":e.sst_center_c.toFixed(1)+" °C（0.5 °C 分档）")+"　·　原始锋线 "+front+"，检出 "+e.front_positive_pixels+" 个像元",host);
    } else text("p","该格缺少适用水面环境资料",host);
    const table=document.createElement("table");host.append(table);
    text("caption","同格七天实测作业量",table);
    for(const h of cell.history){const row=table.insertRow();text("th",h.date,row);text("td",h.status==="unavailable"?"该日资料未取得":amount(h.hours),row);}
  }
  async function inspectCell(x,y) {
    inspection?.abort();
    inspection=new AbortController();
    const signal=inspection.signal, host=id("inspect");
    const cell=Math.floor((y-18)*4)*128+Math.floor((x-118)*4);
    host.hidden=false;host.textContent="正在读取海格 "+cell;
    try {
      const d=await read("/api/classroom/dates/"+fields.day.value+"/cells/"+cell,signal);
      if(signal.aborted)return;
      if(d.release_id!==dates.release_id)throw Error("版本已更新");
      host.replaceChildren();
      text("h3","海格 "+d.cell+"　"+d.lon+"°E，"+d.lat+"°N",host);
      text("p","模型预计 "+(d.prediction?amount(d.prediction.hours):"本格不满足预测条件")+"　·　事后实测 "+amount(d.observed_hours),host);
      showCell(d,host);
    } catch {if(!signal.aborted)host.textContent="该格查询未完成，请重试";}
  }
  function draw() {
    if (!canvas.clientWidth) return;
    const width = canvas.clientWidth, height = canvas.clientHeight, ratio = window.devicePixelRatio || 1;
    canvas.width = Math.round(width*ratio); canvas.height = Math.round(height*ratio);
    const g = canvas.getContext("2d"); g.scale(ratio,ratio);
    if(fields.area.value==="free" && (!fields.lon.validity.valid || !fields.lat.validity.valid)){
      projection=null;
      return;
    }
    const [lon,lat] = center(), p = current?.recommendation;
    const camera = focus ? [focus.lon,focus.lat] : [lon,lat];
    const radius = +fields.radius.value;
    const extent = radius + 22 + (focus?.distance_km || 0);
    const scale = Math.min(width,height)*.46/extent;
    const sx = 111.195*Math.cos(lat*Math.PI/180)*scale, sy = 111.195*scale;
    const xy = (x,y) => [width/2+(x-camera[0])*sx,height/2-(y-camera[1])*sy];
    projection = {inverse:(x,y)=>[camera[0]+(x-width/2)/sx,camera[1]-(y-height/2)/sy]};
    g.lineWidth=1.2; g.strokeStyle="#8caaa2"; g.beginPath();
    for (const line of coast) {
      let first = true;
      for (const [x,y] of line) {
        if (first) { g.moveTo(...xy(x,y)); first=false; } else g.lineTo(...xy(x,y));
      }
    }
    g.stroke(); const c=xy(lon,lat);
    g.beginPath();g.arc(...c,radius*scale,0,2*Math.PI);g.fillStyle="#4baebe28";g.fill();g.strokeStyle="#6dd0d7";g.stroke();
    g.beginPath();g.arc(...c,3,0,2*Math.PI);g.fillStyle="#6dd0d7";g.fill();
    g.font="14px system-ui";g.fillStyle="#d7e9ed";g.fillText(lon.toFixed(3)+"°E  "+lat.toFixed(3)+"°N   ·   "+radius+" km",12,height-12);
    if (p) {
      const [x,y]=xy(p.lon,p.lat);
      g.strokeStyle="#ffd375";g.lineWidth=2;g.strokeRect(x-.125*sx,y-.125*sy,.25*sx,.25*sy);
      g.fillStyle="#ffd375";g.beginPath();g.arc(x,y,3,0,2*Math.PI);g.fill();g.fillText(String(p.cell),x+6,y-4);
    }
  }
  async function query(keepView=false) {
    const free=fields.area.value==="free";
    id("free").hidden=!free;fields.lon.disabled=!free;fields.lat.disabled=!free;
    if (!dates) return;
    const ticket=++serial;
    if(!keepView)focus=null;
    controller?.abort(); controller=new AbortController();
    inspection?.abort();id("inspect").hidden=true;
    coords.querySelector("button").textContent="复制格心坐标";
    current=null;coords.hidden=true;locate.disabled=true;
    id("hours").textContent="";details.replaceChildren();
    if(!fields.day.value || !form.reportValidity()){
      result.textContent=fields.day.value?"请选择有效的查询中心":"所选日期尚未开放";
      projection=null;
      canvas.getContext("2d").clearRect(0,0,canvas.width,canvas.height);
      return;
    }
    const signal=controller.signal, day=fields.day.value;
    const [lon,lat]=center(), radius=fields.radius.value;
    const saved={day,area:fields.area.value,lon,lat,radius};
    try {localStorage.setItem(storageKey,JSON.stringify(saved));} catch {}
    const url=new URL(location.href);
    for(const [key,value] of Object.entries(saved))url.searchParams.set("region_"+key,value);
    history.replaceState(history.state,"",url);
    result.textContent="正在查询…";draw();
    const prefix="/api/classroom/dates/"+day;
    try {
      const q=new URLSearchParams({lon,lat,radius_km:radius});
      const r=await read(prefix+"/recommendation?"+q,signal);
      const best=r.recommendation;
      const cell=best ? await read(prefix+"/cells/"+best.cell,signal) : null;
      if(ticket!==serial) return;
      if(r.release_id!==dates.release_id || (cell && cell.release_id!==r.release_id)) throw Error("版本已更新，请刷新");
      current=r;
      if(!best){result.textContent="此圈内没有合格推荐格";return;}
      result.textContent="推荐格 "+best.cell;locate.disabled=false;
      id("hours").textContent="模型预计 "+amount(best.hours)+"　·　事后实测 "+amount(cell.observed_hours);
      text("p","圈内 "+r.eligible_count+" 个合格候选中，该格预计作业量最高；其中 "+r.observed_count+" 格有实测记录。",details);
      text("p","出现作业的预测概率 "+(100*best.prob).toFixed(1)+"%　·　资料截止 "+r.cutoff,details);
      showCell(cell,details);
      draw();
    } catch (err) {if(ticket===serial && !signal.aborted){current=null;locate.disabled=true;result.textContent="查询未完成，请重试";draw();}}
  }
  locate.addEventListener("click",()=>{focus=current?.recommendation;draw();coordinates();});
  coords.querySelector("button").addEventListener("click",async()=>{
    try {await navigator.clipboard.writeText(coords.querySelector("output").textContent);coords.querySelector("button").textContent="已复制";}
    catch {coords.querySelector("button").textContent="请选择坐标文字复制";}
  });
  canvas.addEventListener("click",event=>{
    if(!projection)return;
    const rect=canvas.getBoundingClientRect(),[x,y]=projection.inverse(event.clientX-rect.left,event.clientY-rect.top),p=current?.recommendation;
    if(x<118||x>=150||y<18||y>=45)return;
    if(id("action").value==="cell"){inspectCell(x,y);return;}
    if(p && Math.abs(x-p.lon)<=.125 && Math.abs(y-p.lat)<=.125){coordinates();return;}
    fields.area.value="free";fields.lon.value=x.toFixed(4);fields.lat.value=y.toFixed(4);query();
  });
  form.addEventListener("change",event=>{
    if(event.target===fields.area && presets[fields.area.value])fields.radius.value="50";
    query(event.target===fields.day);
  });
  form.addEventListener("submit",e=>{e.preventDefault();query();});
  new ResizeObserver(draw).observe(canvas);
  let loading=false;
  async function open() {
    if(location.hash!=="#region" || dates || loading)return;
    loading=true;
    try {
      const [catalog,map]=await Promise.all([read("/api/classroom/dates"),read("/coasts.json")]);
      dates=catalog;coast=map.lines;
      for(const day of catalog.days)fields.day.add(new Option(day,day));
      let saved={};
      try {saved=JSON.parse(localStorage.getItem(storageKey)) || {};} catch {}
      const params=new URLSearchParams(location.search);
      for(const key of ["day","area","lon","lat","radius"]) {
        if(params.has("region_"+key))saved[key]=params.get("region_"+key);
      }
      fields.area.value=["free","main","comparison"].includes(saved.area)?saved.area:"comparison";
      if(fields.area.value==="free" && Number.isFinite(+saved.lon) && Number.isFinite(+saved.lat)
         && saved.lon>=118 && saved.lon<150 && saved.lat>=18 && saved.lat<45){
        fields.lon.value=saved.lon;fields.lat.value=saved.lat;
      }
      fields.radius.value=["10","20","30","50","100"].includes(String(saved.radius))?saved.radius:"50";
      if(params.has("region_day")&&!catalog.days.includes(saved.day)){
        const unavailable=new Option(saved.day+"（尚未开放）","",true,true);
        unavailable.disabled=true;fields.day.add(unavailable);
        result.textContent="所选日期尚未开放，请选择已发布的日期"; draw();return;
      }
      fields.day.value=catalog.days.includes(saved.day)?saved.day:"2024-09-02";
      await query();
    } catch {result.textContent="区域资料暂不可用，请重新进入此页";}
    finally {loading=false;}
  }
  window.addEventListener("hashchange",open);open();
})();
