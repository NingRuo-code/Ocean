/* Private research panel. Requests share the owner workbench's authentication and cancellation. */
window.OceanDecisionStudy = {
  async read(url, options, signal) {
    const response = await fetch(url,{...options,signal,cache:"no-store",credentials:"omit"});
    if (response.ok) return response.json();
    const error = Error("http_"+response.status);
    if ([409,422,503].includes(response.status)) {
      const body = await response.json().catch(()=>null);
      const detail = body?.detail;
      const reason = Array.isArray(detail)
        ? detail.slice(0,3).map(e=>(e.loc || []).join(".")+" "+(e.msg || "")).join("；") : detail;
      if (typeof reason === "string") error.studyDetail = "未能完成核对 · " + reason.slice(0,600);
    }
    throw error;
  },
  mount(root, {perform, node, status}) {
    const panel = node(root, "details");
    panel.id = "decisionStudyPanel";
    node(panel, "summary", "建议规则与实际作业评价");
    const controls = [];
    let generation = 0;
    function action(label, id, run) {
      const button = node(panel, "button", label);
      button.id = id;
      controls.push(button);
      button.onclick = () => perform(label, async (read, current) => {
        try {
          await run(read, current);
          if (current()) status.textContent = "已核对 · " + label;
        } catch (error) {
          if (current() && error instanceof SyntaxError) status.textContent = "文件内容不是有效 JSON，请核对后重试。";
          else throw error;
        }
      });
    }
    function editor(label, id) {
      const field = node(panel, "label", label);
      const input = node(field, "textarea");
      input.id = id;
      input.rows = 4;
      input.style.width = "100%";
      const picker = node(field,"input");
      picker.type = "file";
      picker.id = id+"File";
      picker.accept = ".json,application/json";
      picker.onchange = async () => {
        const file = picker.files[0];
        const current = generation;
        if (!file) return;
        if (file.size > 4*1024*1024) {status.textContent="单份文件上限为 4 MiB，请按日期分批导入。";return;}
        const value = await file.text();
        if (generation === current && picker.files[0] === file) input.value = value;
      };
      return input;
    }
    function showJson(parent, label, data) {
      const box = node(parent, "details");
      node(box, "summary", label);
      const pre = node(box, "pre", JSON.stringify(data, null, 2));
      pre.style.whiteSpace = "pre-wrap";
      pre.style.overflowWrap = "anywhere";
    }
    if (new URLSearchParams(location.search).get("study") === "operations") {
      root.open = true;
      panel.open = true;
    }
    function table(parent, headings, rows) {
      const t = node(parent,"table");
      const head = node(t,"tr");
      for (const name of headings) node(head,"th",name);
      for (const cells of rows) {
        const row = node(t,"tr");
        for (const cell of cells) node(row,"td",cell ?? "—");
      }
    }
    const audit = node(panel, "div");
    action("核对八月真实开发窗口", "decisionAudit", async (read, current) => {
      const report = await read("/august-window-audit");
      if (!current()) return;
      audit.replaceChildren();
      audit.dataset.schema = report.schema_version;
      const s = report.summary, m = report.minimum_request;
      node(audit,"p","八月合格标签 " + s.qualified_days + "/31，归档小时覆盖 " + s.archived_days +
        " 天。可用历史窗口 B0 " + s.historical_windows.B0 + " 个，B1 " + s.historical_windows.B1 + " 个。");
      const field = node(audit,"label","检查签发日（UTC）");
      const date = node(field,"select");
      date.id = "decisionAuditDate";
      for (const day of [...new Set(report.windows.map(w=>w.issue_date))]) node(date,"option",day).value=day;
      const selectedRows = node(audit,"div");
      const draw = () => {
        selectedRows.replaceChildren();
        table(selectedRows,["输入批次","提前天数","目标日","缺少的历史日","B0 / B1 可配对"],
          report.windows.filter(w=>w.issue_date===date.value).map(w=>[w.batch_id || "待准入",w.lead,w.target_date,
            w.missing_history_dates.join("、") || "—",(w.b0_paired ? "可" : "待补")+" / "+(w.b1_paired ? "可" : "待补")]));
      };
      date.onchange=draw;
      draw();
      showJson(audit, "覆盖与最小补数范围", {summary:s, minimum_request:m});
      showJson(audit, "逐日证据", report.days);
      showJson(audit, "逐提前量窗口", report.windows);
    });
    let selected = null;
    node(panel,"p","先登记规则和签发日期，再绑定本人原预测。结果覆盖已记录的实际作业，未出海日的潜在收益未知。");
    const registration = editor("规则登记文件", "decisionRegistration");
    action("登记评价规则", "decisionRegister", async (read, current) => {
      const view = await read("/business-studies","POST",JSON.parse(registration.value));
      if (current()) render(view);
    });
    const list = node(panel, "div");
    action("读取已登记规则", "decisionHistory", async (read, current) => {
      const {studies} = await read("/business-studies");
      if (!current()) return;
      list.replaceChildren();
      for (const study of studies) {
        const button = node(list,"button",study.batch + " · " + study.registered_at);
        button.dataset.study = study.id;
        button.onclick = () => perform("回读评价",async (load,stillCurrent) => {
          const view = await load("/business-studies/"+encodeURIComponent(study.id));
          if (stillCurrent()) render(view);
        });
      }
      if (!studies.length) node(list,"p","尚无登记。");
    });
    const versionsLabel = node(panel,"label","按收到作业记录时的版本回查");
    const versions = node(versionsLabel,"select");
    versions.id = "decisionVersions";
    action("回查所选版本","decisionAsOf",async (read,current) => {
      const suffix = versions.value ? "?through="+encodeURIComponent(versions.value) : "";
      const view = await read(endpoint(suffix));
      if (current()) render(view, Boolean(suffix));
    });
    const ids = editor("签发 ID 列表（JSON 数组）", "decisionBinding");
    action("查找本批已签发预测","decisionFind",async (read,current) => {
      if (!selected) return;
      const {runs} = await read("/prediction-issuances");
      if (!current()) return;
      const r = selected.registration;
      ids.value = JSON.stringify(runs.filter(row=>row.request.batch_id === r.input_batch_id &&
        r.issue_dates.includes(row.request.issue_date)).map(row=>row.id), null, 2);
    });
    function endpoint(suffix) {return "/business-studies/"+encodeURIComponent(selected.id)+suffix;}
    action("绑定签发记录", "decisionBind", async (read,current) => {
      const view = await read(endpoint("/bind"),"POST",{issuance_ids:JSON.parse(ids.value)});
      if (current()) render(view);
    });
    const outcomes = editor("晚到作业结果或修订文件", "decisionOutcomes");
    const priorLabel = node(panel,"label","单日修订对应的上一版结果 ID");
    const priorId = node(priorLabel,"input");
    priorId.id = "decisionPrior";
    action("导入作业结果", "decisionImport", async (read,current) => {
      const loaded = JSON.parse(outcomes.value);
      const payload = Array.isArray(loaded) ? {days:loaded.map(day=>({day}))}
        : loaded.schema_version === "ocean-operation-day/v1" ? {days:[{day:loaded,previous_id:priorId.value.trim() || null}]} : loaded;
      const view = await read(endpoint("/outcomes"),"POST",payload);
      if (current()) render(view);
    });
    const result = node(panel,"article");
    result.id = "decisionResult";
    const labels = {recommend_met:"建议且达标",recommend_missed:"建议但未达标",no_recommend_met:"未建议但达标",no_recommend_missed:"未建议且未达标"};
    function render(view, historical = false) {
      selected = view;
      if (!historical) {
        versions.replaceChildren();
        node(versions,"option","最新").value = "";
        for (const item of view.versions || []) {
          node(versions,"option",item.date+" · "+item.version+" · "+item.received_at).value=item.id;
        }
      }
      result.replaceChildren();
      result.dataset.study = view.id;
      result.dataset.versions = String(view.versions?.length || 0);
      node(result,"h3",view.registration.batch);
      node(result,"p",view.registration.scope === "synthetic_development" ? "隔离测试批次" : "获准开发批次");
      if (historical) node(result,"p","历史快照 · 截至 " + view.versions.at(-1).received_at);
      node(result,"p","登记时间 " + view.registered_at + " · " + view.id);
      showJson(result,"登记的阈值、范围与输入版本",view.registration);
      showJson(result,"原签发与作业结果版本", {bindings:view.bindings, versions:view.versions});
      for (const group of view.groups || []) {
        const section = node(result,"details");
        section.dataset.group = group.metric+"-"+group.lead_days;
        const pct = group.coverage == null ? "—" : (group.coverage*100).toFixed(1)+"%";
        node(section,"summary",(group.metric === "cpue" ? "单位努力渔获" : "净收益")+" · 提前 "+group.lead_days+" 天 · 可评价 "+group.evaluable+" / 签发 "+group.issued+"（"+pct+"）");
        const comparison = node(section,"table");
        const heading = node(comparison,"tr");
        ["实际作业分类","登记规则","参照规则"].forEach(x=>node(heading,"th",x));
        for (const [key,name] of Object.entries(labels)) {
          const row = node(comparison,"tr");
          node(row,"td",name);
          for (const counts of [group.counts,group.reference_counts]) {
            const n = counts[key];
            node(row,"td",group.evaluable ? n+" / "+group.evaluable+"（"+(100*n/group.evaluable).toFixed(1)+"%）" : n+" · —");
          }
        }
        node(section,"p","规则版本 " + group.rule_version + " · 比例分母为可评价作业日 " + group.evaluable + "。");
        const paired = node(section,"details");
        node(paired,"summary","逐笔配对");
        table(paired,["目标 UTC 日","预测强度","实际结果（"+group.unit+"）","判定","作业版本"],
          group.rows.map(r=>[r.target_date,r.prediction,r.observed_outcome,labels[r.category] || r.issues.join("、"),r.outcome_version]));
        showJson(section,"缺项及涉及的签发数",group.exclusions);
        showJson(section,"组成记录、结果来源与未配对原因",group.rows);
      }
    }
    return {
      sync(usable) {
        for (const button of controls)
          button.disabled = !usable || (!selected && ["decisionFind","decisionBind","decisionImport","decisionAsOf"].includes(button.id));
        for (const button of list.querySelectorAll("button")) button.disabled = !usable;
      },
      clear() {
        generation++;
        selected = null;
        [ids,outcomes,registration,priorId].forEach(e=>e.value="");
        for (const e of panel.querySelectorAll('input[type=file]')) e.value="";
        for (const e of [list,result,audit,versions]) e.replaceChildren();
        delete result.dataset.study;
        delete result.dataset.versions;
      }
    };
  }
};
