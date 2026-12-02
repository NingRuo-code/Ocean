/* Present an existing workbench module inside the v2 shell; normal legacy URLs are untouched. */
(() => {
  const view = new URLSearchParams(location.search).get("embedded");
  const publicViewer = !!document.querySelector('meta[name="ocean-access"][content="public-readonly"]');
  if(publicViewer){
    for(const field of document.querySelectorAll('input[type="password"]')){
      field.disabled=true;
      field.title="公开站仅提供匿名读取";
    }
  }
  if(window.parent===window && location.hash==="#ownerRuns"){
    Promise.resolve(window.OceanMapReady).catch(()=>{}).then(()=>{
      $("monthlyDraftOpen").click();
      $("ownerRuns").open=true;
      $("ownerRuns").querySelector("summary").focus();
      $("ownerRuns").scrollIntoView({block:"start"});
    });
  }
  if (window.parent === window || !["map","ai","user","cases","status"].includes(view)) return;
  const style = document.createElement("link");
  style.rel = "stylesheet";
  style.href = "styles/ocean-embedded.css";
  document.head.append(style);
  document.documentElement.dataset.embedded = view;
  const filePreview=view==="user" && location.protocol==="file:";
  function arrangePersonal(panel){
    const sample=$("activityPredictionControls"), fields=document.createElement("div");
    const history=$("activityPredictionHistory"), token=$("activityPredictionToken").closest("label");
    const lock=$("activityPredictionLock"), evidenceButton=$("activityPredictionDetails");
    const research=document.createElement("details"), title=document.createElement("summary");
    research.id="personalResearch";title.textContent="研究工具";research.append(title);
    sample.after(research);
    research.append($("activityPredictionReadiness"),$("activityPredictionInventory"),$("predictionIssuancePanel"),$("decisionStudyPanel"));
    sample.querySelector("summary").textContent="合成样例预测";
    sample.querySelector("summary").after(fields);
    fields.className="personal-fields";
    fields.append($("activityPredictionIssue").closest("label"),$("activityPredictionMode").closest("label"));
    panel.querySelector("h3").textContent="预测记录";
    panel.querySelector(".result-note").remove();
    const access=document.createElement("div");
    access.className="personal-access";
    history.textContent="读取历史";lock.textContent="锁定";
    sample.before(access,$("activityPredictionStatus"),$("activityPredictionEntries"),$("activityPredictionSummary"),$("activityPredictionStale"),evidenceButton);
    access.append(token,history,lock);
    if(filePreview || publicViewer)access.hidden=true;
    if(publicViewer)$("activityPredictionStatus").textContent="个人记录、任务提交和签发在校内研究工作台办理。";
    panel.append($("evidencePanel"));
    window.addEventListener("pagehide",()=>lock.click());
  }
  let applying = false;
  const ready = Promise.resolve(window.OceanMapReady).catch(() => {});
  ready.then(() => {
    if (view !== "map") {
      if (view === "cases" && !publicViewer) $("caseArchiveOpen").click();
      if (view === "status") $("operationalStatus").open = true;
      const id = {ai:"wbAI",user:"activityPrediction",cases:"caseArchive",status:"operationalStatus"}[view];
      document.body.append($(id));
      $(id).hidden = false;
      $(id).classList.add("embedded-module");
      if(view==="cases" || view==="status" || view==="user"){
        const panel=$(id);
        if(view==="cases" && publicViewer){
          const cases=$("knownCasesPane");
          panel.replaceChildren(cases,$("evidencePanel"));
          cases.hidden=false;
          const note=cases.querySelector(".result-note");
          note.textContent="公开库为 124.5°E、30.2°N、20 km 的合成月背景案例。";
          const environment=$("environmentCatalogPublic");
          if(environment)environment.hidden=true;
        }else if(view==="cases"){
          const filters=$("caseCatalogQuery").closest("label").parentElement;
          const disclosure=document.createElement("details"), title=document.createElement("summary");
          title.textContent="筛选案例";disclosure.append(title);
          filters.before(disclosure);disclosure.append(filters);
          filters.classList.add("catalog-fields");
          panel.querySelector(".result-note").textContent="仅限已核验的 CC0 合成报告。离开页面将清除令牌和草稿。";
          $("caseLoad").textContent="读取案例";
          if(OceanPublicRead.source().kind==="server")$("caseArchiveStatus").textContent="";
          if(!$("caseCandidate").textContent)$("caseCandidate").textContent="请先在工作台预览合成报告。";
          window.addEventListener("pagehide",()=>$("caseLock").click());
        }else if(view==="user"){
          arrangePersonal(panel);
        }else{
          const head=document.createElement("div");
          head.className="status-head";
          $("statusSummary").before(head);
          head.append($("statusSummary"),$("statusRefresh"));
          $("statusSummary").textContent="尚未读取服务状态";
        }
        // Size to the content, including newly opened details and async results.
        const frame=window.frameElement;
        new ResizeObserver(()=>{
          const height=Math.ceil(panel.getBoundingClientRect().height)+2;
          if(filePreview)parent.postMessage({type:"ocean-personal-size",height},"*");
          else if(frame){frame.style.height=height+"px";frame.classList.add("module-ready");}
        }).observe(panel);
      }
    }
    const context = () => ({day:state.date, lon:state.lon, lat:state.lat, radius:state.range});
    let firstRecommendation = true;
    let openingDay;
    const keepUserView=()=>{firstRecommendation=false;};
    if(view==="map"){
      $("map").addEventListener("pointerdown",keepUserView,{once:true,capture:true});
      $("map").addEventListener("wheel",keepUserView,{once:true,capture:true,passive:true});
    }
    function fitRegion(lon, lat, widthDegrees, heightDegrees) {
      const span = Math.max(widthDegrees, heightDegrees * (PX_LAT / PX_LON) * mapAspect());
      centerOn(lon,lat,OFMap.zoomForSpan(span));
    }
    // The regional pages own their layer controls. Keep research workbench feedback
    // in place when this same iframe is reused outside a regional chart.
    let layerPanel=null, layerInfo, layerText, retryLayers;
    let layersChosen=false;
    const statusLabels = {
      loading:"读取中", available:"可用", ready:"可用", partial:"部分覆盖",
      empty:"当前视野无记录", unavailable:"暂无资料", "day-missing":"当天暂无资料",
      unprepared:"资料未准备", forbidden:"无权读取", error:"读取失败",
      "unknown-coverage":"无记录，覆盖未知", "ready-zero-records":"已返回记录均为零",
      "unit-conflict":"单位待核对", off:"开启后读取", offline:"离线", pending:"等待读取",
    };
    function updateLayerInfo() {
      if(!layerPanel)return;
      const day=state.date, reads=OFData.loadState(), viewport=OFData.viewportState(day);
      const support=viewport?.coverage.layers;
      const fallback=reads.viewport?.status || (OFData.serverEnabled()?"pending":"offline");
      const daily=OFData.fishingDay(day);
      let activity="off";
      if(state.layers.ground){
        activity=reads.fishing?.status || (daily?"ready":(OFData.serverEnabled()?"pending":"offline"));
        if(daily && ["ready","ready-zero-records"].includes(activity) && support &&
          viewport.sources?.fishingEffort?.unit==="fishing_hours"){
          activity=support.fishingEffort==="unavailable"?"unknown-coverage":support.fishingEffort;
          if(reads.fishing?.status==="ready-zero-records" && support.fishingEffort==="partial")
            activity="ready-zero-records";
        }
      }
      const layers=[["水温",support?.sst||fallback],["锋面",support?.fronts||fallback],["捕捞活动",activity]];
      const estimateKey=state.layers.ground && daily?.estimated_cells?.length ? " · ◇ 估算作业量" : "";
      const message=day+" · "+layers.map(([name,status])=>name+"："+(statusLabels[status]||"等待读取")).join(" · ")+estimateKey;
      if(layerText.textContent!==message)layerText.textContent=message;
      retryLayers.hidden=!layers.some(([,status])=>["error","unavailable","day-missing","unprepared"].includes(status))
        || !OFData.serverEnabled();
    }
    function placeLayerInfo(panel) {
      if(panel && !layersChosen){
        layersChosen=true;
        for(const key of Object.keys(state.layers))state.layers[key]=false;
        renderLegend();
      }
      if(panel!==layerPanel){
        layerInfo?.remove();
        layerPanel=panel;
        document.documentElement.toggleAttribute("data-regional-layer-panel",Boolean(panel));
        $("loadStatus").hidden=Boolean(panel);
        if(panel){
          if($("toast").dataset.kind==="layer")$("toast").classList.remove("show");
          panel.querySelector(".chart-layer-status")?.remove();
          const doc=panel.ownerDocument;
          layerInfo=doc.createElement("div");
          layerInfo.className="chart-layer-status small";
          layerText=doc.createElement("p");
          layerText.setAttribute("role","status");
          retryLayers=doc.createElement("button");
          retryLayers.type="button";retryLayers.className="btn";
          retryLayers.textContent="重试图层资料";
          retryLayers.onclick=()=>{
            loadThenRefresh(state.date);
            if(state.layers.ground)loadFishing(state.date,true);
            requestViewportPatch(false);
          };
          layerInfo.append(layerText,retryLayers);panel.append(layerInfo);
        }
      }
      updateLayerInfo();
    }
    window.addEventListener("ocean-load-state",updateLayerInfo);
    window.OceanEmbedded = {
      context,
      camera: () => ({zoom:state.zoom,center_lon:state.view.lon0,center_lat:state.view.lat0,layers:{...state.layers}}),
      restoreCamera(camera) {
        keepUserView();
        if(Object.keys(camera.layers || {}).some(key=>key in state.layers))layersChosen=true;
        for (const [layer,active] of Object.entries(camera.layers || {})) {
          if (typeof state.layers[layer]==="boolean" && state.layers[layer]!==active) this.toggle(layer);
        }
        if ([camera.zoom,camera.center_lon,camera.center_lat].every(Number.isFinite))
          centerOn(camera.center_lon,camera.center_lat,camera.zoom);
      },
      setRegional(data, statusPanel=null) {
        placeLayerInfo(statusPanel);
        const point=data?.selected[0];
        const previous=window.oceanRegionalOverlay;
        if(previous?.day!==data?.day || previous?.selected[0]?.id!==point?.id){
          state.probe=null;hoverPt=null;
        }
        window.oceanRegionalOverlay=data;
        if(firstRecommendation && data){
          firstRecommendation=false;
          if(point && data.initialFit && !viewRestored){
            fitRegion((state.lon+point.lon)/2,(state.lat+point.lat)/2,
              Math.max(2.5,Math.abs(state.lon-point.lon)+0.5),Math.max(2.5,Math.abs(state.lat-point.lat)+0.5));
          }
        }
        drawMap();renderProbe();
      },
      fitCircle(point) {
        const latSpan=state.range/6371*180/Math.PI;
        const cos=Math.max(0.001,Math.cos(state.lat*Math.PI/180));
        const lonSpan=Math.asin(Math.min(1,Math.sin(latSpan*Math.PI/180)/cos))*180/Math.PI;
        const halfWidth=Math.max(lonSpan,point?Math.abs(point.lon-state.lon)+0.125:0);
        const halfHeight=Math.max(latSpan,point?Math.abs(point.lat-state.lat)+0.125:0);
        fitRegion(state.lon,state.lat,Math.max(0.5,halfWidth*2.8),Math.max(0.5,halfHeight*2.8));
        drawMap();
      },
      focusRegional(day,id) {
        const data=window.oceanRegionalOverlay, point=data?.selected[0];
        if(!point || state.date!==day || data.day!==day || point.id!==id)return false;
        state.probe=null;hoverPt=null;
        fitRegion(point.lon,point.lat,1,1);
        drawMap();renderProbe();
        return true;
      },
      setHotspot(field) {
        window.OceanHotspotLayer.set(field);
        $("toast").classList.remove("show");
        state.probe = null;
        hoverPt = null;
        $("mapProbe").replaceChildren();
        drawMap();
        renderProbe();
      },
      apply(scope, keepSavedView=false) {
        applying = true;
        try {
          const restoreSaved=keepSavedView && !openingDay && savedView;
          if(openingDay && openingDay!==scope.day)keepUserView();
          openingDay ??= scope.day;
          const dateChanged = state.date !== scope.day;
          state.date = scope.day;
          state.range = scope.radius;
          if (state.lon !== scope.lon || state.lat !== scope.lat) setOrigin(scope.lon,scope.lat,"input");
          else refresh();
          if (dateChanged) loadThenRefresh(scope.day);
          if (view === "map") applyZoom(false);
          if(restoreSaved)centerOn(savedView.lon0,savedView.lat0,savedView.zoom);
        } finally { applying = false; }
      },
      layers: () => ({...state.layers}),
      restoreSst: () => OFColors.restoreSst(),
      gradients: () => [OFColors.sstGradient(),OFColors.effortGradient()],
      toggle(key) {
        layersChosen=true;
        document.querySelector('.legend-row[data-layer="'+key+'"]')?.click();
        updateLayerInfo();
      },
      intensity(value) {
        window.OceanShellSstAlpha = value;
        renderLegend(); drawMap();
      },
      control(id) {
        if(["zoomIn","zoomOut","recenter"].includes(id))keepUserView();
        $(id)?.click();
      }
    };
    window.addEventListener("ocean-applied-context", () => {
      if (view === "map" && !applying) parent.dispatchEvent(new CustomEvent("ocean-shell-map-context",
        {detail:{source:window, scope:context()}}));
    });
    if(filePreview){
      window.addEventListener("message",event=>{
        if(event.source!==parent || event.origin!=="null" || event.data?.type!=="ocean-personal-context")return;
        const {scope,theme}=event.data;
        document.documentElement.dataset.shellTheme=theme==="light"?"light":"dark";
        if(scope && /^\d{4}-\d\d-\d\d$/.test(scope.day) && Number.isFinite(scope.lon) && Math.abs(scope.lon)<=180 &&
          Number.isFinite(scope.lat) && Math.abs(scope.lat)<=90 && [10,20,30].includes(scope.radius)){
          const context=window.OceanEmbedded.context();
          if(Object.keys(context).some(key=>context[key]!==scope[key]))window.OceanEmbedded.apply(scope);
        }
      });
      parent.postMessage({type:"ocean-personal-ready"},"*");
    }else parent.dispatchEvent(new CustomEvent("ocean-shell-ready",{detail:{source:window,view}}));
  });
})();
