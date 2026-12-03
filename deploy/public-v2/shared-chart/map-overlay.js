// Runs in the existing chart frame, using its active projection for drawing and hit tests.
const regionChartOverlay = (() => {
  let scope, point, request, key, rows, native, loadedDay;
  // The builder fills both lists from the verified release manifest.
  const regionalDays=new Set(CHART_PUBLIC_DAYS), nativeDays=new Set(CHART_NATIVE_DAYS);
  function status(message,retry=false,observed=false) {
    const doc=window.frameElement?.ownerDocument;
    if (doc?.getElementById("chartScopeStatus")) {
      doc.getElementById("chartScopeStatus").textContent=message;
      doc.getElementById("chartScopeRetry").hidden=!retry;
      doc.body.toggleAttribute("data-circle-observations",observed);
    }
  }
  function outside(lon,lat,padX=0,padY=0) {
    if (!native) return true;
    const [west,south,east,north]=native.bounds;
    return lon+padX<west || lon-padX>=east || lat+padY<south || lat-padY>=north;
  }
  function frameSelection(selection) {
    const {lon,lat,radius}=selection, water=parent.OceanPublicRegion.waterDay(selection.day);
    let x=lon,y=lat;
    const halfY=Math.max(.25,radius/111.195+.125);
    let height=2.8*halfY, width=height/Math.max(.01,Math.cos(lat*Math.PI/180));
    if (water && !water.scoped) {
      const [west,south,east,north]=water.bounds;
      if (lon<west || lon>=east || lat<south || lat>=north) {
        // Keep an explicit query near the regional survey in view together with observed water.
        // Very distant bookmarks retain their camera and offer the same move-to-water button.
        const [wx,wy]=water.center;
        if (Math.abs(wx-lon)<12 && Math.abs(wy-lat)<12) {
          x=(lon+wx)/2;y=(lat+wy)/2;
          width+=1.3*Math.abs(wx-lon)+1;height+=1.3*Math.abs(wy-lat)+1;
        }
      }
    }
    centerOn(x,y,OFMap.zoomForSpan(Math.max(width,height*(PX_LAT/PX_LON)*mapAspect())));
  }
  async function load(selection,force=false,keepCamera=false) {
    const {day,lon,lat,radius}=selection, next=[day,lon,lat,radius].join("/");
    if (!force && next===key) return;
    const opening=loadedDay==null, dayChanged=loadedDay!==day;
    loadedDay=day;native=parent.OceanPublicRegion.waterDay(day);
    const offSurvey=native && outside(lon,lat);
    const waterButton=window.frameElement?.ownerDocument.getElementById("waterCenter");
    if (waterButton) waterButton.hidden=!offSurvey;
    if (!keepCamera && ((opening && (native || regionalDays.has(day))) || (dayChanged && offSurvey && !native.scoped))) frameSelection(selection);
    $("mapEmpty").style.pointerEvents="none";
    key=next;request?.abort();rows=null;status("");drawMap();
    if (!nativeDays.has(day) && !regionalDays.has(day)) status("当天暂无公开海温图");
    if (offSurvey && !native.scoped) status("观测中心在当天海温图外");
    if (selection.rehearsal || !regionalDays.has(day) || lon<118 || lon>=150 || lat<18 || lat>=45) return;
    if (nativeDays.has(day) && native) {
      const dy=radius/110+.125,dx=radius/(110*Math.cos(lat*Math.PI/180))+.125;
      if (!outside(lon-dx,lat-dy) && !outside(lon+dx,lat+dy)) return;
    }
    request=new AbortController();
    const {signal}=request;
    try {
      const query=new URLSearchParams({lon,lat,radius_km:radius});
      const res=await fetch("/api/classroom/dates/"+day+"/chart-observations?"+query,{signal,cache:"no-store"});
      if (!res.ok) throw Error();
      const data=await res.json();
      if (signal.aborted || key!==next) return;
      if (data.day!==day || data.lon!==lon || data.lat!==lat || data.radius_km!==radius) throw Error();
      rows=new Map(data.cells.map(r=>[r.cell,r]));
      if (waterButton && rows.size && [...rows.values()].some(r=>r.environment?.sst_center_c!=null))
        waterButton.hidden=true;
      status(rows.size?"圈内 0.25° 格点 · 色块为格心水温，◇ 为锋面检出，● 为有作业、○ 为零小时":"查询圈内没有 0.25° 格心",false,true);
      drawMap();renderProbe();
    } catch {if (!signal.aborted) {key=null;status("圈内格点读取失败",true);}}
  }
  function front(e) {
    if (!e?.water_pixels) return "无适用水面资料";
    if (e.front_positive_pixels>0) return "检出 "+e.front_positive_pixels+" 个像元"+(e.front_missing_pixels?"（部分覆盖）":"");
    return e.front_missing_pixels?"覆盖不足":"有效未检出";
  }
  function observations(stage) {
    if (!rows || globeMode()) return;
    for (const row of rows.values()) {
      const {lon,lat,cell,environment:e,observed_hours:hours}=row;
      if (!outside(lon,lat,.125,.125)) continue;
      const d=OFMap.boxPath([lon-.125,lat-.125,lon+.125,lat+.125],_view);
      if (!d || (!e?.water_pixels && hours==null)) continue;
      const g=el("g",{"data-observed-cell":cell},stage), [x,y]=xy(lon,lat);
      if (state.layers.sst && e?.sst_center_c!=null)
        el("path",{d,fill:sstColor(e.sst_center_c),opacity:OFColors.sstOpacity(),"data-value-c":e.sst_center_c},g);
      if (state.layers.nodata && e?.water_pixels && e.sst_center_c==null)
        el("path",{d,fill:"url(#sstMissingHatch)"},g);
      if (state.layers.front && e?.front_positive_pixels>0)
        el("path",{d:`M ${x},${y-5} l 5,5 -5,5 -5,-5 Z`,stroke:"#fff",fill:"none","data-front-pixels":e.front_positive_pixels},g);
      if (state.layers.ground && hours!=null)
        el("circle",{cx:x,cy:y,r:3,fill:hours===0?"none":"#cfbfed",stroke:"#e1d7ee","data-effort-hours":hours},g);
    }
  }
  function probe(lon,lat) {
    if (!rows || lon<118 || lon>=150 || lat<18 || lat>=45) return null;
    const r=rows.get(Math.floor((lat-18)*4)*128+Math.floor((lon-118)*4));
    if (!r || !outside(r.lon,r.lat,.125,.125)) return null;
    const e=r.environment, hours=r.observed_hours;
    const line=(k,v)=>'<div class="mp-row"><span>'+k+'</span><strong>'+v+'</strong></div>';
    return '<div class="mp-coord">格 '+r.cell+' · '+fmtCoord(r.lon,r.lat)+'</div>'+
      line("格心水温",e?.sst_center_c==null?"缺测":e.sst_center_c.toFixed(2)+" °C")+
      line("原始锋面",front(e))+line("实测作业量",hours==null?"无记录，覆盖未知":hours.toFixed(2)+" 船·小时");
  }
  function nonblocking() {return scope || rows!=null || (loadedDay && !nativeDays.has(loadedDay) && !regionalDays.has(loadedDay));}
  function ring(stage) {
    if (!scope && ![50,100].includes(state.range)) return false;
    const rad = Math.PI/180, phi = state.lat*rad, delta = state.range/6371;
    const points = Array.from({length:97}, (_, i) => {
      const angle = i*Math.PI/48;
      const lat = Math.asin(Math.sin(phi)*Math.cos(delta)+Math.cos(phi)*Math.sin(delta)*Math.cos(angle));
      const lon = state.lon+Math.atan2(Math.sin(angle)*Math.sin(delta)*Math.cos(phi),Math.cos(delta)-Math.sin(phi)*Math.sin(lat))/rad;
      return [lon,lat/rad];
    });
    if (!globeMode() || points.every(p => OFMap.visible(...p,_view)))
      el("path",{d:pathOf(points),fill:"none",stroke:"#61ddd3","stroke-width":2,"vector-effect":"non-scaling-stroke","data-radius-km":state.range},stage);
    return true;
  }
  function draw(stage) {
    if (!point || scope?.day!==state.date || (globeMode() && !OFMap.visible(point.lon,point.lat,_view))) return;
    const {lon,lat,cell} = point, half=.125;
    const d=OFMap.boxPath([lon-half,lat-half,lon+half,lat+half],_view);
    if (!d) return;
    const g=el("g",{"data-region-cell":cell},stage), [x,y]=xy(lon,lat);
    el("path",{d,fill:"rgba(255,210,114,0.08)",stroke:"#ffcf70","stroke-width":2.5,"vector-effect":"non-scaling-stroke"},g);
    el("circle",{cx:x,cy:y,r:3.5,fill:"#ffcf70"},g);
    el("text",{x:x+7,y:y-6,fill:"#ffd681",stroke:"#1e242a","stroke-width":3,"paint-order":"stroke","font-size":15,"font-weight":700},g).textContent=cell;
  }
  function set(next,best,fit) {
    scope=next; point=best;
    if (fit && scope) frameSelection(scope);
    drawMap();
  }
  function locate() {
    if (!point || scope?.day!==state.date) return;
    state.probe=null;hoverPt=null;centerOn(point.lon,point.lat);renderProbe();
  }
  function click(lon,lat) {
    return !!window.frameElement && !!parent.OceanPublicRegion?.click(lon,lat);
  }
  return {ring,draw,set,locate,click,load,observations,probe,nonblocking};
})();
