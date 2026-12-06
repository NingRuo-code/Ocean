(() => {
  "use strict";
  const byId = name => document.getElementById(name);
  const thread = byId("ai-thread"), form = byId("ai-compose"), input = byId("ai-question");
  const reset = byId("ai-reset"), stop = byId("ai-stop"), send = byId("ai-submit"), status = byId("ai-status");
  const output = byId("ai-output"), historyPanel = byId("ai-history");
  const storageKey = "ocean-ai-conversations-v2", legacyKey = "ocean-ai-conversation-v1";
  const running = new Map();
  let sessions = [], current;
  function newSession() {
    return {id:crypto.randomUUID(), updated:Date.now(), turns:[], draft:""};
  }
  function element(tag, text, className) {
    const item = document.createElement(tag);
    if (text != null) item.textContent = text;
    if (className) item.className = className;
    return item;
  }
  function save() {
    try {
      sessionStorage.setItem(storageKey, JSON.stringify({sessions, currentId:current.id}));
      sessionStorage.removeItem(legacyKey);
    } catch {}
  }
  function animateIn(node) {
    if (!matchMedia("(prefers-reduced-motion: reduce)").matches && window.Motion?.animate) {
      window.Motion.animate(node, {opacity:[0.82,1]}, {duration:0.16});
    }
  }
  function showTable(parent, evidence) {
    if (!evidence.rows?.length) return;
    const wrap = element("div", null, "ai-table-wrap"), table = element("table");
    const header = table.createTHead().insertRow();
    evidence.columns.forEach(name => { const th = element("th", name); th.scope="col"; header.append(th); });
    const body=table.createTBody();
    evidence.rows.forEach(values => {
      const row=body.insertRow();
      values.forEach(value => { row.insertCell().textContent=String(value); });
    });
    wrap.append(table); parent.append(wrap);
  }
  function safeSource(href) {
    return typeof href==="string" && href.startsWith("/api/") && new URL(href, location.href).origin === location.origin;
  }
  function scopeLabel(turn) {
    const ctx=turn?.context;
    if (!ctx?.start || !turn.evidence.length || ["clarify","future","dates"].includes(ctx.operation)) return "";
    const period=ctx.end && ctx.end!==ctx.start ? ctx.start+" 至 "+ctx.end : ctx.start;
    if (ctx.operation==="sst" && ctx.point) return period+" · "+coordinates(ctx.point);
    if (ctx.operation==="cell" && ctx.cell!=null) {
      const rows=turn.evidence.find(e=>e.columns?.[0]==="同格日期")?.rows;
      const dates=rows?.length && asksCellHistory(turn) ? rows[0][0]+" 至 "+rows.at(-1)[0] : period;
      return dates+" · "+ctx.cell+" 格";
    }
    const areas=(ctx.areas || []).map(a=>{
      const name=a.lon===119.125 && a.lat===24.875 ? "对照圈" : a.lon===124 && a.lat===30 ? "主圈" : coordinates(a);
      return name+" · "+a.radius+" km";
    });
    if (ctx.operation==="docs" && turn.evidence.every(e=>(e.sources || []).every(s=>s.href.startsWith("/api/ai/sources/")))) return "";
    return [period,...(areas.length ? areas : ctx.cell!=null ? [ctx.cell+" 格"] : [])].join(" · ");
  }
  function coordinates(point) {
    return Math.abs(point.lon)+"°"+(point.lon<0?"W":"E")+"、"+Math.abs(point.lat)+"°"+(point.lat<0?"S":"N");
  }
  function asksCellHistory(turn) {
    return /历史|七[日天]|7\s*[日天]|一周/.test(turn.question);
  }
  function answerText(text) {
    const p=element("p",null,"ai-text");
    for (const part of text.split(/([+-]?[\d,]+(?:\.\d+)?\s*(?:船·小时|格)(?!号))/g)) {
      if (/^[+-]?\d/.test(part) && /(?:船·小时|格)$/.test(part)) p.append(element("strong",part));
      else p.append(document.createTextNode(part));
    }
    return p;
  }
  function draw(turn, card) {
    const wasOpen = !!card.querySelector("details[open]");
    card.replaceChildren(element("h3", turn.question));
    if (turn.answer) card.append(answerText(turn.answer));
    if (turn.answerTable) showTable(card,turn.answerTable);
    const detailTable=!!turn.answerTable || (turn.context?.operation==="cell" && !asksCellHistory(turn));
    for (const e of turn.evidence) {
      if (!turn.answer && !turn.answerTable && !turn.pending) card.append(element("p", e.text, "ai-text"));
      if (!turn.pending && !detailTable) showTable(card,e);
    }
    const previous=current.turns[current.turns.indexOf(turn)-1];
    const label=scopeLabel(turn);
    if (label && label!==scopeLabel(previous)) card.append(element("small",label,"ai-scope"));
    if (turn.evidence.length) {
      const details=element("details"), links=element("div",null,"ai-links");
      details.append(element("summary","查看依据"));
      details.open=wasOpen;
      for (const e of turn.evidence) {
        if (turn.answer || turn.answerTable || turn.pending) details.append(element("p",e.text,"ai-text"));
        if (detailTable) showTable(details,e);
        for (const source of e.sources) {
          if (!safeSource(source.href)) continue;
          const a=element("a",source.title); a.href=source.href; a.target="_blank"; a.rel="noopener noreferrer";
          links.append(a);
        }
      }
      details.append(links,element("small","数据版本 "+(turn.release || "").replace("sha256:","").slice(0,12)));
      details.addEventListener("toggle",()=>{if(details.open && !wasOpen) animateIn(links);});
      card.append(details);
    }
    if (turn.notice) card.append(element("p",turn.notice,"small"));
    if (turn.retry && !running.has(current.id) && current.turns.at(-1)===turn) {
      const button=element("button","重试","btn");
      button.type="button"; button.onclick=()=>start(turn.question,true); card.append(button);
    }
  }
  function controls() {
    const job=running.get(current.id);
    send.hidden=!!job; stop.hidden=!job; input.readOnly=!!job;
    status.textContent=job?.message || "";
    for(const button of byId("ai-questions").querySelectorAll("button")) button.disabled=!!job;
    byId("ai-welcome").hidden=current.turns.length>0;
  }
  function paintHistory() {
    const list=byId("ai-sessions");
    const populated=sessions.filter(s=>s.turns.length || s.draft).sort((a,b)=>b.updated-a.updated);
    list.replaceChildren();
    for (const session of populated) {
      const title=session.turns[0]?.question || session.draft;
      const button=element("button",null,"ai-session");
      button.type="button"; button.dataset.session=session.id; button.title=title;
      if (session===current) button.setAttribute("aria-current","true");
      const date=new Date(session.updated);
      button.append(element("span",title),element("small",date.toLocaleDateString("zh-CN",{month:"numeric",day:"numeric"})+
        " · "+date.toLocaleTimeString("zh-CN",{hour:"2-digit",minute:"2-digit"})));
      list.append(button);
    }
    byId("ai-no-history").hidden=populated.length>0;
  }
  function paintAll() {
    thread.replaceChildren();
    current.turns.forEach(turn=>{const card=element("article",null,"ai-turn");thread.append(card);draw(turn,card);});
    controls(); paintHistory();
    output.scrollTop=output.scrollHeight;
  }
  function select(session) {
    current.draft=input.value;
    if (!current.turns.length && !current.draft && current!==session)
      sessions=sessions.filter(s=>s!==current);
    current=session;
    if (!sessions.includes(current)) sessions.push(current);
    input.value=current.draft || "";
    if (compact.matches) historyPanel.open=false;
    paintAll(); save(); input.focus();
  }
  const compact=matchMedia("(max-width:820px)");
  historyPanel.open=!compact.matches;
  compact.addEventListener("change",()=>{historyPanel.open=!compact.matches;});
  try {
    const saved=JSON.parse(sessionStorage.getItem(storageKey) || "null");
    if (Array.isArray(saved?.sessions)) {
      sessions=saved.sessions.filter(s=>s && typeof s.id==="string" && Array.isArray(s.turns));
      current=sessions.find(s=>s.id===saved.currentId) || sessions[0];
    } else {
      const legacy=JSON.parse(sessionStorage.getItem(legacyKey) || "[]");
      current=newSession(); sessions.push(current);
      if (Array.isArray(legacy)) current.turns=legacy;
    }
    for(const session of sessions) {
      session.turns=session.turns.filter(t=>t && typeof t.question==="string" && Array.isArray(t.evidence));
      for(const t of session.turns) if(t.pending) Object.assign(t,{pending:false,notice:"上次查询已中断。",retry:true});
    }
  } catch {}
  if (!current) {current=newSession(); sessions.push(current);}
  input.value=current.draft || "";
  paintAll(); save();
  function updateTurn(session, turn) {
    if (session!==current) return;
    const follow=output.scrollHeight-output.clientHeight-output.scrollTop<56;
    draw(turn,thread.lastElementChild);
    if (follow) output.scrollTop=output.scrollHeight;
  }
  async function start(question,retry=false) {
    const session=current, turns=session.turns;
    if (running.has(session.id) || !question.trim()) return;
    if (retry) turns.pop();
    const params = new URLSearchParams(location.search);
    const selection = {day:params.get("day"), lon:Number(params.get("lon")), lat:Number(params.get("lat")),
      radius:Number(params.get("radius_km"))};
    const lastChange = turns.findLastIndex(t => !t.selection ||
      Object.keys(selection).some(key => t.selection[key] !== selection[key]));
    const history=turns.slice(lastChange+1).slice(-6);
    const controller=new AbortController(), job={controller,message:"正在连接查询服务"};
    running.set(session.id,job);
    const turn={question, selection, evidence:[], pending:true, previous:history.at(-1)?.context || null};
    turns.push(turn); session.updated=Date.now(); session.draft=""; input.value=""; paintAll(); save();
    let shown=false,finished=false;
    function accept({type,value}) {
      if (type==="progress") {job.message=value; if(current===session) controls(); return;}
      if (type==="evidence") turn.evidence.push(value);
      if (type==="context") turn.context=value;
      if (type==="release") turn.release=value;
      if (type==="clarify" || type==="answer") turn.answer=value;
      if (type==="answer_table") turn.answerTable=value;
      if (type==="error") {turn.notice=value;turn.retry=true;finished=true;}
      if (type==="done") {
        finished=true;
        if (value!=="online" && value!=="scope") {
          const notices={quota:"模型额度暂不可用。",unverified_numbers:"模型表述中的数值未通过核对。",truncated:"模型回答超出长度限制。",
            invalid_response:"模型返回的查询条件无法核对。"};
          turn.notice=notices[value] || "在线模型暂不可用。";
          if (turn.evidence.length) turn.notice+="以上为 Ocean 数据查询结果。";
          turn.retry=true;
        }
      }
      updateTurn(session,turn); save();
      if (current===session && !shown && (turn.evidence.length || turn.answer)) {animateIn(thread.lastElementChild);shown=true;}
    }
    try {
      const response=await fetch("/api/ai/chat",{method:"POST",headers:{"Content-Type":"application/json"},
        cache:"no-store",signal:controller.signal,body:JSON.stringify({question,selection,previous:turn.previous,
          recent_questions:history.map(t=>t.question)})});
      if(!response.ok || !response.body) throw Error(response.status===503?"服务正忙，请稍后重试。":"未能连接查询服务。");
      const reader=response.body.getReader(), decoder=new TextDecoder();
      let buffer="";
      for (;;) {
        const {value,done}=await reader.read();
        buffer+=decoder.decode(value,{stream:!done});
        const lines=buffer.split("\n"); buffer=lines.pop();
        for (const line of lines) if(line) accept(JSON.parse(line));
        if(done) {if(buffer.trim()) accept(JSON.parse(buffer));break;}
      }
      if(!finished) throw Error("连接中断，已取得的依据可继续查看。");
    } catch (error) {
      turn.notice=controller.signal.aborted?"已停止查询。":error.message;
      turn.retry=true;
    } finally {
      running.delete(session.id); turn.pending=false;
      updateTurn(session,turn); controls(); save();
    }
  }
  stop.onclick=()=>running.get(current.id)?.controller.abort();
  byId("ai-questions").addEventListener("click",event=>{
    const button=event.target.closest("button[data-question]");
    if (button) start(button.dataset.question);
  });
  reset.onclick=()=>select(sessions.find(s=>!s.turns.length && !s.draft) || newSession());
  byId("ai-sessions").onclick=e=>{
    const button=e.target.closest("button[data-session]");
    if (button) select(sessions.find(s=>s.id===button.dataset.session));
  };
  input.addEventListener("input",()=>{
    current.draft=input.value;
    if(!current.turns.length) {current.updated=Date.now(); paintHistory();}
    save();
  });
  form.addEventListener("submit",e=>{e.preventDefault();start(input.value.trim());});
  input.addEventListener("keydown",e=>{
    if (e.key==="Enter" && !e.shiftKey && !e.isComposing && e.keyCode!==229) {e.preventDefault();form.requestSubmit();}
  });
})();
