(() => {
  "use strict";
  const el = id => document.getElementById(id);
  const canvas = el("regionMap");
  const cells = 108 * 128, step = .25, west = 118, south = 18;
  const palette = [[38,72,93],[57,141,146],[144,200,145],[249,206,118]];
  const colors = Array.from({length:256}, (_, i) => {
    const t = i / 85, base = Math.min(2, Math.floor(t));
    return "rgb(" + palette[base].map((n,k) => Math.round(n + (palette[base+1][k]-n)*(t-base))).join(",") + ")";
  });
  // File URLs can replace their fragment in place, but changing their query reloads
  // the document. Restore in-page choices on F5 without reloading on every click.
  const fileView = location.protocol === "file:" ? history.state?.regionalView : null;
  const incoming = new URLSearchParams(fileView ?? location.search);
  let zoom = incoming.get("region_zoom") === "area";
  let metric = ["hours","prob"].includes(incoming.get("region_layer")) ? incoming.get("region_layer") : "base";
  const monthlyEnabled=Boolean(document.querySelector('meta[name="ocean-monthly"]'));
  if(!monthlyEnabled)el("regionMode").querySelector('[value="monthly"]').disabled=true;
  const newVisit=!incoming.has("radius_km") && !incoming.has("day") && location.protocol!=="file:";
  let mode = monthlyEnabled && (incoming.get("region_mode") === "monthly" || (location.hash==="#region" && newVisit)) ? "monthly" : "regional";
  let entered=false;
  let generation = 0;
  let choice = null, decisionKey = "", order = "hours";
  let frozenPicks=null, serverPicks=null;
  let archive, loading, scope, change, field, fieldDay, ocean, plotted, selected = [];
  const inGrid = (lon, lat) => lon >= west && lon < 150 && lat >= south && lat < 45;

  function writeView(url, regional) {
    const day=url.searchParams.get("day");
    if(regional && mode==="monthly" && (archive?.days[day] || day===incoming.get("day") && incoming.has("region_rev"))) url.searchParams.set("region_rev",day===incoming.get("day") && incoming.get("region_rev") || archive.days[day].file); else url.searchParams.delete("region_rev");
    if (regional && mode === "monthly") url.searchParams.set("region_mode", mode);
    else url.searchParams.delete("region_mode");
    if (regional && metric !== "base") url.searchParams.set("region_layer", metric);
    else url.searchParams.delete("region_layer");
    if (regional && zoom && inGrid(Number(url.searchParams.get("lon")), Number(url.searchParams.get("lat"))))
      url.searchParams.set("region_zoom", "area");
    else url.searchParams.delete("region_zoom");
  }

  function updateLink() {
    const url = new URL(location.href);
    url.search = new URLSearchParams({day:scope.day, lon:scope.lon, lat:scope.lat,
      radius_km:scope.radius, advice:scope.rehearsal ? "rehearsal" : "real"});
    url.hash = "region";
    writeView(url, true);
    if (el("regionLink").getAttribute("href") !== url.href) {
      el("regionLinkStatus").textContent = "";
      el("regionLinkFallback").hidden = true;
      el("regionLinkFallback").value = "";
      el("regionLink").href = url.href;
    }
  }

  el("regionLink").onclick = async event => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    const link = event.currentTarget, value = link.href;
    const stillSelected = () => link.href === value && !link.closest("section").hidden;
    try {
      await navigator.clipboard.writeText(value);
      if (stillSelected()) {
        el("regionLinkStatus").textContent = "链接已复制";
        el("regionLinkFallback").hidden = true;
      }
    } catch {
      if (!stillSelected()) return;
      const input = el("regionLinkFallback");
      input.value = value;
      input.hidden = false;
      input.focus();
      input.select();
      el("regionLinkStatus").textContent = "可手动复制下方链接";
    }
  };

  function decode(encoded, numeric = false) {
    const bytes = Uint8Array.from(atob(encoded), c => c.charCodeAt(0));
    if (bytes.length !== cells * (numeric ? 4 : 1)) throw Error("格网长度错误");
    if (!numeric) return bytes;
    const view = new DataView(bytes.buffer);
    return Float32Array.from({length:cells}, (_,i) => view.getFloat32(i*4,true));
  }
  function load() {
    if (!loading) loading = new Promise((resolve,reject) => {
      const script = document.createElement("script");
      const token = generation;
      function ready(source) {
        try {
          if(token !== generation) { resolve(); return; }
          if (source.schema !== "ocean-regional-index/v2" || source.model !== (mode === "monthly" ? "ocean-lagged-activity-202408/v1" : "ocean-fishing-spot/v1") || source.kind !== (mode === "monthly" ? "archive-simulation" : "historical-replay") ||
              source.shape.join() !== "108,128" || source.grid.res !== step ||
              source.grid.lon0 !== west+step/2 || source.grid.lat0 !== south+step/2) throw Error("区域归档格式不匹配");
          ocean = decode(source.ocean);
          const dates = window.OceanCalendar?.days || Object.keys(source.days).sort();
          el("regionDay").replaceChildren(new Option("选择回放日期",""), ...dates.map(d=>new Option(d,d)));
          if(!window.OceanCalendar && document.querySelector('meta[name="ocean-september"]')){
            const september=document.createElement("optgroup");
            september.label="2024 年 9 月";
            for(let n=1;n<=30;n++){
              const day="2024-09-"+String(n).padStart(2,"0");
              september.append(new Option(day,day));
            }
            el("regionDay").append(september);
          }
          archive = source;
          resolve();
        } catch (error) {reject(error);}
      }
      if(mode==="monthly" && location.protocol!=="file:" && (!window.OceanClassroomQuery || incoming.has("plan"))){
        fetch("/api/selection/archive",{cache:"no-store"}).then(r=>{if(!r.ok)throw Error("整月目录暂不可读");return r.json();}).then(ready,reject);
      }else{
        script.src = "data/"+mode+"/index.js";
        script.onerror = () => {script.remove(); reject(Error("区域归档读取失败"));};
        script.onload = () => ready(mode==="monthly"?window.OceanMonthlyArchive:window.OceanRegionalArchive);
        document.head.append(script);
      }
    }).catch(error => { loading = null; throw error; });
    return loading;
  }
  const requests = new Map();
  function readDay(day) {
    if (requests.has(day)) return requests.get(day);
    const pinned = mode==="monthly" && incoming.get("day")===day ? incoming.get("region_rev") : null;
    if(pinned && !archive.days[day].revisions.includes(pinned)) throw Error("当前归档无此已保存版本");
    const file = pinned || archive.days[day].file;
    if (!/^\d{4}-\d{2}-\d{2}-[a-f0-9]{64}\.js$/.test(file) || !file.startsWith(day+"-"))
      throw Error("日期索引无效");
    const promise = new Promise((resolve,reject)=>{
      const script=document.createElement("script");
      const activeArchive=archive, monthly=mode==="monthly";
      function ready(row){
        try {
          const catalogRow=window.OceanClassroomDates?.days[day];
          if (!row || row.day!==day || row.model!==(catalogRow?.model || activeArchive.model) ||
              catalogRow?.weights_sha256 && row.weights_sha256!==catalogRow.weights_sha256 ||
              row.shape.join()!==activeArchive.shape.join() || row.grid.res!==step ||
              row.grid.lon0!==west+step/2 || row.grid.lat0!==south+step/2 ||
              row.rule!==(monthly?"lagged-recorded-sea/hours-distance-gridid/v1":"eight-front-days-recent-vessel-hours/circle-h-desc-v1"))
            throw Error("当日格网与索引不一致");
          resolve({source:row.inputs, cutoff:row.cutoff, valid:decode(row.valid),prob:decode(row.prob,true),hours:decode(row.hours,true)});
        } catch(error) {reject(error);}
      }
      if(monthly && location.protocol!=="file:" && (!window.OceanClassroomQuery || incoming.has("plan") || pinned && pinned!==archive.days[day].file)){
        fetch("/api/selection/archive/"+file).then(r=>{if(!r.ok)throw Error("原版本暂不可读");return r.json();}).then(ready,reject);
      }else{
        script.src="data/"+mode+"/"+file;
        script.onerror=()=>{script.remove();reject(Error("当日归档暂时无法读取"));};
        script.onload=()=>{script.remove();ready(window.OceanRegionalDays?.[day]);if(window.OceanRegionalDays)delete window.OceanRegionalDays[day];};
        document.head.append(script);
      }
    }).catch(error=>{requests.delete(day);throw error;});
    requests.set(day,promise);
    return promise;
  }
  function locationOf(index) {
    return {lon:west + (index%128+.5)*step, lat:south + (Math.floor(index/128)+.5)*step};
  }
  function distance(a,b) {
    const r = Math.PI/180;
    const h = Math.sin((a.lat-b.lat)*r/2)**2 + Math.cos(a.lat*r)*Math.cos(b.lat*r)*Math.sin((a.lon-b.lon)*r/2)**2;
    return 12742*Math.asin(Math.min(1,Math.sqrt(h)));
  }
  function circleCandidates(field,scope,positiveOnly) {
    const candidates = [];
    for (let id=0; id<cells; id++) {
      if (!field.valid[id] || (positiveOnly && field.hours[id]<=0)) continue;
      const point=locationOf(id), km=distance(scope,point);
      if(km<=scope.radius+1e-9) candidates.push({...point,id,km});
    }
    candidates.sort((a,b)=>field.hours[b.id]-field.hours[a.id] || Math.round(a.km*1e9)-Math.round(b.km*1e9) || a.id-b.id);
    return candidates;
  }
  function near() {
    const candidates=circleCandidates(field,scope,mode==="regional");
    const picks = [];
    for (const point of candidates) {
      if (picks.every(p=>distance(p,point)>=30-1e-9)) picks.push(point);
      if (picks.length===3) break;
    }
    return picks;
  }
  const coordinate = p => p.lon.toFixed(3)+"°E · "+p.lat.toFixed(3)+"°N";
  const values = id => "预计合计作业 "+field.hours[id].toFixed(1)+" 船·小时 · 出现捕捞作业的概率 "+(field.prob[id]*100).toFixed(0)+"%";
  function details() {
    selected = [];
    const list = el("regionPicks");
    list.replaceChildren();
    el("regionOtherPicks").replaceChildren();
    el("regionAlternatives").hidden=true;
    el("regionCell").textContent = "";
    el("regionAt").textContent = scope.day+" · "+scope.lon+"°, "+scope.lat+"° · 半径 "+scope.radius+" km";
    if (!field) return scope.rehearsal ? "隔离演练没有区域归档，请选择真实回放日期。" : "这一天没有区域归档，请选择回放日期。";
    const i = Math.floor((scope.lat-south)/step), j = Math.floor((scope.lon-west)/step);
    if (i<0 || i>=108 || j<0 || j>=128) return "所选位置在模型覆盖范围外。";
    const id = i*128+j;
    const onLand=!ocean[id];
    if (onLand && mode==="regional") return "查询格在模型海域之外。";
    el("regionCell").textContent = field.valid[id] ? "查询格 "+coordinate(locationOf(id))+" · "+values(id) : "查询格缺少展示依据。";
    selected = frozenPicks || serverPicks || near();
    const monthly=mode==="monthly", first=selected[0];
    const ordered=monthly && order==="distance" ? [...selected].sort((a,b)=>a.km-b.km || a.id-b.id) : selected;
    for (const p of ordered) {
      const li = document.createElement("li"), small = document.createElement("small");
      const rank=selected.indexOf(p);
      li.dataset.cell=p.id;li.dataset.rank=rank+1;
      li.textContent = (rank===0 ? "推荐位置 · " : "") + coordinate(p);
      small.textContent = values(p.id)+" · 距选点 "+p.km.toFixed(1)+" km";
      li.append(small);
      if(rank===0 && window.OceanChartNavigation?.recommendation && location.protocol!=="file:")
        el("regionOtherPicks").prepend(OceanChartNavigation.recommendation(li,scope,p,p.km,field.hours[p.id]));
      if(monthly){
        if(rank){const delta=document.createElement("small");
          delta.textContent="较首选 "+(field.hours[p.id]-field.hours[first.id]).toFixed(1)+" 船·小时，距离差 "+(p.km-first.km).toFixed(1)+" km";li.append(delta);}
        const button=document.createElement("button");button.className="btn";button.textContent=choice===p.id?"我的方案":"选为我的方案";
        button.setAttribute("aria-pressed",String(choice===p.id));button.onclick=()=>{choice=p.id;el("choiceForm").hidden=false;el("savedChoice").hidden=true;el("choiceStatus").textContent="已改选，尚未保存";details();};li.append(button);
      }
      (rank===0?list:el("regionOtherPicks")).append(li);
    }
    el("regionAlternatives").hidden=!el("regionOtherPicks").childElementCount && !(monthly && first);
    el("regionAlternatives").querySelector("summary").textContent=monthly?"推荐详情、备选与个人方案":"推荐详情";
    return (onLand?"选点在模型海域之外。":"")+(selected.length ? "" : "这个范围暂无推荐");
  }
  function paint() {
    if (!scope || !canvas.clientWidth) return;
    const width = canvas.clientWidth, height = canvas.clientHeight, dpr = devicePixelRatio || 1;
    canvas.width = Math.round(width*dpr); canvas.height = Math.round(height*dpr);
    const ctx = canvas.getContext("2d");
    ctx.scale(dpr,dpr); ctx.fillStyle="#192e39"; ctx.fillRect(0,0,width,height);
    const inside = inGrid(scope.lon, scope.lat);
    const local = zoom && inside, cx = local ? scope.lon : 134, cy = local ? scope.lat : 31.5;
    const cos = Math.cos(cy*Math.PI/180);
    const sy = Math.min((width-24)/((local?3:32)*cos),(height-24)/(local?2.5:27)), sx = sy*cos;
    const x = lon=>width/2+(lon-cx)*sx, y = lat=>height/2-(lat-cy)*sy;
    plotted = {cx,cy,sx,sy,width,height};
    if (ocean) for (let i=0;i<108;i++) {
      const top = y(south+(i+1)*step);
      if (top>height || top+sy*step<0) continue;
      for (let j=0;j<128;j++) {
        const left=x(west+j*step), id=i*128+j;
        if (left>width || left+sx*step<0) continue;
        let color = ocean[id] ? "#43525a" : "#252b2c";
        if (metric!=="base" && field?.valid[id]) {
          const value = metric==="prob" ? field.prob[id] : Math.log1p(field.hours[id])/Math.log(101);
          color=colors[Math.round(255*Math.max(0,Math.min(1,value)))];
        }
        ctx.fillStyle=color; ctx.fillRect(left,top,step*sx+.6,step*sy+.6);
      }
    }
    ctx.fillStyle="#e4e7de";ctx.font="11px sans-serif";
    const labels=local ? [cx-.75,cx+.75] : [120,130,140,148];
    for (const lon of labels) ctx.fillText(Number(lon.toFixed(2))+"°E",x(lon)-12,height-4);
    for (const lat of (local?[cy-.75,cy+.75]:[20,30,40])) ctx.fillText(Number(lat.toFixed(2))+"°N",4,y(lat));
    if (!inside || !field) return;
    ctx.strokeStyle="#fff";ctx.lineWidth=1.5;ctx.beginPath();
    ctx.arc(x(scope.lon),y(scope.lat),Math.max(2,scope.radius*sy/111.2),0,2*Math.PI);ctx.stroke();
    ctx.fillStyle="white";ctx.fillRect(x(scope.lon)-1.5,y(scope.lat)-1.5,3,3);
    selected.forEach((p,i)=>{
      const px=x(p.lon),py=y(p.lat);
      ctx.fillStyle="#f9ce76";ctx.beginPath();ctx.arc(px,py,local?8:4,0,2*Math.PI);ctx.fill();
      if(local){ctx.fillStyle="#162a35";ctx.fillText(String(i+1),px-3,py+4);}
    });
  }
  let pendingFocus=incoming.get("focus")==="1";
  function syncOverlay() {
    const engine=el("mapFrame").contentWindow?.OceanEmbedded;
    const regionalView=location.hash==="#region";
    const first=regionalView && engine && fieldDay===scope?.day && field ? selected[0] : null;
    window.OceanChartNavigation?.bindFocus?.(el("regionFocus"),el("mapFrame"),fieldDay,first?.id);
    if(!engine?.setRegional)return;
    if(el("mapWrap").hasAttribute("data-selection-map"))return;
    const visible=location.hash==="#region" || mode==="monthly" && location.hash==="#map";
    engine.setRegional(visible && field ? {field, metric, colors, selected:selected.slice(0,1), day:fieldDay,
      queryCell:window.OceanClassroomQuery?.cell,
      initialFit:regionalView && !incoming.has("plan") && !incoming.has("camera") && !incoming.has("region_rev")} : null,
      regionalView ? el("shellLayers") : null);
    if(first && pendingFocus){pendingFocus=false;engine.focusRegional(fieldDay,first.id);}
  }
  function renderView() {
    const shared=location.protocol!=="file:";
    canvas.hidden=shared;canvas.style.display=shared?"none":"";
    el("regionZoom").hidden=shared;
    syncOverlay();
    el("regionScale").toggleAttribute("data-available", Boolean(field) && metric!=="base");
    el("regionScale").textContent=!field ? "当天暂无预测" : metric==="base" ? (selected.length ? "金色标记为推荐位置" : "当前范围暂无推荐位置") : metric==="hours" ? "预计合计作业时间　0 至 100+ 船·小时" : "出现捕捞作业的概率　0 至 100%";
    el("mapMonthlyLegend").hidden=!(mode==="monthly" && location.hash==="#map" && field && metric!=="base");
    el("mapMonthlyLegend").textContent=fieldDay+" 归档模拟 · "+el("regionScale").textContent;
    el("regionHours").setAttribute("aria-pressed",String(metric==="hours"));
    el("regionBase").setAttribute("aria-pressed",String(metric==="base"));
    el("regionProb").setAttribute("aria-pressed",String(metric==="prob"));
    el("regionZoom").setAttribute("aria-pressed",String(zoom));
    el("regionZoom").disabled=!inGrid(scope.lon,scope.lat);
    el("regionZoom").textContent=zoom?"返回全域":"放大选区";
    paint();
  }
  function render() {
    const day = !scope.rehearsal && archive.days[scope.day] ? scope.day : "";
    el("regionMode").value=mode;
    el("monthReport").hidden=mode!=="monthly";el("monthlySource").hidden=mode!=="monthly";el("legacySource").hidden=mode==="monthly";
    el("regionKind").textContent=mode==="monthly" ? "归档模拟 · 活动前史" : "真实输入 · 事后推理";
    el("regionDay").value=day;
    el("rankTools").hidden=mode!=="monthly" || !field;
    el("regionPickPoint").hidden=mode!=="monthly" || location.protocol==="file:";
    el("regionStatus").textContent=details();
    renderView();
    window.dispatchEvent(new Event("ocean-region-ready"));
  }
  function viewChanged() {
    const url = new URL(location.href);
    writeView(url, true);
    if (location.protocol === "file:") {
      history.replaceState({...history.state, regionalView:url.search}, "");
    } else {
      history.replaceState(history.state, "", url);
    }
    updateLink();
    renderView();
  }
  el("regionMode").value=mode;
  el("regionMode").onchange=e=>{
    mode=e.target.value;generation++;archive=null;loading=null;field=null;fieldDay=null;
    requests.clear();viewChanged();
    window.dispatchEvent(new Event("ocean-region-mode"));
  };
  function selectDay(day) {
    if(!day || !scope)return;
    if((window.OceanCalendar ? OceanCalendar.adapter(day)==="september" : day.startsWith("2024-09-")) && document.querySelector('meta[name="ocean-september"]')){
      const query=new URLSearchParams({day,area:OceanChartNavigation.area(scope)});
      OceanChartNavigation.attach(query,el("mapFrame").contentWindow?.OceanEmbedded,metric);
      location.assign("september.html?"+query);
    }else if(day)change({day,rehearsal:false});
  }
  el("regionDay").onchange=e=>selectDay(e.target.value);
  for (const [id,layer] of [["regionBase","base"],["regionHours","hours"],["regionProb","prob"]])
    el(id).onclick=()=>{metric=layer;viewChanged();};
  el("regionZoom").onclick=()=>{zoom=!zoom;viewChanged();};
  canvas.onclick=event=>{
    if (!plotted || !archive) return;
    const r=canvas.getBoundingClientRect(), {cx,cy,sx,sy,width,height}=plotted;
    const lon=cx+(event.clientX-r.left-width/2)/sx, lat=cy-(event.clientY-r.top-height/2)/sy;
    change({lon:Number(lon.toFixed(4)),lat:Number(lat.toFixed(4))});
  };
  new ResizeObserver(paint).observe(canvas);
  el("rankOrder").onchange=e=>{order=e.target.value;render();};
  el("regionPickPoint").onclick=()=>el("mapFrame").contentWindow?.OceanEmbedded?.control("pickOriginBtn");
  window.OceanRegional = {decode,circleCandidates,locationOf,distance,monthly:()=>mode==="monthly",syncOverlay,writeView,selectDay,
    enter(){if(!entered && monthlyEnabled && newVisit)mode="monthly";entered=true;},
    clearPrivate(){choice=null;frozenPicks=null;el("choiceReason").value="";el("choiceForm").hidden=true;el("savedChoice").hidden=true;if(field && scope)details();},
    decision() {
      if(mode!=="monthly" || !field || fieldDay!==scope.day)return null;
      const {day,lon,lat,radius}=scope;
      const revision=new URL(el("regionLink").href).searchParams.get("region_rev");
      return {day,lon,lat,radius,revision,choice,view:{metric,sort:order,...el("mapFrame").contentWindow?.OceanEmbedded?.camera?.()}};
    },
    restore(plan) {
      const current=this.decision();
      if(!current || ["day","lon","lat","radius","revision"].some(k=>current[k]!==plan[k]) || !plan.candidates.some(p=>p.id===plan.choice))return false;
      frozenPicks=plan.candidates;
      choice=plan.choice;order=plan.view.sort;metric=plan.view.metric;el("rankOrder").value=order;
      el("choiceReason").value=plan.reason;el("choiceForm").hidden=false;details();renderView();
      el("mapFrame").contentWindow?.OceanEmbedded?.restoreCamera(plan.view);
      return true;
    }, async show(next, onChange) {
    const token=generation;
    scope=next; change=onChange;
    const key=JSON.stringify([mode,next.day,next.lon,next.lat,next.radius,next.rehearsal]);
    if(key!==decisionKey){decisionKey=key;choice=null;frozenPicks=null;serverPicks=null;el("choiceReason").value="";el("choiceForm").hidden=true;el("savedChoice").hidden=true;el("choiceStatus").textContent="";}
    if (!inGrid(scope.lon,scope.lat)) zoom=false;
    updateLink();
    if (fieldDay!==next.day || next.rehearsal) {
      field=null;fieldDay=null;selected=[];
      el("regionDay").value="";el("regionScale").textContent="无当日图层";
      el("regionStatus").textContent="正在读取区域归档…";el("regionCell").textContent="";
      el("regionPicks").replaceChildren();el("regionAlternatives").hidden=true;el("regionAt").textContent=next.day;renderView();
    }
    try {
      await load();
      if(scope!==next || token!==generation)return;
      const day=!next.rehearsal && archive.days[next.day] ? next.day : "";
      const useServer=day && mode==="monthly" && !incoming.has("plan") && window.OceanClassroomQuery &&
        (!incoming.has("region_rev") || day!==incoming.get("day") || incoming.get("region_rev")===archive.days[day]?.file);
      const [result,server]=await Promise.all([day ? readDay(day) : null,useServer ? OceanClassroomQuery.circle(next) : null]);
      if(scope!==next || token!==generation)return;
      const point=server?.recommendation;
      serverPicks=server ? (point ? [{id:point.cell,lon:point.lon,lat:point.lat,km:point.distance_km}] : []) : null;
      field=result;fieldDay=day;updateLink();render();
    } catch(error) {
      if(scope!==next || token!==generation)return;
      field=null;fieldDay=null;details();el("rankTools").hidden=true;
      el("regionDay").value=next.day;
      el("regionStatus").textContent=error.message+"，请刷新重试。";renderView();
    }
  }};
})();
