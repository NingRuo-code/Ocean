(() => {
  "use strict";
  const el=id=>document.getElementById(id);
  if(location.protocol==="file:")return;
  el("personalPlans").hidden=false;
  let person=null, saved=null, authEpoch=0, applied=null;
  const engine=()=>window.OceanRegional;
  async function request(path, options={}, credential="") {
    const epoch=authEpoch;
    const response=await fetch("/api/selection/"+path,{cache:"no-store",...options,headers:{
      ...(credential?{Authorization:"Bearer "+credential}:{}),...(options.body?{"Content-Type":"application/json"}:{})}});
    if(epoch!==authEpoch)throw Error("身份已更新，请重试");
    if(!response.ok){if(response.status===401){
      person=null;saved=null;applied=null;engine()?.clearPrivate();el("planList").replaceChildren();el("jobList").replaceChildren();el("selectionAnswer").textContent="";el("memberLogin").hidden=false;el("memberLogout").hidden=true;
    }const msg=await response.json().catch(()=>({}));throw Error(typeof msg.detail==="string"?msg.detail:"无法读取选区服务");}
    return response.json();
  }
  function address(plan, privateLink) {
    if(plan.scope==="september"){
      const url=new URL("september.html",location.href);
      url.search=new URLSearchParams({experiment:plan.experiment,day:plan.day,area:plan.area,revision:plan.revision});
      if(privateLink)url.searchParams.set("plan",plan.id);
      url.hash="map";
      return url.href;
    }
    const url=new URL("./",location.href);
    url.search=new URLSearchParams({day:plan.day,lon:plan.lon,lat:plan.lat,radius_km:plan.radius,
      advice:"real",region_mode:"monthly",region_rev:plan.revision,region_layer:plan.view.metric});
    if(privateLink)url.searchParams.set("plan",plan.id);
    url.hash="region";
    return url.href;
  }
  function savedLink(plan){
    el("savedChoice").href=address(plan,true);el("savedChoice").hidden=false;
  }
  function applySaved(){
    if(!saved || applied===saved.id || location.hash!=="#region" || !el("mapFrame").contentWindow?.OceanEmbedded)return;
    if(engine().restore(saved)){
      applied=saved.id;el("choiceStatus").textContent="已恢复原版本和我的方案";savedLink(saved);
    }
  }
  function showRecent(){
    try{const d=JSON.parse(localStorage.getItem("ocean-recent-selection:"+ (person?.name || "visitor")) || "null");
      el("lastRegion").textContent=d?"最近浏览 · "+d.day+" · "+d.lon+"°E "+d.lat+"°N · "+d.radius+" km":"";
    }catch{}
  }
  async function refresh(){
    const epoch=++authEpoch;
    const planId=new URL(location.href).searchParams.get("plan");
    el("planList").replaceChildren();el("memberLogout").hidden=true;
    el("memberLogin").hidden=false;
    try{
      const member=await request("me"), plans=await request("plans");
      if(epoch!==authEpoch)return;
      person=member;showRecent();el("memberStatus").textContent="当前组员 · "+person.name;
      if(location.hash==="#status")service();
      el("memberLogin").hidden=true;el("memberLogout").hidden=false;
      for(const p of plans){const link=document.createElement("a"),li=document.createElement("li");
        link.href=address(p,true);link.textContent=p.day+" · "+p.lon+"°E "+p.lat+"°N · "+p.radius+" km · "+p.id.slice(0,8);
        if(p.scope==="september")link.textContent=p.day+" · 九月实验 "+p.experiment+" · "+p.area+" · "+p.id.slice(0,8);
        const review=button("对照事后记录",async()=>{
          try{const row=await request("plans/"+p.id+"/outcome");summary.textContent="个人选择 · "+(row.actual==null?"事后观测不足":"实测 "+row.actual.toFixed(2)+" 船·小时")+(row.loss==null?"":" · 选择损失 "+row.loss.toFixed(2)+" 船·小时 · 可核验 "+row.observed+"/"+row.eligible+" 格");}
          catch(err){summary.textContent=err.message;}
        }),summary=document.createElement("small");
        li.append(link,review,summary);el("planList").append(li);
      }
      if(planId){
        const p=await request("plans/"+encodeURIComponent(planId));
        if(epoch!==authEpoch)return;
        saved=p;
        if(location.hash==="#region"){applySaved();}
      }
    }catch(err){
      if(epoch!==authEpoch)return;
      el("memberStatus").textContent=err.message;if(planId)el("choiceStatus").textContent=err.message;
    }
  }
  el("memberLogin").onsubmit=async e=>{
    e.preventDefault();const input=el("memberKey"),value=input.value;input.value="";
    try{await request("session",{method:"POST"},value);await refresh();}
    catch(err){el("memberStatus").textContent=err.message;}
  };
  el("memberLogout").onclick=async()=>{
    try{await request("session",{method:"DELETE"});}catch(error){el("memberStatus").textContent=error.message;return;}
    saved=null;person=null;applied=null;
    const url=new URL(location.href);url.searchParams.delete("plan");url.hash="user";location.replace(url);location.reload();
  };
  el("choiceSave").onclick=async()=>{
    const decision=engine().decision();
    if(!decision || decision.choice===null)return;
    if(!person){el("choiceStatus").textContent="请先在「本人」登录组员身份，再保存方案";return;}
    const epoch=authEpoch;
    const form={...decision,reason:el("choiceReason").value};
    try{
      const plan=await request("plans",{method:"POST",body:JSON.stringify(form)});
      if(epoch!==authEpoch || JSON.stringify(engine().decision())!==JSON.stringify(decision))return;
      saved=plan;applied=plan.id;savedLink(plan);el("choiceStatus").textContent="已保存 · "+plan.id.slice(0,8);
    }catch(err){el("choiceStatus").textContent=err.message;}
  };
  window.addEventListener("ocean-region-ready",()=>{
    const d=engine().decision();
    if(d && person && location.hash==="#region"){try{localStorage.setItem("ocean-recent-selection:"+person.name,JSON.stringify({day:d.day,lon:d.lon,lat:d.lat,radius:d.radius}));}catch{}}
    applySaved();
  });
  window.addEventListener("ocean-shell-ready",applySaved);
  let draft=null;
  const payload=data=>({method:"POST",body:JSON.stringify(data)});
  function button(text,action){
    const b=document.createElement("button");b.className="btn";b.textContent=text;b.type="button";
    b.onclick=async()=>{try{await action();}catch(err){el("jobFeedback").textContent=err.message;}};return b;
  }
  async function jobs(){
    const container=el("jobList");container.replaceChildren();
    try{
      const actor=await request("me"),list=await request("jobs");
      for(const job of list){
        const section=document.createElement("section"),heading=document.createElement("h4"),detail=document.createElement("p");
        heading.textContent=job.request.period+" · "+job.status+" · "+job.id.slice(0,8);
        const failed=job.days.filter(d=>d.status==="failed");
        detail.textContent="完成 "+job.days.filter(d=>d.status==="ready").length+"/"+job.days.length+" 日 · 计算尝试 "+job.computations+" 次";
        if(job.input_dates?.length)detail.textContent+=" · 活动前史 "+job.input_dates[0]+" 至 "+job.input_dates.at(-1);
        if(job.missing_input_versions?.length)detail.textContent+=" · 缺已登记日档 "+job.missing_input_versions.join("，");
        section.append(heading,detail);
        for(const d of failed){const p=document.createElement("p");p.textContent=d.day+" "+d.error;section.append(p);}
        if(failed.length)section.append(button("只重试失败日期",async()=>{await request("jobs/"+job.id+"/retry",{method:"POST"});await jobs();}));
        const ready=job.days.filter(d=>d.status==="ready");
        if(ready.length){
          const dates=document.createElement("select");dates.setAttribute("aria-label","预览日期");dates.append(...ready.map(d=>new Option(d.day,d.day)));
          const result=document.createElement("p");section.append(dates,button("预览",async()=>{
            const p=await request("jobs/"+job.id+"/preview/"+dates.value);
            result.textContent=p.day+" · 版本 "+p.revision.slice(11,23)+" · 权重 "+p.weights_sha256.slice(0,12)+" · "+p.valid_cells+" 个有效格 · "+["main","comparison"].map((k,i)=>(i?"对照":"主海域")+"首选 "+(p[k][0]?p[k][0].hours.toFixed(2)+" 船·小时":"无候选")).join(" / ");
            if(job.status==="complete" && actor.role==="publisher"){
              const approve=button("核对后发布此任务",async()=>{await request("jobs/"+job.id+"/publish",{method:"POST"});el("jobFeedback").textContent="已发布，历史引用可复开";approve.disabled=true;});
              result.append(approve);
            }
            if(actor.role==="publisher" && p.previously_published && p.published_default!==p.revision){
              result.append(button("将此日恢复为已核对旧版",async()=>{
                await request("jobs/"+job.id+"/restore/"+p.day,payload({expected_current:p.published_default}));
                el("jobFeedback").textContent="已恢复 "+p.day+" · "+p.revision.slice(11,23);await jobs();
              }));
            }
          }),result);
        }
        container.append(section);
      }
      if(!list.length)el("jobFeedback").textContent="没有已提交的任务";
    }catch(err){el("jobFeedback").textContent=err.message;}
  }
  el("jobPeriod").value="2024-08";
  async function coverage(){
    const strict=el("jobMode").value==="prospective";
    el("jobSubmitButton").disabled=strict;el("jobRecalculate").disabled=strict;
    if(strict){el("jobCoverage").textContent="严格签发由负责人在校内启用。已签记录可从月报读取。";return;}
    const period=el("jobPeriod").value;const data=await request("status");
    if(period===el("jobPeriod").value && el("jobMode").value==="archive-simulation")el("jobCoverage").textContent="现有全域场覆盖 "+data.published_days.filter(d=>d===period || d.startsWith(period+"-")).length+" 日";
  }
  el("jobMode").onchange=()=>coverage().catch(e=>el("jobCoverage").textContent=e.message);
  let pendingJob=null;
  el("jobPeriod").onchange=()=>coverage().catch(e=>el("jobCoverage").textContent=e.message);
  el("jobSubmit").onsubmit=async e=>{
    e.preventDefault();if(el("jobMode").value!=="archive-simulation")return;
    const form={period:el("jobPeriod").value,mode:el("jobMode").value,model:el("jobModel").value,force_revision:el("jobRecalculate").checked};
    if(!pendingJob || JSON.stringify(form)!==pendingJob.conditions)pendingJob={conditions:JSON.stringify(form),request_id:crypto.randomUUID()};
    el("jobSubmitButton").disabled=true;
    try{const job=await request("jobs",payload({...form,request_id:pendingJob.request_id}));pendingJob=null;el("jobFeedback").textContent="任务 "+job.id.slice(0,8);await jobs();}
    catch(err){el("jobFeedback").textContent=err.message;}
    finally{el("jobSubmitButton").disabled=el("jobMode").value!=="archive-simulation";}
  };
  el("reloadJobs").onclick=jobs;
  async function service(){
    try{
      if(window.OceanCalendar){
        const response=await fetch("/api/classroom/dates",{cache:"no-store"});
        if(!response.ok)throw Error("无法读取当前课堂版本");
        const catalog=await response.json();
        const stageLabel = {"preview":"本机预演", "private-qa":"内部核验", "verified":"四层已核"}[catalog.stage] || "当前发布";
        el("publishedStatus").textContent=stageLabel+" · "+Object.keys(catalog.days).length+" 个可选日期 · 版本 "+catalog.release_id.slice(7,19);
        el("computeStatus").textContent="";
        return;
      }
      const month=(new URL(location.href).searchParams.get("day") || "2024-08-01").slice(0,7);
      const pub=await request("status?period="+encodeURIComponent(month));el("publishedStatus").textContent="已发布 "+pub.count+" 个日期 · 版本 "+pub.published_version.slice(0,12)+" · "+month+" 缺档 "+(pub.missing_days.join("，") || "0 日");
      const caps=pub.capabilities;
      if(caps){el("publishedStatus").textContent+="。"+[
        caps.compute==="awaiting_worker"?"新计算等待工作进程":null,caps.sync==="delayed"?"新产物同步延迟":null,
        caps.publication==="previous_version_served"?"发布遇阻，当前版本可读":null,
        caps.ai==="unavailable"?"AI 暂不可用，已有选区仍可查":caps.ai==="unconfigured"?"AI 尚未配置":null
      ].filter(Boolean).join("。");}
      el("computeStatus").textContent="";
      if(person){const info=await request("member-status");
        el("computeStatus").textContent="归档计算："+(info.incidents.school?.detail || "尚无校内计算端连接回执")+"。同步："+(info.incidents.sync?.detail || "尚无同步回执")+"。AI："+(info.incidents.ai?.detail || "尚无实时调用记录")+"。发布："+(info.incidents.publish?.detail || "尚无发布事件")+"。排队 "+(info.queue.queued || 0)+" 日。";
      }
    }catch(err){el("publishedStatus").textContent=err.message;}
  }
  el("refreshSelectionStatus").onclick=service;
  let questionSequence=0;
  el("selectionQuestion").onsubmit=async e=>{
    e.preventDefault();draft=null;el("confirmDraft").hidden=true;el("selectionSources").replaceChildren();
    const generation=++questionSequence,viewUrl=location.href;
    const p=new URL(viewUrl).searchParams,d={day:p.get("day") || el("ctxDate").value,lon:Number(p.get("lon") ?? 124),lat:Number(p.get("lat") ?? 30),radius:Number(p.get("radius_km") ?? 50)};
    const include=el("includePlanReason").checked;
    try{
      const answer=await request("questions",payload({...d,revision:p.get("region_rev"),question:el("selectionPrompt").value,include_reason:include,plan_id:include?p.get("plan"):null}));
      if(questionSequence!==generation || location.href!==viewUrl)return;
      el("selectionAnswer").textContent=answer.answer;
      for(const source of answer.sources){const a=document.createElement("a");a.textContent=source.label;a.href=source.href;el("selectionSources").append(a);}
      draft=answer.draft;el("confirmDraft").hidden=!draft;
    }catch(err){if(questionSequence===generation && location.href===viewUrl)el("selectionAnswer").textContent=err.message;}
  };
  el("confirmDraft").onclick=async()=>{if(!draft)return;try{const job=await request("jobs",payload(draft));el("selectionAnswer").textContent="已提交 "+job.id.slice(0,8);el("confirmDraft").hidden=true;draft=null;}catch(err){el("selectionAnswer").textContent=err.message;}};
  function workspace(){
    el("selectionJobs").hidden=false;el("selectionStatusPanel").hidden=false;el("selectionQuestion").hidden=false;
    if(location.hash==="#cases"){jobs();coverage().catch(e=>el("jobCoverage").textContent=e.message);}
    if(location.hash==="#status")service();
  }
  window.addEventListener("hashchange",workspace);workspace();
  window.addEventListener("hashchange",()=>{if(location.hash==="#user"){showRecent();refresh();}});
  showRecent();if(location.protocol!=="file:")refresh();
})();
