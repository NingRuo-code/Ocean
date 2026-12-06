(() => {
  "use strict";
  const byId = name => document.getElementById(name);
  const thread = byId("ai-thread"), form = byId("ai-compose"), input = byId("ai-question");
  const reset = byId("ai-reset"), stop = byId("ai-stop"), send = byId("ai-submit"), status = byId("ai-status");
  const storageKey = "ocean-ai-conversation-v1";
  let turns = [], active = null;
  function element(tag, text, className) {
    const item = document.createElement(tag);
    if (text != null) item.textContent = text;
    if (className) item.className = className;
    return item;
  }
  function save() {
    try { sessionStorage.setItem(storageKey, JSON.stringify(turns)); } catch {}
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
  function draw(turn, card) {
    const wasOpen = !!card.querySelector("details[open]");
    card.replaceChildren(element("h3", turn.question));
    if (turn.answer) card.append(element("p",turn.answer,"ai-text"));
    for (const e of turn.evidence) {
      if (!turn.answer) card.append(element("p", e.text, "ai-text"));
      showTable(card,e);
    }
    if (turn.evidence.length) {
      const details=element("details"), links=element("div",null,"ai-links");
      details.append(element("summary","查看依据"));
      details.open=wasOpen;
      for (const e of turn.evidence) {
        if (turn.answer) details.append(element("p",e.text,"ai-text"));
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
    if (turn.retry && !active && turns.at(-1)===turn) {
      const button=element("button","重试","btn");
      button.type="button"; button.onclick=()=>start(turn.question,true); card.append(button);
    }
  }
  function controls() {
    send.hidden=!!active; stop.hidden=!active; input.readOnly=!!active; reset.hidden=!turns.length;
    byId("ai-questions").hidden=!!turns.length;
  }
  function paintAll() {
    thread.replaceChildren();
    turns.forEach(turn=>{const card=element("article",null,"ai-turn");thread.append(card);draw(turn,card);});
    controls();
  }
  try {
    const saved=JSON.parse(sessionStorage.getItem(storageKey) || "[]");
    if (Array.isArray(saved)) turns=saved.filter(t=>t && typeof t.question==="string" && Array.isArray(t.evidence));
    for (const t of turns) if (t.pending) Object.assign(t,{pending:false,notice:"上次查询已中断。",retry:true});
  } catch {}
  paintAll();
  async function start(question,retry=false) {
    if (active || !question.trim()) return;
    if (retry) turns.pop();
    const params = new URLSearchParams(location.search);
    const selection = {day:params.get("day"), lon:Number(params.get("lon")), lat:Number(params.get("lat")),
      radius:Number(params.get("radius_km"))};
    const lastChange = turns.findLastIndex(t => !t.selection ||
      Object.keys(selection).some(key => t.selection[key] !== selection[key]));
    const history=turns.slice(lastChange+1).slice(-6);
    const controller=new AbortController(); active=controller;
    const turn={question, selection, evidence:[], pending:true, previous:history.at(-1)?.context || null};
    turns.push(turn); input.value=""; status.textContent="正在连接查询服务"; paintAll(); save();
    const card=thread.lastElementChild;
    let shown=false,finished=false;
    function accept({type,value}) {
      if (type==="progress") { status.textContent=value; return; }
      if (type==="evidence") turn.evidence.push(value);
      if (type==="context") turn.context=value;
      if (type==="release") turn.release=value;
      if (type==="clarify" || type==="answer") turn.answer=value;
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
      draw(turn,card); save();
      if (!shown && (turn.evidence.length || turn.answer)) {animateIn(card);shown=true;}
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
        if(active!==controller) return;
        buffer+=decoder.decode(value,{stream:!done});
        const lines=buffer.split("\n"); buffer=lines.pop();
        for (const line of lines) if(line) accept(JSON.parse(line));
        if(done) {if(buffer.trim()) accept(JSON.parse(buffer));break;}
      }
      if(!finished) throw Error("连接中断，已取得的依据可继续查看。");
    } catch (error) {
      if (active!==controller) return;
      turn.notice=controller.signal.aborted?"已停止查询。":error.message;
      turn.retry=true;
    } finally {
      if(active===controller) {
        active=null; turn.pending=false; status.textContent=""; draw(turn,card); controls(); save();
      }
    }
  }
  stop.onclick=()=>active?.abort();
  byId("ai-questions").addEventListener("click",event=>{
    const button=event.target.closest("button[data-question]");
    if (button) start(button.dataset.question);
  });
  reset.onclick=()=>{
    active?.abort(); active=null; turns=[]; input.value=""; status.textContent="";
    paintAll(); save(); input.focus();
  };
  form.addEventListener("submit",e=>{e.preventDefault();start(input.value.trim());});
  input.addEventListener("keydown",e=>{
    if (e.key==="Enter" && !e.shiftKey && !e.isComposing && e.keyCode!==229) {e.preventDefault();form.requestSubmit();}
  });
})();
