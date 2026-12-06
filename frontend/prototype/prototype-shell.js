(() => {
  const $ = id => document.getElementById(id);
  const buttons = [...document.querySelectorAll(".ri[data-view]")];
  const views = new Map(buttons.map(button => [button.dataset.view, button.getAttribute("aria-label")]));
  const params = new URLSearchParams(location.search);
  const calendar = window.OceanCalendar;
  if(calendar && params.has("day") && !params.has("plan") && !["#user","#data","#status","#cases"].includes(location.hash) && !calendar.available(params.get("day"))){
    calendar.unavailable(params.get("day"));
    return;
  }
  const legacy = "prototype-fishing.html";
  if(document.querySelector('meta[name="ocean-access"][content="public-readonly"]')){
    const link=$("caseWorkbench");
    link.href="?day=2024-08-22&lon=124.5&lat=30.2&radius_km=20&advice=real#cases";
    link.textContent="查看登记海域案例";
  }
  const localFile = location.protocol === "file:";
  if (params.get("view") === "research" || params.get("advice") === "demo" || location.hash === "#prediction") {
    location.replace(legacy + location.search + (location.hash || "#prediction"));
    return;
  }
  const classroom=!localFile && !!document.querySelector('meta[name="ocean-september"]');
  if(classroom){
    document.querySelector('[data-view="home"].view').classList.add("classroom-home");
    document.querySelectorAll("[data-legacy-home]").forEach(element=>element.remove());
    $("classDemos").hidden=!!calendar && !calendar.available("2024-09-02");
    if(calendar)document.querySelector(".archive-picker").hidden=true;
    $("caseTools").open=false;$("caseArchive").open=false;
  }
  const realWeek = Array.from({length:7}, (_, i) => "2024-08-" + (22+i));
  const drillWeek = Array.from({length:7}, (_, i) => "2024-09-" + (11+i));
  function validScope(s) {
    return /^\d{4}-\d\d-\d\d$/.test(s.day) && Number.isFinite(Date.parse(s.day)) &&
      Number.isFinite(s.lon) && Math.abs(s.lon)<=180 && Number.isFinite(s.lat) && Math.abs(s.lat)<=90 &&
      [10,20,30,50,100].includes(s.radius);
  }
  function readScope() {
    const p = new URLSearchParams(location.search), rehearsal = p.get("advice") === "rehearsal";
    if(classroom && !p.has("day") && !p.has("lon") && !p.has("lat") && !p.has("radius_km") && !p.has("advice") &&
        (calendar || ["","#home","#selection","#evidence","#map","#grid-history","#cases"].includes(location.hash))){
      const recent=OceanChartNavigation.recentScope();
      if(recent && validScope(recent) && (!calendar || calendar.available(recent.day)))return {...recent,rehearsal:false};
      return {day:calendar?.defaultDay || "2024-09-02",lon:119.125,lat:24.875,radius:50,rehearsal:false};
    }
    const scope = {day:p.get("day") || (calendar && !rehearsal ? calendar.defaultDay : (rehearsal?drillWeek:realWeek)[0]),
      lon:Number(p.get("lon") ?? 124),lat:Number(p.get("lat") ?? 30),radius:Number(p.get("radius_km") ?? (location.hash==="#region"?50:20))};
    return {...(validScope(scope)?scope:{day:realWeek[0],lon:124,lat:30,radius:20}),rehearsal};
  }
  const pref = {
    get(key) { try { return localStorage.getItem("ocean-v2-"+key); } catch {return null;} },
    set(key,value) { try {localStorage.setItem("ocean-v2-"+key,value);} catch {} }
  };
  let scope=readScope(), view, activeRequest, data=new Map(), failures=new Set(), moduleFrame;
  let updateAreaTools;
  let explicitRadius=params.has("radius_km");
  let alpha = Number(pref.get("sst"));
  if (![.3,.48,.66].includes(alpha)) alpha=.48;
  const week = () => scope.rehearsal?drillWeek:realWeek;
  const md = iso => Number(iso.slice(5,7))+" 月 "+Number(iso.slice(8))+" 日";
  const weekday = iso => "周"+"日一二三四五六"[new Date(iso+"T00:00:00Z").getUTCDay()];
  const coord = () => Math.abs(+scope.lon.toFixed(4))+"°"+(scope.lon<0?"W":"E")+" "+Math.abs(+scope.lat.toFixed(4))+"°"+(scope.lat<0?"S":"N");
  const weekCaption = () => week()[0]+" 至 "+week()[6]+" · "+coord()+" · "+scope.radius+" km";
  const glyph = d => d?.verdict==="值得捕捞"?"go":d?.verdict==="不建议捕捞"?"no":"unknown";
  const map = () => $("mapFrame").contentWindow?.OceanEmbedded;
  let hotspotRequest, hotspotKey, catalog;
  async function syncHotspots(force=false) {
    const day=view==="map" ? scope.day : null;
    const key=day && day+":"+scope.rehearsal;
    if(key===hotspotKey && !force)return;
    hotspotKey=key;
    hotspotRequest?.abort();
    const request=new AbortController();
    hotspotRequest=request;
    $("hotspotLegend").hidden=true;
    $("hotspotRetry").hidden=true;
    $("hotspotDates").value="";
    map()?.setHotspot(null);
    $("hotspotStatus").textContent=day?"正在读取归档…":"";
    if(!day)return;
    try {
      if(!catalog){
        const index=await fetch("/api/historical-hotspots",{signal:request.signal});
        if(!index.ok)throw Error();
        const {dates}=await index.json();
        if(request!==hotspotRequest)return;
        catalog=dates;
        for(const date of dates)$("hotspotDates").add(new Option(date,date));
      }
      if(scope.rehearsal || !catalog.includes(day)){
        $("hotspotStatus").textContent=scope.rehearsal?"选择归档日期可查看真实历史资料":day+" 无归档热点网格";
        return;
      }
      $("hotspotDates").value=day;
      if(!map())return; // The embedded map announces readiness and retries.
      const response=await fetch("/api/historical-hotspots/"+day,{signal:request.signal});
      if(!response.ok)throw Error();
      const field=await response.json();
      if(request!==hotspotRequest)return;
      if(field.source_date!==day)throw Error();
      map().setHotspot(field);
      $("hotspotStatus").textContent=day+" 历史推理快照";
      $("hotspotLegend").hidden=false;
    } catch {
      if(request===hotspotRequest){
        $("hotspotStatus").textContent="归档暂时无法读取";
        $("hotspotRetry").hidden=false;
      }
    }
  }
  function writeUrl() {
    const url=new URL(location.href);
    if(calendar)for(const id of ["ctxDate","regionDay","adviceDate"])calendar.set(id,scope.day);
    updateAreaTools?.(scope);
    if(classroom && !scope.rehearsal && !url.searchParams.has("plan"))OceanChartNavigation.rememberScope(scope);
    for (const [k,v] of Object.entries({day:scope.day,lon:scope.lon,lat:scope.lat,radius_km:scope.radius,advice:scope.rehearsal?"rehearsal":"real"})) url.searchParams.set(k,v);
    url.hash=selectionView()?"selection":gridHistoryView()?"grid-history":view;
    if(!gridHistoryView() && !independentMap() && !selectionView() && !(classroom && ["evidence","user"].includes(view)))
      window.OceanRegional?.writeView(url, ["region","forecast","map","ai"].includes(view));
    if(localFile && url.search!==location.search){
      // A file document can update its fragment in place, but not its query.
      location.replace(url.href);
      return;
    }
    history.replaceState({oceanPage:true},"",url);
  }
  function changeScope(next,fromMap=false) {
    if("radius" in next && next.radius!==scope.radius) explicitRadius=true;
    const merged={...scope,...next};
    if (!validScope(merged) || Object.keys(scope).every(k=>scope[k]===merged[k])) return;
    const switchDay=view==="forecast" && merged.day!==scope.day &&
      ["lon","lat","radius","rehearsal"].every(k=>scope[k]===merged[k]);
    if(classroom){
      const url=new URL(location.href);
      url.searchParams.delete("chart");url.searchParams.delete("area");
      if(merged.day.slice(0,7)!==scope.day.slice(0,7))url.searchParams.delete("revision");
      if(merged.day!==scope.day)url.searchParams.delete("region_rev");
      history.replaceState(history.state,"",url);
    }
    scope=merged;writeUrl();
    syncHotspots();
    if(!fromMap && (view==="map" || view==="region" && !localFile)) map()?.apply(scope);
    if(moduleFrame){
      if(localFile && view==="user")syncPersonalPreview();
      else moduleFrame.contentWindow.OceanEmbedded?.apply(scope);
    }
    refresh({switchDay});
  }
  function gridHistoryView(){return classroom && view==="history" && location.hash==="#grid-history";}
  function selectionView(){return classroom && location.hash==="#selection" && view==="forecast";}
  function chartAddress(focus=false){
    const current=new URL(location.href);
    const stored=current.searchParams.get("chart");
    if(!focus && stored && stored.startsWith("/") && !stored.startsWith("//")){
      const chart=new URL(stored,location.href);
      if(chart.origin===location.origin && ["/","/index.html","/september.html"].includes(chart.pathname) &&
          ["#region","#map"].includes(chart.hash))return chart;
    }
    const url=new URL("index.html",location.href);
    if(septemberDay(scope.day)){
      url.pathname=url.pathname.replace(/index\.html$/,"september.html");
      url.search=new URLSearchParams({day:scope.day,area:current.searchParams.get("area") || OceanChartNavigation.area(scope),
        experiment:!calendar && current.searchParams.get("experiment")==="A"?"A":"B"});
      if(current.searchParams.has("revision") && !(calendar && current.searchParams.get("experiment")==="A"))url.searchParams.set("revision",current.searchParams.get("revision"));
      url.hash="map";
    }else{
      url.search=new URLSearchParams({day:scope.day,lon:scope.lon,lat:scope.lat,radius_km:scope.radius,region_mode:"monthly"});
      if(current.searchParams.has("region_rev"))url.searchParams.set("region_rev",current.searchParams.get("region_rev"));
      url.hash="region";
    }
    if(focus)url.searchParams.set("focus","1");
    return url;
  }
  function go(target) {
    if(classroom && !scope.rehearsal){
      if(["map","region","evidence","user","forecast","history"].includes(target) && ["region","map"].includes(view) && map()){
        const here=new URL(location.href), back=new URL(here);
        back.searchParams.delete("chart");
        OceanChartNavigation.attach(back.searchParams,map(),back.searchParams.get("region_layer"));
        here.searchParams.set("chart",back.pathname+back.search+back.hash);
        history.replaceState(history.state,"",here);
      }
      if(target==="history"){location.hash="grid-history";return;}
      if(target==="forecast"){location.hash="selection";return;}
      if(target==="region" && septemberDay(scope.day)){location.assign(chartAddress());return;}
    }
    if(views.has(target) && target!==view)location.hash=target;
  }
  function setTheme(theme) {
    document.documentElement.dataset.theme=theme;
    const dark=theme==="dark";
    $("themeBtn").setAttribute("aria-label",dark?"切换浅色":"切换深色");
    $("themeLbl").textContent=dark?"浅色":"深色";$("themeIcon").setAttribute("href",dark?"#i-sun":"#i-moon");
    if(moduleFrame){
      if(localFile && view==="user")syncPersonalPreview();
      else if(moduleFrame.contentDocument)moduleFrame.contentDocument.documentElement.dataset.shellTheme=theme;
    }
    pref.set("theme",theme);
  }
  function node(tag,text,className) {
    const el=document.createElement(tag);if(text!=null)el.textContent=text;if(className)el.className=className;return el;
  }
  function dayButtons() {
    const days=week();
    for(const [id,home] of [["homeDays",true],["days",false]]) {
      const container=$(id);
      if(!container)continue;
      if(container.firstElementChild?.dataset.day!==days[0]){
        container.replaceChildren(...days.map(iso=>{
          const btn=node("button",null,home?"day-link":"dbtn");
          btn.dataset.day=iso;
          const shape=node("i");shape.setAttribute("aria-hidden","true");
          if(home)btn.append(shape,node("span",Number(iso.slice(5,7))+"/"+iso.slice(8)+" "+weekday(iso)),node("span",null,"v"));
          else {
            btn.setAttribute("role","radio");
            btn.append(node("span",weekday(iso),"wk"),node("span",iso.slice(8),"dd"),shape);
          }
          return btn;
        }));
      }
      for(const btn of container.children){
        const iso=btn.dataset.day, info=data.get(iso);
        const value=info?.verdict || (failures.has(iso)?"暂时无法查询":"读取中…");
        btn.querySelector("i").className="glyph "+glyph(info);
        if(home)btn.querySelector(".v").textContent=value;
        else {
          btn.setAttribute("aria-checked",String(iso===scope.day));
          btn.tabIndex=iso===scope.day||(!days.includes(scope.day)&&iso===days[0])?0:-1;
        }
        btn.setAttribute("aria-label",iso+" "+weekday(iso)+" "+value);
      }
    }
  }
  function showFront(front) {
    if(front?.status==="available" && Number.isFinite(front.statistics?.mean)) {
      $("frontVal").textContent=front.statistics.mean.toFixed(3)+" °C/100 km";
      $("frontNote").textContent=front.statistics.valid_pixel_count+" / "+front.statistics.pixel_count+" 个有效格心 · "+front.source_version+" · 仅供事后参考。";
    }else {
      $("frontVal").textContent=({missing_day:"本批缺档",restricted:"无权查看",outside_scope:"范围外",no_valid_pixels:"无有效格心"})[front?.status] || "暂无资料";
      $("frontNote").textContent="";
    }
  }
  function renderSources(day){
    const entry=window.OceanClassroomDates.days[day], source=entry?.sources;
    const count=calendar.days.length;
    $("effortDateScope").textContent=entry ? " 本批可选 "+count+" 天，当前日期 "+day+"。" : " "+day+" 尚未开放。";
    const raw=$("sstSource").parentElement.querySelectorAll("a");
    $("sstSource").textContent=source?.sst_product ? day+" · "+source.sst_product+"。海表水温以摄氏度（°C）显示。" :
      (entry ? day+" 的水温产品来源待核。" : day+" 尚未开放。");
    const bounds=source?.bbox;
    $("sstBounds").textContent=Array.isArray(bounds) && bounds.length===4 ? "图层范围：东经 "+bounds[0]+"°–"+bounds[2]+"°、北纬 "+bounds[1]+"°–"+bounds[3]+"°。" : "";
    raw[0].hidden=!source?.sst_product?.includes("OSPO");
    raw[1].hidden=!source?.sst_file?.startsWith("https://");
    if(!raw[1].hidden){raw[1].href=source.sst_file;raw[1].textContent=day+" 原始日档（NetCDF）";}
    const front=$("frontSource").parentElement.querySelector("a"), counts=source?.front_counts;
    front.hidden=!source?.front_file?.startsWith("https://");
    if(!front.hidden)front.href=source.front_file;
    $("frontSource").textContent=!front.hidden ? day+" 的锋线位置取自所列日产品，供查看当天海况。" :
      (entry ? day+" 的锋线产品来源待核。" : day+" 尚未开放。");
    $("frontCount").textContent=Number.isInteger(counts?.comparison) && Number.isInteger(counts?.main) ?
      "50 公里查询圈内的锋线像元：对照海域 "+counts.comparison+" 个，主海域 "+counts.main+" 个。" : "";
  }
  function render() {
    const day=scope.day,record=data.get(day),e=record?.evidence,failed=failures.has(day);
    if(view==="data" && calendar)renderSources(day);
    $("hotspotStudy").hidden=scope.rehearsal || !["2020-01-18","2020-12-31"].includes(day);
    $("hotspotStudyDay").textContent=day;
    const verdict=record?.verdict || (failed?"暂时无法查询":"正在查询…");
    $("ctxDate").value=day;$("ctxArea").textContent=coord();$("ctxRadius").textContent=scope.radius+" km";
    if(view==="user" && localFile){
      const service=new URL("http://127.0.0.1:18147/");
      service.search=new URLSearchParams({day,lon:scope.lon,lat:scope.lat,radius_km:scope.radius,advice:scope.rehearsal?"rehearsal":"real"});
      service.hash="user";$("personalServiceLink").href=service.href;$("personalServiceLink").hidden=false;
    }
    const area=classroom ? OceanChartNavigation.area(scope) : null;
    $("areaName").textContent=classroom ? ({main:"主海域",comparison:"对照海域"}[area] || "自选海域") : (scope.lon===124&&scope.lat===30?"东海固定海域":"所选海域");
    $("areaSummary").textContent=coord()+"，半径 "+scope.radius+" km";
    $("modeReal").setAttribute("aria-pressed",String(!scope.rehearsal));
    $("modeDrill").setAttribute("aria-pressed",String(scope.rehearsal));
    const isolated=scope.rehearsal||e?.scope==="isolated_software_test";
    $("srcBadge").textContent=isolated?"隔离演练 · 合成资料":"真实资料 · 历史回放";
    $("srcBadge").classList.toggle("drill",isolated);
    $("vText").textContent=md(day)+"，"+verdict+"。";$("vGlyph").className="glyph lg "+glyph(record);
    $("vReason").textContent=record?.reason || (failed?"当前资料暂时无法读取。":"");
    $("retryAdvice").hidden=!failed;
    $("frontCard").hidden=isolated;showFront(record?.retrospective_front);
    if(view==="ai"){
      $("analysisContext").textContent=day+" · "+(isolated?"隔离演练":"历史回放")+" · "+coord()+" · "+scope.radius+" km";
      $("analysisVerdict").textContent=verdict;
      $("analysisReason").textContent=$("vReason").textContent;
      $("analysisFront").parentElement.hidden=isolated;
      $("analysisFront").textContent=$("frontVal").textContent;
      $("analysisSource").hidden=!record;
      $("analysisIdentity").textContent=[e?.version,record?.evidence_id].filter(Boolean).join(" · ");
    }
    $("mapGlyph").className=$("vGlyph").className;$("mapDayLabel").textContent=(isolated?"隔离演练 · ":"")+day;
    $("mapVerdict").textContent=verdict;
    const trace=$("trace");trace.replaceChildren();
    const fields=[["目标范围",coord()+" · "+scope.radius+" km"],["目标日",day],
      ["输入版本",e?.version],["签发截止",e?.forecast?.input_cutoff || e?.historical_replay?.unissued?.cutoff],
      ["签发记录",e?.business?.issuance_id],["缺少依据",e?.missing?.join("；")],["证据编号",record?.evidence_id]];
    for(const [name,value] of fields)if(value)trace.append(node("dt",name),node("dd",value));
    dayButtons();
    if(!classroom){
      $("homeWeekTitle").textContent=isolated?"本周回放 · 隔离演练":"本周回放";
      $("homeFootNote").textContent=isolated?"隔离演练结果单列":"七日真实资料回放";
    }
    $("weekCaption").textContent=weekCaption();
    const rows=week().map(d=>data.get(d)), loaded=rows.filter(Boolean).length;
    const issued=rows.filter(r=>["historical_replay_recommendation","reviewed_recommendation"].includes(r?.status)).length;
    const study=rows.find(r=>r?.evidence?.historical_replay)?.evidence.business;
    $("tallyTitle").textContent=(isolated?"隔离演练 ":"真实资料 ")+week()[0]+" 至 "+week()[6];
    $("tally").replaceChildren();
    for(const [label,value] of [["已读日",loaded+"/7"],["明确建议",issued+"/"+loaded],["独立核验",study?.evaluable ?? (loaded===7&&!issued?0:"待核")],["正确 / 核验",study?.evaluable?study.correct+"/"+study.evaluable:"无可计算比例"]]){
      const div=node("div");div.append(node("b",value),node("span",label));$("tally").append(div);
    }
    $("tallyNote").textContent=failures.size?"部分资料未读取成功。":isolated?"本组演练独立计数。":"核验需先有明确签发及获准的独立作业日志。";
    const url=new URL(legacy,location.href);
    url.search=new URLSearchParams({view:"research",advice:"real",day,lon:scope.lon,lat:scope.lat,radius_km:scope.radius});
    if(record && !isolated)url.searchParams.set("evidence_id",record.evidence_id);
    url.hash="prediction";$("researchLink").href=url.href;$("researchLink").hidden=isolated;
    const bars=$("bars");bars.replaceChildren();
    const max=Math.max(1,...rows.map(r=>r?.retrospective_front?.statistics?.mean||0));
    rows.forEach((r,i)=>{
      const mean=r?.retrospective_front?.statistics?.mean, b=node("button",null,"bar-column");
      b.dataset.day=week()[i];const bar=node("i");
      if(Number.isFinite(mean))bar.style.height=mean/max*100+"px";else bar.className="gap";
      const front=r?.retrospective_front, stats=front?.statistics;
      const empty={missing_day:"缺档",no_valid_pixels:"无有效格心",outside_scope:"范围外",restricted:"未开放"};
      const label=Number.isFinite(mean)?mean.toFixed(3):failures.has(week()[i])?"读取失败":empty[front?.status]||(r?"无读数":"读取中");
      b.title=week()[i]+" · "+label+(Number.isFinite(mean)?" °C/100 km":"")+
        (stats?" · 有效格心 "+stats.valid_pixel_count+" / "+stats.pixel_count:"");
      b.setAttribute("aria-label",b.title);
      b.append(bar,node("small",week()[i].slice(8)+"日"),node("small",label));bars.append(b);
    });
  }
  async function readSelectionFile(path,signal){
      const response=await fetch(path,{signal});
      if(response.status===404)return null;
      if(!response.ok)throw Error("读取失败，请重试。");
      return response.json();
    }
  async function selectionForCircle(areaScope,url,signal,evidence){
    const {day,lon,lat,radius}=areaScope;
    const current=window.OceanClassroomDates?.days[day];
    const oldRevision=url.searchParams.get("revision");
    if(window.OceanClassroomQuery && !url.searchParams.has("plan") && (!oldRevision || oldRevision===current?.archive_revision)){
      const server=await OceanClassroomQuery.circle(areaScope,signal);
      return {first:server.recommendation,eligible:server.eligible_count,inputs:server.inputs,
        cutoff:server.cutoff,server};
    }
    const read=path=>readSelectionFile(path,signal);
    let first,ids,inputs,cutoff,targetDigest;
    const grid=window.OceanRegional;
    if(septemberDay(day)){
      const area=url.searchParams.get("area") || OceanChartNavigation.area(areaScope);
      const query=new URLSearchParams({day,area,experiment:!calendar && url.searchParams.get("experiment")==="A"?"A":"B"});
      if(url.searchParams.has("revision") && !(calendar && url.searchParams.get("experiment")==="A"))query.set("revision",url.searchParams.get("revision"));
      const ctx=await read("/api/selection/september/context?"+query);
      if(!ctx)throw Error("当天暂无预测");
      const row=ctx.row, circle=row.areas[area];
      if(circle.lon!==lon || circle.lat!==lat || circle.radius_km!==radius)throw Error("选区与查询坐标不一致");
      first=circle.candidate[0];ids=circle.cells;
      if(!ids && first && evidence){
        const field=await read(ctx.field_url);
        if(!field)throw Error("当天日场暂不可读");
        ids=field.cells.filter(id=>grid.distance(areaScope,grid.locationOf(id))<=radius+1e-9);
      }
      inputs=row.inputs;cutoff=row.cutoff;targetDigest=row.target_sha256;
    }else{
      const archive=await read("/api/selection/archive");
      const file=url.searchParams.get("region_rev") || archive?.days[day]?.file;
      if(!file || !archive?.days[day]?.revisions.includes(file))throw Error("当天暂无预测");
      const row=await read("/api/selection/archive/"+encodeURIComponent(file));
      if(!row || row.day!==day)throw Error("当天暂无预测");
      const field={valid:grid.decode(row.valid),hours:grid.decode(row.hours,true)};
      const points=grid.circleCandidates(field,areaScope,false);
      ids=points.map(p=>p.id);
      const p=points[0];first=p && {...p,cell:p.id,hours:field.hours[p.id]};
      inputs=row.inputs;cutoff=row.cutoff;
    }
    return {first,ids,inputs,cutoff,targetDigest};
  }

  // The standalone chart uses the same dated selection as the recommendation page.
  function septemberDay(day){return calendar ? calendar.adapter(day)==="september" : /^2024-09-/.test(day);}
  function independentMap(){
    return classroom && view==="map" && !scope.rehearsal && (calendar ? calendar.available(scope.day) : /^2024-(08|09)-/.test(scope.day));
  }
  let fittedCircle=null;
  async function showChartCircle(selection,signal){
    const engine=map();
    if(!engine)return; // The iframe's ready event will retry with the current scope.
    const {day,lon,lat,radius}=selection;
    $("ctxDate").value=day;$("ctxArea").textContent=coord();$("ctxRadius").textContent=radius+" km";
    const scopeKey=[lon,lat,radius].join("/");
    function showPoint(point){
      engine.setRegional({standalone:true,day,metric:"base",selected:point?[{...point,id:point.cell}]:[],
        queryCell:window.OceanClassroomQuery?.cell},$("shellLayers"));
      layerSync();
      if(fittedCircle!==scopeKey){
        if(fittedCircle!==null || !OceanChartNavigation.readCamera(params))engine.fitCircle(point);
        fittedCircle=scopeKey;
      }
    }
    $("mapVerdict").textContent="正在读取推荐…";
    $("mapDayLabel").textContent=day;
    engine.setRegional(null,$("shellLayers"));
    try{
      const {first}=await selectionForCircle(selection,new URL(location.href),signal,false);
      if(signal.aborted || engine!==map())return;
      showPoint(first);
      $("mapVerdict").textContent=first?"推荐格 "+first.cell:"这个范围暂无推荐";
    }catch(error){
      if(signal.aborted || engine!==map())return;
      showPoint(null);$("mapVerdict").textContent=error.message;
    }
  }
  async function renderSelection(areaScope,request){
    const {day,lon,lat,radius}=areaScope, signal=request.signal;
    const evidence=view==="evidence", url=new URL(location.href);
    const label=day+" · "+coord()+" · "+radius+" 公里";
    const reading=$("evidenceReading"), result=$("adviceGrid");
    $("ctxDate").value=day;$("ctxArea").textContent=coord();$("ctxRadius").textContent=radius+" km";
    $("adviceDate").value=day;
    for(const button of document.querySelectorAll("[data-shift]")){
      button.disabled=Number(button.dataset.shift)<0 ? day<="2024-08-01" : day>="2024-09-30";
    }
    $("evidenceScope").textContent=label;$("adviceScopeText").textContent=coord()+" · 半径 "+radius+" 公里";
    $("evidenceReturn").href=chartAddress().href;$("adviceLocate").hidden=true;
    result.textContent="正在读取推荐…";reading.replaceChildren(node("p","正在读取当前选区…"));
    function section(title,body){
      const card=node("section",null,"card");card.append(node("h3",title),node("p",body));return card;
    }
    try{
      const {first,ids,eligible,inputs,cutoff,targetDigest,server}=await selectionForCircle(areaScope,url,signal,evidence);
      if(signal.aborted)return;
      if(!first){result.textContent="这个范围暂无推荐";reading.replaceChildren(node("p",result.textContent));return;}
      result.textContent="推荐格 "+first.cell;
      $("adviceLocate").href=chartAddress(true).href;$("adviceLocate").hidden=false;
      if(!evidence)return;
      const history=section("用于预测的记录","模型读取此前同一格的作业小时、船舶在场小时和记录状态，估算当天各格的表观作业量。");
      const decision=section("为什么选格 "+first.cell,"在半径 "+radius+" 公里内的 "+(eligible??ids.length)+" 个合格格中，格 "+first.cell+
        " 的预计作业量排第 1，为 "+first.hours.toFixed(1)+" 船·小时。同值时优先选较近的格，再按格号排序。");
      const check=section("当天记录","正在核对当天的作业量…");
      reading.replaceChildren(history,decision,check);
      const dates=Object.keys(inputs).sort();
      async function effort(iso,hash){
        try{
          const data=await readSelectionFile("/api/fishing/"+iso,signal);
          if(!data || data.date!==iso || hash && data.source_sha256!==hash)return null;
          return new Map(data.cells.map(p=>[(p.lat-18.125)*4*128+(p.lon-118.125)*4,p.hours]));
        }catch(error){if(signal.aborted)throw error;return null;}
      }
      const detail=server ? await OceanClassroomQuery.cell(day,first.cell,signal) : null;
      const snapshots=server ? [] : await Promise.all([...dates.map(d=>effort(d,inputs[d])),effort(day,targetDigest)]);
      if(signal.aborted)return;
      const historyRows=node("ul");
      dates.forEach((d,i)=>{
        const value=detail ? detail.input_observations.find(v=>v.date===d)?.hours : snapshots[i]?.get(first.cell);
        historyRows.append(node("li",d+" · "+(value==null?"该格作业量暂无可核读数":value.toFixed(1)+" 船·小时")));
      });
      history.append(historyRows,node("small","来源 Global Fishing Watch · 信息截止 "+new Date(cutoff).toISOString().slice(0,16).replace("T"," ")+" UTC"));
      const observations=snapshots.at(-1), actual=detail ? detail.observed_hours : observations?.get(first.cell);
      const supported=server ? [] : ids.map(id=>observations?.get(id)).filter(Number.isFinite);
      const rank=server ? server.observed_rank : actual==null ? null : 1+supported.filter(x=>x>actual).length;
      const tied=server ? server.observed_tie : supported.filter(x=>x===actual).length>1;
      check.lastChild.textContent=actual==null?"首选格当天缺少可核验的作业量记录。":
        "格 "+first.cell+" 当天记录 "+actual.toFixed(1)+" 船·小时，在 "+(server?.observed_count??supported.length)+" 个有观测的合格格中"+
        (tied?"并列":"")+"排第 "+rank+"。";
    }catch(error){
      if(signal.aborted)return;
      result.textContent=error.message;reading.replaceChildren(node("p",error.message));
    }
  }
  async function renderGridHistory(selection,signal){
    const {day,radius}=selection, url=new URL(location.href);
    $("ctxDate").value=day;$("ctxArea").textContent=coord();$("ctxRadius").textContent=radius+" km";
    $("historyMap").href=chartAddress().href;url.hash="history";$("historyFront").href=url.href;
    const title=$("historyContext"),list=$("historyColumns"),figure=$("historyFigure");
    title.textContent="正在读取 "+day+" 的推荐格…";list.replaceChildren();figure.hidden=true;
    try{
      const {first,server}=await selectionForCircle(selection,url,signal,false);
      if(signal.aborted)return;
      if(!first){title.textContent=day+" · 这个范围暂无推荐";return;}
      const rows=server ? (await OceanClassroomQuery.cell(day,first.cell,signal)).history.map(r=>({
        iso:r.date,hours:r.hours,failed:r.status==="unavailable"})) : await Promise.all(Array.from({length:7},async (_,index)=>{
        const date=new Date(day+"T00:00:00Z");
        date.setUTCDate(date.getUTCDate()+index-6);
        const iso=date.toISOString().slice(0,10);
        try{
          const data=await readSelectionFile("/api/fishing/"+iso,signal);
          const cell=data?.date===iso && data.source?.unit==="fishing_hours"
            ? data.cells.find(p=>p.lon===first.lon && p.lat===first.lat) : null;
          return {iso,hours:Number.isFinite(cell?.hours)?cell.hours:null};
        }catch(error){
          if(signal.aborted)throw error;
          return {iso,hours:null,failed:true};
        }
      }));
      if(signal.aborted)return;
      const max=Math.max(1,...rows.map(row=>row.hours??0));
      for(const row of rows){
        const item=node("li"), track=node("div",null,"effort-track");
        const value=row.hours==null?(row.failed?"读取失败":"缺记录"):row.hours===0?"0":row.hours.toFixed(1);
        item.dataset.day=row.iso;item.dataset.hours=row.hours??"";
        if(row.hours>0){
          const bar=node("i");bar.style.height=(100*row.hours/max)+"%";track.append(bar);
        }
        item.append(node("strong",value),track,node("time",row.iso.slice(5)));
        list.append(item);
      }
      title.textContent="推荐格 "+first.cell+" · "+rows[0].iso+" 至 "+day+" · 格心 "+first.lon.toFixed(3)+"°E、"+first.lat.toFixed(3)+"°N";
      figure.hidden=false;
    }catch(error){if(!signal.aborted)title.textContent=error.message;}
  }
  async function refresh({switchDay=false}={}) {
    activeRequest?.abort();const request=new AbortController();activeRequest=request;
    const selection={...scope};
    $("mapWrap").toggleAttribute("data-selection-map",independentMap());
    if(gridHistoryView()){
      await renderGridHistory(selection,request.signal);
      return;
    }
    if(independentMap()){
      await showChartCircle(selection,request.signal);
      return;
    }
    if(selectionView() || classroom && view==="evidence" && !selection.rehearsal){
      await renderSelection(selection,request);
      return;
    }
    if(["forecast","map"].includes(view) && window.OceanRegional.monthly()) window.OceanRegional.show(selection,changeScope);
    if(view==="region"){
      $("ctxDate").value=scope.day;$("ctxArea").textContent=coord();$("ctxRadius").textContent=scope.radius+" km";
      window.OceanRegional.show(selection, changeScope);
      return;
    }
    let pendingHint;
    if(switchDay){
      // Keep the last dated result and its evidence together until the new read settles.
      $("ctxDate").value=selection.day;
      dayButtons();
      $("verdictLine").setAttribute("aria-busy","true");
      $("weekCaption").textContent=weekCaption();
      pendingHint=setTimeout(()=>{
        if(request===activeRequest)$("weekCaption").textContent="正在读取 "+md(selection.day)+" 的建议…";
      },220);
      for(const day of data.keys())if(!week().includes(day))data.delete(day);
      for(const day of failures)if(!week().includes(day))failures.delete(day);
    }else{
      data=new Map();failures=new Set();
      $("verdictLine").removeAttribute("aria-busy");
      render();
    }
    if(view==="user" || classroom && view==="home" || calendar && ["data","status","cases"].includes(view))return;
    const timeout=setTimeout(()=>request.abort(),12000);
    const requested=[...new Set([selection.day,...week().filter(day=>!data.has(day))])];
    await Promise.all(requested.map(async day=>{
      try {
        const d=await OceanDailyAdvice({base:"/api",...selection,day,signal:request.signal});
        if(request===activeRequest){data.set(day,d);failures.delete(day);}
      }catch {if(request===activeRequest){data.delete(day);failures.add(day);}}
      if(request===activeRequest && day===selection.day){
        clearTimeout(pendingHint);
        render();
        $("verdictLine").removeAttribute("aria-busy");
      }
    }));
    clearTimeout(pendingHint);clearTimeout(timeout);
    if(request===activeRequest && requested.length>1)render();
  }
  function show() {
    const incoming=location.hash.slice(1),next=classroom && incoming==="grid-history"?"history":classroom && incoming==="selection"?"forecast":views.has(incoming)?incoming:"home";
    scope=readScope();
    if(calendar && !scope.rehearsal && next==="region" && septemberDay(scope.day)){
      location.replace(chartAddress());
      return;
    }
    if(view!==next)fittedCircle=null;
    if(next==="region")window.OceanRegional.enter();
    if(next==="region" && !explicitRadius)scope.radius=50;
    view=next;writeUrl();hideTip();
    syncHotspots();
    for(const b of buttons){if(b.dataset.view===view)b.setAttribute("aria-current","page");else b.removeAttribute("aria-current");}
    const active=$("navTop").querySelector('[aria-current="page"]');
    const indicator=$("railIndicator");
    indicator.hidden=!active;
    if(active)indicator.style.transform="translateY("+active.offsetTop+"px)";
    for(const section of document.querySelectorAll("section.view"))section.hidden=section.dataset.view!==view;
    $("crumbView").textContent="/ "+views.get(view);$("scroll").scrollTop=0;
    $("gridHistory").hidden=!gridHistoryView();$("frontHistory").hidden=gridHistoryView();
    $("selectionAdvice").hidden=!selectionView();$("legacyAdvice").hidden=selectionView();
    const currentEvidence=classroom && view==="evidence" && !scope.rehearsal;
    $("selectionEvidence").hidden=!currentEvidence;$("legacyEvidence").hidden=currentEvidence;
    $("plansReturn").hidden=!classroom || !new URL(location.href).searchParams.has("chart");
    if(!$("plansReturn").hidden)$("plansReturn").href=chartAddress().href;
    const sharedRegion=view==="region" && !localFile;
    $("mapWrap").querySelector(".map-day").hidden=sharedRegion;
    $("mapGlyph").hidden=independentMap();
    $("mapWrap").querySelector(".map-day button").textContent=independentMap()?"选区建议":"看原因";
    const result=$("regionalResult");
    if(view==="forecast" && !selectionView() && window.OceanRegional?.monthly())$("adviceRegionDock").append(result);
    else if(result.parentElement===$("adviceRegionDock"))$("regionResultAnchor").after(result);
    const wrap=$("mapWrap");
    if(sharedRegion && wrap.parentElement!==$("regionMapDock")) { const dock=$("regionMapDock"); if(dock.moveBefore)dock.moveBefore(wrap,null); else dock.append(wrap); }
    else if(!sharedRegion && wrap.parentElement===$("regionMapDock")) { const anchor=$("mapDockAnchor"); if(anchor.parentElement.moveBefore)anchor.parentElement.moveBefore(wrap,anchor.nextSibling); else anchor.after(wrap); }
    if(view==="map" || sharedRegion){
      const frame=$("mapFrame");
      if(!frame.hasAttribute("src"))frame.src=legacy+"?embedded=map";
      else map()?.apply(scope);
    }
    if(!sharedRegion && !(view==="map" && window.OceanRegional.monthly()))map()?.setRegional?.(null);
    moduleFrame?.remove();moduleFrame=null;
    const host=document.querySelector('.view[data-view="'+view+'"] .module-host');
    if(host){
      moduleFrame=node("iframe");moduleFrame.title=views.get(view);
      moduleFrame.src=legacy+"?embedded="+view+(view==="user"?"&view=research":"");
      host.append(moduleFrame);
    }
    refresh();
    if(!matchMedia("(prefers-reduced-motion: reduce)").matches && window.Motion?.animate){
      try {window.Motion.animate(document.querySelector(".view:not([hidden])"),{opacity:[.82,1]},{duration:.16});} catch {}
    }
  }
  const narrow=matchMedia("(max-width:820px)");
  function layers(open){
    $("shellLayers").hidden=!open;
    $("layersToggle").setAttribute("aria-expanded",String(open));
    if(open)layerSync();
  }
  window.addEventListener("ocean-region-mode",show);
  function layerSync(){
    const engine=map();if(!engine)return;
    const flags=engine.layers(),keys={sst:"sst",fronts:"front",acts:"ground",nodata:"nodata"};
    for(const b of $("shellLayers").querySelectorAll("[data-layer]")) b.setAttribute("aria-pressed",String(flags[keys[b.dataset.layer]]));
    const opacity=flags.ground && !engine.restoreSst()?alpha*.22/.48:alpha;
    $("mapWrap").style.setProperty("--sst-alpha",opacity);
    const ramps=engine.gradients();
    document.querySelectorAll(".legend-card .ramp i").forEach((r,i)=>r.style.background=ramps[i]);
    for(const b of $("shellLayers").querySelectorAll("[data-alpha]"))b.setAttribute("aria-pressed",String(Number(b.dataset.alpha)===alpha));
  }
  window.addEventListener("ocean-shell-ready",({detail})=>{
    if(detail.source===$("mapFrame").contentWindow){
      const engine=map();engine.apply(scope,view==="region");
      const camera=window.OceanChartNavigation?.readCamera(params);
      if(camera && ["map","region"].includes(view))engine.restoreCamera(camera);
      if(independentMap())refresh();else window.OceanRegional?.syncOverlay();
      engine.intensity(alpha);layerSync();syncHotspots(true);
    }
    if(moduleFrame?.contentWindow===detail.source){detail.source.OceanEmbedded.apply(scope);detail.source.document.documentElement.dataset.shellTheme=document.documentElement.dataset.theme;}
  });
  // Local file frames have opaque origins. Only exchange public display settings.
  function syncPersonalPreview(){
    moduleFrame?.contentWindow.postMessage({type:"ocean-personal-context",scope,theme:document.documentElement.dataset.theme},"*");
  }
  window.addEventListener("message",event=>{
    if(!localFile || view!=="user" || !moduleFrame || event.origin!=="null" || event.source!==moduleFrame.contentWindow)return;
    if(event.data?.type==="ocean-personal-ready")syncPersonalPreview();
    if(event.data?.type==="ocean-personal-size" && Number.isSafeInteger(event.data.height) && event.data.height>0){
      moduleFrame.style.height=event.data.height+"px";moduleFrame.classList.add("module-ready");
    }
  });
  window.addEventListener("ocean-shell-map-context",({detail})=>{
    if((view==="map" || view==="region" && !localFile)&&detail.source===$("mapFrame").contentWindow)changeScope(detail.scope,true);
  });
  function hideTip(){$("tip").style.opacity=0;}
  function tip(b){
    if(narrow.matches||$("shell").dataset.rail==="open")return;
    const r=b.getBoundingClientRect();$("tip").textContent=b.ariaLabel;$("tip").style.left=r.right+10+"px";$("tip").style.top=r.top+r.height/2+"px";$("tip").style.opacity=1;
  }
  for(const b of buttons){
    b.onclick=()=>{hideTip();go(b.dataset.view);};b.onmouseenter=()=>tip(b);b.onmouseleave=hideTip;
    b.onfocus=()=>{if(b.matches(":focus-visible"))tip(b);};b.onblur=hideTip;
  }
  document.addEventListener("click",event=>{
    const dest=event.target.closest("[data-go]");if(dest)go(dest.dataset.go);
    const btn=event.target.closest("[data-day]");if(btn){changeScope({day:btn.dataset.day});if(view==="home"||view==="history")go("forecast");}
    if(event.target.closest("[data-dismiss]"))event.target.closest("dialog").close();
  });
  $("days").onkeydown=e=>{
    const offset={ArrowLeft:-1,ArrowRight:1,Home:0,End:6}[e.key];if(offset===undefined)return;
    e.preventDefault();const i=e.key==="Home"||e.key==="End"?offset:(week().indexOf(scope.day)+offset+7)%7;
    changeScope({day:week()[i]});$("days").children[i].focus();
  };
  $("modeReal").onclick=()=>{if(scope.rehearsal)changeScope({rehearsal:false,day:realWeek[0]});};
  $("modeDrill").onclick=()=>{if(!scope.rehearsal)changeScope({rehearsal:true,day:drillWeek[0]});};
  $("ctxDate").onchange=e=>{
    if(!e.target.value || !e.target.validity.valid)return;
    if(view==="region")window.OceanRegional.selectDay(e.target.value);
    else changeScope({day:e.target.value});
  };
  $("hotspotDates").onchange=e=>{if(e.target.value)changeScope({day:e.target.value,rehearsal:false});else e.target.value=catalog?.includes(scope.day)?scope.day:"";};
  $("hotspotRetry").onclick=()=>syncHotspots(true);
  $("retryAdvice").onclick=refresh;
  $("scopeToggle").onclick=()=>{
    const f=$("scopeForm").elements;f.lon.value=scope.lon;f.lat.value=scope.lat;f.radius.value=scope.radius;$("scopeDialog").showModal();
  };
  $("adviceScope").onclick=()=>$("scopeToggle").click();
  $("adviceDate").onchange=e=>{if(e.target.value && e.target.validity.valid)changeScope({day:e.target.value});};
  if(calendar){
    calendar.bind("ctxDate",day=>view==="region" ? window.OceanRegional.selectDay(day) : changeScope({day}));
    calendar.bind("adviceDate",day=>changeScope({day}));
    calendar.bind("regionDay",day=>window.OceanRegional.selectDay(day));
    updateAreaTools=calendar.areaTools($("regionScope"),next=>changeScope(next));
    for(const button of document.querySelectorAll("[data-shift]"))button.hidden=true;
  }
  for(const control of document.querySelectorAll("[data-shift]")){
    control.onclick=()=>{
      const date=new Date(scope.day+"T12:00:00Z");date.setUTCDate(date.getUTCDate()+Number(control.dataset.shift));
      const day=date.toISOString().slice(0,10);
      if(day>="2024-08-01" && day<="2024-09-30")changeScope({day});
    };
  }
  $("regionScope").onclick=()=>$("scopeToggle").click();
  $("scopeForm").onsubmit=e=>{e.preventDefault();const f=e.currentTarget.elements;changeScope({lon:f.lon.valueAsNumber,lat:f.lat.valueAsNumber,radius:Number(f.radius.value)});$("scopeDialog").close();};
  $("layersToggle").onclick=()=>layers($("shellLayers").hidden);layers(false);
  narrow.addEventListener("change",()=>{layers(!narrow.matches);hideTip();});
  $("shellLayers").onclick=e=>{
    const b=e.target.closest("button");if(!b||!map())return;
    if(b.dataset.layer){
      const keys={sst:"sst",fronts:"front",acts:"ground",nodata:"nodata"};
      map().toggle(keys[b.dataset.layer]);
      if(b.dataset.layer==="fronts" && map().layers().band!==map().layers().front)map().toggle("band");
      if(b.dataset.layer==="fronts" && map().layers().coldwarm!==map().layers().front)map().toggle("coldwarm");
    }
    if(b.dataset.alpha){alpha=Number(b.dataset.alpha);pref.set("sst",alpha);map().intensity(alpha);}
    layerSync();
  };
  document.querySelectorAll(".map-ctrl button").forEach((b,i)=>b.onclick=()=>map()?.control(["zoomIn","zoomOut","recenter"][i]));
  $("railToggle").onclick=()=>{const open=$("shell").dataset.rail!=="open";$("shell").dataset.rail=open?"open":"closed";$("railToggle").setAttribute("aria-expanded",String(open));$("railToggle").setAttribute("aria-label",open?"收起侧栏":"展开侧栏");hideTip();};
  $("themeBtn").onclick=()=>setTheme(document.documentElement.dataset.theme==="dark"?"light":"dark");
  $("moreBtn").onclick=()=>{
    const nav=$("extraNav");nav.replaceChildren();
    for(const key of ["history","ai","evidence","cases","data","status","region"]){const b=node("button",views.get(key),"btn");b.onclick=()=>{$("moreDialog").close();go(key);};nav.append(b);}
    const theme=node("button",$("themeBtn").ariaLabel,"btn");theme.onclick=()=>{$("themeBtn").click();$("moreDialog").close();};nav.append(theme);$("moreDialog").showModal();
  };
  // Going back to another page in this shell keeps the most recently applied fishing area.
  window.addEventListener("popstate",event=>{
    const target=location.hash.slice(1);
    if(event.state?.oceanPage && views.has(target)){view=target;writeUrl();show();}
  });
  window.addEventListener("hashchange",()=>{
    const fragment=location.hash.slice(1);
    if(fragment!==view || fragment==="history" && !$("gridHistory").hidden ||
        fragment==="forecast" && !$("selectionAdvice").hidden)show();
  });
  window.addEventListener("online",refresh);
  window.addEventListener("pageshow",e=>{if(e.persisted)show();});
  setTheme(pref.get("theme")==="light"?"light":"dark");show();
})();
