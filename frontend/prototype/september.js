(() => {
  "use strict";
  const el = id => document.getElementById(id);
  const initial = new URLSearchParams(location.search);
  const calendar=window.OceanCalendar;
  let updateAreaTools;
  if(calendar && initial.has("day") && !initial.has("plan") && !calendar.available(initial.get("day"))){
    calendar.unavailable(initial.get("day"));
    return;
  }
  if(calendar && !initial.has("plan") && calendar.adapter(initial.get("day"))==="monthly"){
    const origin=calendar.legacyArea(initial.get("area"));
    if(origin){
      const url=new URL("index.html",location.href);
      url.search=new URLSearchParams({day:initial.get("day"),lon:origin.lon,lat:origin.lat,radius_km:origin.radius,region_mode:"monthly",advice:"real"});
      url.hash="region";
      location.replace(url);
      return;
    }
  }
  let arrivalCamera = initial.has("plan") && !initial.has("returnView") ? null : OceanChartNavigation.readCamera(initial);
  if ((!initial.has("plan") || initial.has("returnView")) && ["hours","prob"].includes(initial.get("region_layer")))
    el("mapMetric").value=initial.get("region_layer");
  const days = calendar?.days || Array.from({length:30}, (_, i) => "2024-09-" + String(i+1).padStart(2, "0"));
  function dateGroup(label, dates) {
    const group=document.createElement("optgroup");
    group.label=label;
    for(const day of dates)group.append(new Option(day,day));
    return group;
  }
  el("day").append(dateGroup(calendar?"当前批次":"2024 年 9 月",days));
  if(!calendar)fetch("/api/selection/archive",{cache:"no-store"}).then(response=>{
    if(!response.ok)throw Error("无法读取八月日期");
    return response.json();
  }).then(archive=>{
    const dates=Object.keys(archive.days).filter(day=>/^2024-08-\d{2}$/.test(day)).sort();
    if(dates.length)el("day").append(dateGroup("2024 年 8 月",dates));
  }).catch(()=>{}); // September has its own archive and remains available.
  const names = {main:"主海域",comparison:"对照海域",low:"低活跃样本",mid:"中活跃样本",high:"高活跃样本",sample:"抽样合计"};
  function areaOption(id,lon,lat,radius){
    const option=new Option((names[id]||(id.startsWith("q:")?"自选海域":id))+" · "+lon+"°E "+lat+"°N",id);
    Object.assign(option.dataset,{lon,lat,radius});
    return option;
  }
  // Keep a destination's location visible even if its first daily request fails.
  function selectPendingArea(id){
    if(!Array.from(el("area").options).some(item=>item.value===id)){
      const coords=id==="main"?[124,30,50]:id==="comparison"?[119.125,24.875,50]:
        id.startsWith("q:")?id.slice(2).split(",").map(Number):[];
      if(coords.length===3 && coords.every(Number.isFinite) && Math.abs(coords[0])<=180 &&
         Math.abs(coords[1])<=90 && [10,20,30,50,100].includes(coords[2]))
        el("area").add(areaOption(id,...coords));
    }
    el("area").value=id;
  }
  const reasons = {paired:"双方首选均可核验",single_candidate:"仅一个候选格",no_candidate:"零候选格",missing_target:"缺目标日档案",missing_prediction:"至少一方缺预测",insufficient_observations:"可核验格少于两个",unobserved_choice:"至少一方首选格缺观测"};
  const colors = Array.from({length:256}, (_,i) => {
    const a=[[38,72,93],[57,141,146],[144,200,145],[249,206,118]], k=Math.min(2,Math.floor(i/85));
    return "rgb("+a[k].map((v,c)=>Math.round(v+(a[k+1][c]-v)*(i/85-k))).join(",")+")";
  });
  const fmt = x => typeof x==="number" && Number.isFinite(x) ? x.toFixed(2) : "—";
  const cache = new Map();
  async function read(url) {
    if (!cache.has(url)) cache.set(url,fetch(url).then(r=>{
      if (!r.ok) throw Error("资料读取失败（HTTP "+r.status+"）");
      return r.json();
    }).catch(err=>{cache.delete(url);throw err;}));
    return cache.get(url);
  }
  function link(experiment,day,area,report,plan=null) {
    const url=new URL(location.href);
    const previous=new URLSearchParams(url.search);
    url.search=new URLSearchParams({experiment,day,area});
    if(active?.row.experiment===experiment)url.searchParams.set("revision",active.revision);
    else if(previous.get("experiment")===experiment && previous.has("revision"))url.searchParams.set("revision",previous.get("revision"));
    if(plan)url.searchParams.set("plan",plan.id);
    url.hash=report?"report":"map";
    return url.href;
  }
  function showLink() {
    if(calendar ? calendar.adapter(el("day").value)==="monthly" : el("day").value.startsWith("2024-08-")){
      const option=el("area").selectedOptions[0];
      if(!option?.dataset.lon)return;
      const query=new URLSearchParams({day:el("day").value,lon:option.dataset.lon,
        lat:option.dataset.lat,radius_km:option.dataset.radius,region_mode:"monthly",advice:"real"});
      OceanChartNavigation.attach(query,engine(),el("mapMetric").value);
      location.assign("index.html?"+query+"#region");
      return;
    }
    const url=link(el("experiment").value,el("day").value,el("area").value || "main",location.hash==="#report");
    history.pushState(null,"",url);
    load();
  }
  let generation=0, overlay=null, active=null, saved=null, member=null, choice=null, questionId=0;
  async function api(path, options={}) {
    const response=await fetch("/api/selection/"+path,{cache:"no-store",...options});
    const data=await response.json();
    if(!response.ok){
      const err=Error(response.status===401?"请登录组员身份":response.status===404?"方案或版本无法读取":typeof data.detail==="string"?data.detail:"请求失败");
      err.status=response.status;
      throw err;
    }
    return data;
  }
  function post(data){return {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)};}
  function safeHref(url){
    const target=new URL(url,location.href);
    if(target.origin!==location.origin)throw Error("来源链接与本站不符");
    return target.href;
  }
  function sessionUI(){
    el("studyLogin").hidden=!!member;
    el("who").textContent=member?"当前组员 · "+member.name:"访客 · 登录后可保存方案及提问";
    el("analysis").hidden=!(member && active);
    el("consentRow").hidden=!(saved?.reason && member);
    el("saveForm").hidden=!(member && choice);
  }
  function clearPrivate(){
    choice=null;saved=null;questionId++;
    el("chosen").textContent="";
    for(const id of ["saveStatus","answer","ask","reason"]) {
      if(el(id).tagName==="INPUT")el(id).value="";else el(id).textContent="";
    }
    el("cites").replaceChildren();el("consent").checked=false;el("reopen").hidden=true;
    sessionUI();
  }
  function selectChoice(method,point){
    choice={method,choice:point.cell};
    el("chosen").textContent=(method==="candidate"?"模型":"基线")+"候选 · 格 "+point.cell+" · "+fmt(point.hours)+" 船·小时";
    sessionUI();
  }
  el("studyLogin").onsubmit=async event=>{
    event.preventDefault();
    const key=el("studyKey").value;el("studyKey").value="";
    try{await api("session",{method:"POST",headers:{Authorization:"Bearer "+key}});await load();}
    catch(error){el("who").textContent=error.message;}
  };
  el("saveForm").onsubmit=async event=>{
    event.preventDefault();
    if(!choice || !member || !active)return;
    const snap=active, picked=choice;
    try{
      const plan=await api("september/plans",post({experiment:snap.row.experiment,day:snap.row.day,area:el("area").value,revision:snap.revision,...picked,reason:el("reason").value}));
      if(snap!==active || picked!==choice)return;
      saved=plan;el("reopen").href=link(plan.experiment,plan.day,plan.area,false,plan);el("reopen").hidden=false;
      history.replaceState(null,"",el("reopen").href);
      el("switch").href=link(plan.experiment,plan.day,plan.area,true,plan);
      el("saveStatus").textContent="已保存 · "+plan.id.slice(0,8);sessionUI();
    }catch(error){if(snap===active)el("saveStatus").textContent=error.message;}
  };
  el("studyQuestion").onsubmit=async event=>{
    event.preventDefault();if(!active || !member)return;
    const snap=active, id=++questionId, share=Boolean(saved && el("consent").checked);
    el("consent").checked=false;
    el("answer").textContent="读取只读统计…";el("cites").replaceChildren();
    try{
      const response=await api("september/questions",post({experiment:snap.row.experiment,day:snap.row.day,area:el("area").value,revision:snap.revision,question:el("ask").value,include_reason:share,...(share?{plan_id:saved.id}:{})}));
      if(snap!==active || id!==questionId)return;
      el("answer").textContent=response.answer;
      for(const item of response.sources||[]){
        const a=document.createElement("a");a.href=safeHref(item.href);a.textContent=item.label;el("cites").append(a);
      }
    }catch(error){if(snap===active && id===questionId)el("answer").textContent=error.message;}
  };
  function engine(){return el("chart").contentWindow?.OceanEmbedded;}
  function auxiliaryAddress(target) {
    if(!overlay || !active)return null;
    const scope=overlay.scope, chart=new URL(location.href);
    chart.hash="map";
    chart.searchParams.set("returnView","1");
    OceanChartNavigation.attach(chart.searchParams,engine(),el("mapMetric").value);
    const url=new URL("index.html",location.href);
    url.hash=target;
    url.search=new URLSearchParams({day:scope.day,lon:scope.lon,lat:scope.lat,radius_km:scope.radius,
      experiment:active.row.experiment,area:el("area").value,revision:active.revision,chart:chart.pathname+chart.search+chart.hash});
    return url;
  }
  for(const [id,target] of [["studyBack","selection"],["toEvidence","evidence"],["toHistory","grid-history"],["toPlans","user"]]){
    const anchor=el(id);
    for(const event of ["focus","pointerdown","contextmenu","click"]){
      anchor.addEventListener(event,()=>{const url=auxiliaryAddress(target);if(url)anchor.href=url.href;});
    }
  }
  let positioned=null,pendingFocus=initial.get("focus")==="1";
  function paint() {
    const map=engine();
    if(!map || !overlay) return;
    const {area,scope,field}=overlay;
    const changedCircle=positioned && positioned!==overlay && (positioned.scope.lon!==scope.lon || positioned.scope.lat!==scope.lat || positioned.scope.radius!==scope.radius);
    if(positioned!==overlay){
      const moved=!positioned || changedCircle;
      map.apply(scope,true);
      if(arrivalCamera){map.restoreCamera(arrivalCamera);arrivalCamera=null;}
      else if(moved && positioned)map.restoreCamera({center_lon:scope.lon,center_lat:scope.lat,zoom:2.1});
      positioned=overlay;
    }
    const metric=el("mapMetric").value;
    if(!field){
      map.setRegional(null,el("chartFeatures"));
      el("chartLegend").textContent="当天暂无预测图层";
    }else{
      const picks=area[el("markers").value];
      map.setRegional({day:scope.day,field,metric,colors,selected:picks.slice(0,1).map(p=>({...p,id:p.cell})),
        queryCell:active?.fromClassroom ? window.OceanClassroomQuery.cell : null,
        initialFit:!initial.has("camera") && !initial.has("plan") && !initial.has("revision")},el("chartFeatures"));
      if(calendar && changedCircle)map.fitCircle(picks[0]);
      OceanChartNavigation.bindFocus(el("studyFocus"),el("chart"),scope.day,picks[0]?.cell);
      el("chartLegend").textContent=metric==="base"?(picks.length?"金色标记为推荐位置":"当前海域暂无推荐位置"):metric==="prob"?"模型估算的捕捞作业出现概率　0 至 100%":"模型预计作业时间　0 至 100+ 船·小时";
    }
    if(pendingFocus && field && area[el("markers").value][0]){
      pendingFocus=false;
      map.focusRegional(scope.day,area[el("markers").value][0].cell);
    }
    const flags=map.layers();
    for(const input of document.querySelectorAll("#chartFeatures [data-layer]"))input.checked=!!flags[input.dataset.layer];
  }
  window.addEventListener("ocean-shell-ready",()=>{positioned=null;paint();});
  for(const input of document.querySelectorAll("#chartFeatures [data-layer]")){
    input.onchange=()=>{const map=engine();if(map && !!map.layers()[input.dataset.layer]!==input.checked)map.toggle(input.dataset.layer);};
  }
  for(const button of document.querySelectorAll("[data-control]"))button.onclick=()=>engine()?.control(button.dataset.control);
  el("mapMetric").onchange=paint;
  el("markers").onchange=()=>{if(active){showPicks(active.row.areas[el("area").value]);paint();}};
  function showPicks(area) {
    const section=el("methods");
    section.replaceChildren();el("methodDetails").replaceChildren();
    for(const [key,label,actual,loss] of [
      ["candidate","候选模型",area.model_actual,area.model_loss],
      ["baseline","连续 effort 基线",area.baseline_actual,area.baseline_loss]
    ]){
      if(active?.fromClassroom && key!=="candidate")continue;
      const h=document.createElement("h3"), list=document.createElement("ol"), p=document.createElement("p");
      h.textContent=label;
      const ordered=el("order").value==="distance"?[...area[key]].sort((a,b)=>a.distance_km-b.distance_km || a.cell-b.cell):area[key];
      for(const point of ordered){
        const rank=area[key].indexOf(point),first=area[key][0];
        const item=document.createElement("li");
        item.textContent=(rank===0?"推荐位置":"备选 "+rank)+" · "+point.lon.toFixed(3)+"°E、"+point.lat.toFixed(3)+"°N · 预计合计作业 "+fmt(point.hours)+" 船·小时 · 距圆心 "+fmt(point.distance_km)+" km"+(point.prob==null?"":" · 出现捕捞作业的概率 "+fmt(point.prob*100)+"%");
        if(rank===0 && key===el("markers").value)
          list.prepend(OceanChartNavigation.recommendation(item,area,point,point.distance_km,point.hours));
        if(active?.fromClassroom){if(rank===0)section.append(item);continue;}
        const pick=document.createElement("button");pick.type="button";pick.className="btn";pick.textContent="选为我的方案";pick.dataset.method=key;pick.dataset.cell=point.cell;
        pick.onclick=()=>{saved=null;el("consent").checked=false;el("reopen").hidden=true;el("saveStatus").textContent="";selectChoice(key,point);};
        item.append(" ",pick);
        if(rank===0 && key===el("markers").value)section.append(item);
        else list.append(item);
      }
      if(active?.fromClassroom){el("methodDetails").append(list);continue;}
      p.textContent=(area[key].length?"首选实测 "+fmt(actual)+" · 选择损失 "+fmt(loss):"本方法无候选");
      el("methodDetails").append(h,list,p);
    }
    if(!section.childElementCount)section.textContent="这个范围暂无推荐";
  }
  el("order").onchange=()=>{if(active)showPicks(active.row.areas[el("area").value]);};
  function showReport(data,x,area) {
    const body=el("summaryRows");body.replaceChildren();
    for(const [key,row] of Object.entries(data.groups)){
      const line=body.insertRow();
      for(const value of [names[key]||key,row.paired+" / "+row.planned,fmt(row.model_loss),fmt(row.baseline_loss),fmt(row.delta),row.model_hits+" / "+row.baseline_hits])
        line.insertCell().textContent=value;
    }
    el("dates").replaceChildren(...days.map(day=>{
      const a=document.createElement("a");a.href=link(x,day,area,false,saved?.day===day?saved:null);a.textContent=day.slice(-2)+" 日";return a;
    }));
    const g=data.grid;
    el("grid").textContent=g ? "格点可比 "+g.paired+" / "+g.planned+" · 小时 MAE（模型／基线）"+fmt(g.model_mae)+" / "+fmt(g.baseline_mae)+" 船·小时 · 活动 AP "+fmt(g.model_ap)+" / "+fmt(g.baseline_ap) : "";
    el("gridFile").href=safeHref(active.grid_url);
    el("sampleFile").href=safeHref(active.samples_url);
    el("sealFile").href=safeHref(active.seal_url);
    el("report").hidden=false;
  }
  async function classroomContext(day,id,entry) {
    const origin=calendar.legacyArea(id);
    if(!origin)throw Error("此选区无可用坐标。");
    const answer=await OceanClassroomQuery.circle({day,...origin});
    const areas={};
    for(const key of new Set(["main","comparison",...Object.keys(OceanClassroomDates.research_areas || {}),id])){
      const p=calendar.legacyArea(key);
      areas[key]={lon:p.lon,lat:p.lat,radius_km:p.radius};
    }
    Object.assign(areas[id],{candidate:answer.recommendation?[answer.recommendation]:[],
      eligible:answer.eligible_count,observed:answer.observed_count,model_actual:answer.observed_hours});
    return {fromClassroom:true,revision:entry.archive_revision,field_url:"/"+entry.products.prediction.file.replace(/^frontend\/prototype\//,""),
      csv_url:"/data/september/B/monthly.csv",row:{experiment:"B",day,areas,lead_days:entry.lead_days,
        cutoff:answer.cutoff,input_days:Object.keys(answer.inputs).sort(),version:entry.version}};
  }
  async function load() {
    const counter=++generation, query=new URLSearchParams(location.search);
    const report=location.hash==="#report";
    el("daily").hidden=el("report").hidden=true;
    overlay=null;active=null;clearPrivate();engine()?.setRegional(null);
    OceanChartNavigation.bindFocus(el("studyFocus"),el("chart"),null,null);
    el("csv").removeAttribute("href");el("switch").removeAttribute("href");
    el("scopeRadius").textContent="";
    for(const id of ["methodDetails","inputs","score","methods","chartLegend"])el(id).replaceChildren();
    el("status").textContent="读取中…";
    try{
      const identity=await api("me").catch(error=>{if(error.status===401 || window.OceanClassroomQuery && [403,404].includes(error.status))return null;throw error;});
      if(counter!==generation)return;
      member=identity;sessionUI();
      const planId=query.get("plan");
      const plan=planId?await api("plans/"+encodeURIComponent(planId)):null;
      if(counter!==generation)return;
      if(plan && plan.scope!=="september")throw Error("此方案属于八月模拟，请从「本人」重新进入");
      const x=plan?.experiment || (!calendar && query.get("experiment")==="A"?"A":"B");
      const day=plan?.day || (days.includes(query.get("day"))?query.get("day"):calendar?.defaultDay || days[0]);
      const area=plan?.area || query.get("area") || "main";
      const revision=plan?.revision || (calendar && query.get("experiment")==="A"?null:query.get("revision"));
      const params=new URLSearchParams({experiment:x,day,area});
      if(revision)params.set("revision",revision);
      el("experiment").value=x;el("day").value=day;
      calendar?.set("day",day);
      selectPendingArea(area);
      const published=window.OceanClassroomDates?.days[day];
      const viaClassroom=window.OceanClassroomQuery && !member && !plan && !report && x==="B" &&
        (!revision || revision===published?.archive_revision);
      const ctx=viaClassroom ? await classroomContext(day,area,published) : await api("september/context?"+params),row=ctx.row;
      if(counter!==generation)return;
      const a=row.areas[area];
      updateAreaTools?.({lon:a.lon,lat:a.lat,radius:a.radius_km});
      if(!plan && !report)OceanChartNavigation.rememberScope({day,lon:a.lon,lat:a.lat,radius:a.radius_km});
      el("markers").value=plan?.method || "candidate";
      el("markers").closest("label").hidden=!!viaClassroom;el("order").closest("label").hidden=!!viaClassroom;
      active=ctx;saved=plan;sessionUI();
      el("experiment").value=x;el("day").value=day;
      history.replaceState(null,"",link(x,day,area,report,plan));
      el("area").replaceChildren(...Object.entries(row.areas).map(([id,value])=>areaOption(id,value.lon,value.lat,value.radius_km)));
      el("area").value=area;
      el("scopeRadius").textContent=a.radius_km+" km";
      el("csv").href=safeHref(ctx.csv_url);
      el("switch").href=link(x,day,area,!report,plan);
      el("switch").textContent=report?"返回当日海图":"九月月报";
      if(report){
        el("studyDetails").open=true;
        showReport(ctx.report,x,area);
      } else {
        const raw=await read(safeHref(ctx.field_url));
        if(counter!==generation)return;
        const field={valid:new Uint8Array(13824),hours:new Float64Array(13824),prob:new Float64Array(13824)};
        if(raw.model && raw.prob)raw.cells.forEach((cell,i)=>{field.valid[cell]=1;field.hours[cell]=raw.model[i];field.prob[cell]=raw.prob[i];});
        el("areaTitle").textContent="建议查看的海域";
        showPicks(a);
        if(plan){
          const point=a[plan.method].find(p=>p.cell===plan.choice);
          if(!point)throw Error("保存格与原版本候选不一致");
          selectChoice(plan.method,point);
          el("reason").value=plan.reason || "";
          el("saveStatus").textContent="已恢复原版本 · 模型首选格 "+(plan.original??"—")+" · 个人实测 "+fmt(plan.outcome?.actual)+" · 个人损失 "+fmt(plan.outcome?.loss)+" 船·小时";
          el("reopen").href=link(x,day,area,false,plan);el("reopen").hidden=false;
        }
        el("score").textContent=viaClassroom ? "圈内合格格 "+a.eligible+" 个 · 当天有实测 "+a.observed+" 个" :
          a.status==="unscored_circle"?"此选区未纳入事后评分":"共同可选 "+a.eligible+" 格 · 有目标观测 "+a.observed+" 格 · 最佳实测 "+fmt(a.best)+" 船·小时 · "+(reasons[a.status]||a.status);
        el("inputs").textContent="信息截止 "+row.cutoff+" · 提前 "+row.lead_days+" 天 · 实际使用活动日 "+row.input_days.join("、")+" · "+row.version+" · 版本 "+ctx.revision.slice(0,12);
        el("daily").hidden=false;
        overlay={area:a,scope:{day,lon:a.lon,lat:a.lat,radius:a.radius_km},field};
        if(!el("chart").getAttribute("src"))el("chart").src="prototype-fishing.html?embedded=map";
        else paint();
      }
      el("status").textContent="历史预测 · "+day;
    }catch(error){
      if(counter!==generation)return;
      el("status").textContent=error.message;
      const option=el("area").selectedOptions[0];
      if(!report && !query.has("plan") && option && option.value===(query.get("area")||"main")){
        const {lon,lat,radius}=option.dataset;
        overlay={scope:{lon:+lon,lat:+lat,radius:+radius,day:el("day").value},field:null};
        active=null;clearPrivate();
        el("methods").textContent="当天暂无预测";el("areaTitle").textContent="";el("scopeRadius").textContent=radius+" km";
        el("daily").hidden=false;
        if(!el("chart").getAttribute("src"))el("chart").src="prototype-fishing.html?embedded=map";
        else paint();
      }
    }
  }
  for(const id of ["day","area","experiment"])el(id).onchange=showLink;
  if(calendar){
    if(!initial.has("plan"))el("experiment").closest("label").hidden=true;
    calendar.bind("day",day=>{el("day").value=day;showLink();});
    const changeArea=scope=>{
      selectPendingArea(OceanChartNavigation.area(scope));
      showLink();
    };
    updateAreaTools=calendar.areaTools(el("scopeRadius"),changeArea,true,()=>engine()?.control("pickOriginBtn"));
    window.addEventListener("ocean-shell-map-context",({detail})=>{
      if(detail.source!==el("chart").contentWindow || !overlay)return;
      const previous=overlay.scope, next=detail.scope;
      if(previous.lon!==next.lon || previous.lat!==next.lat || previous.radius!==next.radius)changeArea(next);
    });
  }
  window.addEventListener("popstate",load);
  window.addEventListener("hashchange",load);
  window.addEventListener("pageshow",event=>{if(event.persisted)load();});
  load();
})();
