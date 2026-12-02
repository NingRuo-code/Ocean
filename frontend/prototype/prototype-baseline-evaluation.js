/* Local owner-controlled calendar experiment. All displayed numbers come from saved runs. */
window.OceanBaselineEvaluation = {
  reason(error) {
    const headers = error.cause;
    const encoded = headers?.get?.("X-Ocean-Evaluation-Reason-UTF8");
    return encoded ? decodeURIComponent(encoded) : headers?.get?.("X-Ocean-Evaluation-Reason");
  },
  mount(root, {perform, node, status}, models = false) {
    const prefix = models ? "model" : "ev";
    const section = node(root, "details");
    section.id = models ? "modelControls" : "evaluationControls";
    node(section, "summary", models ? "岭回归与树模型配对比较" : "基线与冻结评估");
    node(section, "p", "固定圆合成日历 · 所有签发均为 12:00 UTC，误差单位为 h/(km²·日)。");
    const actions = node(section, "div");
    actions.className = "monthly-actions";
    let state, admission;
    const controls = [];
    function button(id, label, action) {
      const b = node(actions, "button", label);
      b.id = prefix + id;
      b.onclick = () => perform(label, async (read, current) => {
        const path = models ? "/model-evaluation" : "/baseline-evaluation";
        if (id === "Real") {
          const r = await read("/baseline-evaluation/real-conditions");
          if (!current()) return;
          admission = r;
          real.dataset.admissionId = r.admission_id;
          delete real.dataset.comparisonId;
          real.textContent = (r.run_scope === "isolated_provider_rehearsal" ? "隔离提供方演练" : "真实八月") + " · 合格 " + r.qualified_days + "/" + r.archived_days +
            " 日 · 有效历史窗 B0 " + r.historical_windows.B0 + "、B1 " + r.historical_windows.B1 +
            " · 待补 " + (r.blockers.join(" / ") || "无") + " · 独立 MAE —";
          for (const [role, rows] of Object.entries(r.lead_windows || {})) {
            for (const row of rows) {
              const reasons=Object.entries(row.excluded).map(([reason,count])=>reason+" × "+count);
              node(real,"p",role+" · 提前 "+row.lead+" 天 · B0 "+row.b0_windows+" 窗 / B1 "+row.b1_windows+
                " 窗 · 机会 "+row.opportunities+" · 排除 "+(reasons.join(" / ") || "无"));
            }
          }
          if (r.source_versions?.length) {
            const versions=node(real,"details");
            node(versions,"summary","来源版本与首次可得依据");
            for (const source of r.source_versions) node(versions,"p",[source.kind,source.source,source.version,
              "时点未知 "+source.availability_unknown,"发布时间依据 "+(source.first_publication_evidence || "待补")].join(" · "));
          }
          return;
        }
        if (id === "RunDevelopment") {
          const result = await read(path+(models ? "/development-comparison" : "/development-baseline"),"POST",{expected_id:admission.admission_id});
          if (!current()) return;
          real.replaceChildren();
          real.dataset.comparisonId = result.id;
          node(real,"strong",(admission.run_scope === "isolated_provider_rehearsal" ? "隔离提供方演练" : result.data.scope === "verified_as_of" ? "签发时点可得" : "事后回测") +
            (models ? " · 八月候选配对比较 " : " · 八月开发基线 ") + result.id);
          if (models) {showComparison(real,result.data.comparison);return;}
          for (const role of ["train","validation"]) for (const m of ["B0","B1"]) {
            node(real,"div",role+" · "+m+" · "+result.data.metrics[role][m].map((v,i)=>
              (i+1)+" 天 n="+v.n+"，MAE "+number(v.mae)).join(" / "));
          }
          return;
        }
        if (id === "Replay") {
          let replay;
          try {replay = await read(path+"/replay");}
          catch (error) {
            const reason = OceanBaselineEvaluation.reason(error);
            if (!current()) return;
            if (!reason) throw error;
            replayResult.textContent="复算受阻 · "+reason;
            status.textContent=replayResult.textContent;
            return;
          }
          if (!current()) return;
          replayResult.textContent = replay.runs.map(r=>r.id+" · "+r.prediction_sha256).join(" / ");
          status.textContent = "已核对 · " + label;
          return;
        }
        const expected = {freeze:state?.baseline, issue:state?.freeze, reveal:state?.issuances}[action];
        const body = {action};
        if (expected) body.expected_id = expected.id;
        if (action === "reveal") body.target_batch = batch.value;
        let data;
        try {
          data = action ? await read(path, "POST", body) : await read(path);
        } catch (error) {
          const reason = OceanBaselineEvaluation.reason(error);
          if (!current()) return;
          if (!reason) throw error;
          status.textContent = "操作受阻 · " + reason;
          return;
        }
        if (!current()) return;
        state = data;
        render();
        status.textContent = "已核对 · " + label;
      }, false, ["RunDevelopment", "Baseline", "Freeze", "Issue"].includes(id) ? 60000 : 10000);
      controls.push(b);
    }
    button("Import", "导入训练、验证与签发历史", "import");
    button("Baseline", models ? "训练并比较六项候选" : "运行 B0 / B1", "baseline");
    button("Freeze", models ? "冻结逐档模型和评分规则" : "冻结逐档基线与评分方案", "freeze");
    button("Issue", "签发三日记录", "issue");
    const batch = node(actions, "select");
    batch.id = prefix+"Batch";
    batch.setAttribute("aria-label", "合成目标批次");
    for (const [key,label] of (models ? [["later","29–31 日 · 含缺测和零"],["earlier","27–28 日 · 初版"],["revised","28 日 · 修订"]] : [["later","26–28 日 · 含缺测和零"],["earlier","24–25 日 · 初版"],["revised","25 日 · 修订"]])) {
      node(batch, "option", label).value = (models ? "target-model-" : "target-evaluation-") + key;
    }
    button("Reveal", "导入所选目标并追加评分", "reveal");
    button("History", "读取本人冻结评估");
    if (models) button("Replay","从冻结产物复算三笔预测");
    button("Real", "核对真实运行条件");
    button("RunDevelopment", models ? "运行获准的真实候选比较" : "运行或读取获准的八月开发基线");
    const out = node(section, "div"), real = node(section, "div");
    const replayResult=node(section,"p");
    replayResult.id=prefix+"ReplayResult";
    out.id = models ? "modelResult" : "evaluationResult";
    real.id = prefix+"RealResult";
    const number = value => value == null ? "—" : Number(value.toPrecision(8));
    function showComparison(parent,comp) {
      const names={B0:"最近活动 B0",B1:"近期均值 B1",ridge_base:"岭回归（无锋面）",ridge_front:"岭回归（加锋面）",tree_base:"梯度提升树（无锋面）",tree_front:"梯度提升树（加锋面）"};
      for (const row of comp.leads) {
        const section=node(parent,"details");
        section.dataset.comparisonLead=row.lead;
        node(section,"summary","提前 "+row.lead+" 天 · "+(names[row.method] || "待选")+" · 共同配对 "+row.common_issues.length);
        const table=node(section,"table"), header=node(table,"tr");
        for (const title of ["候选","可评分数","共同 MAE","与 B0 之差","与 B1 之差","可入选"]) node(header,"th",title);
        for (const [key,m] of Object.entries(row.metrics)) {
          const tr=node(table,"tr");
          for (const cell of [names[key],m.individual_n,number(m.mae_common),number(m.delta_b0),number(m.delta_b1),m.eligible?"是":"否"]) node(tr,"td",String(cell));
        }
        node(section,"p","合格训练 "+row.fit_count+" 笔 · 验证共同签发日 "+row.common_issues.join("、"));
        for (const r of row.rows) if(Object.keys(r.exclusions).length) node(section,"p",r.issue+" → "+r.target+" · "+Object.entries(r.exclusions).map(([k,v])=>names[k]+" "+v).join(" / "));
        if(!row.method) node(section,"p",row.reason);
      }
    }
    function render() {
      out.replaceChildren();
      const {imports, baseline, freeze, issuances, scores, metrics, first_reveal} = state;
      if (imports) {
        const d=node(out,"details");
        node(d,"summary","已导入的 H/E 与时空范围");
        for (const b of imports.data.batches) {
          node(d,"p",b.source + " " + b.version + " · " + b.license + " · " + b.support_id);
          for (const r of b.rows) node(d,"p",r.date + " · H " + (r.hours ?? "—") + " · E " +
            (r.area_time ?? "—") + " · " + r.status + " · 可得 " + (r.available_at ?? "未知"));
        }
      }
      if (baseline) {
        const dev = node(out, "details");
        node(dev, "summary", "训练与时间验证 · 输入和基线误差");
        const data = baseline.data;
        if (data.comparison) showComparison(out,data.comparison);
        for (const [role,title] of [["train","训练"],["validation","时间验证"]]) {
          for (const method of ["B0","B1"]) node(dev,"p",title + " " + method + " · " +
            data.metrics[role][method].map((m,i) => "提前 " + (i+1) + " 天 n=" + m.n + "，MAE " + number(m.mae)).join(" / "));
        }
        node(dev,"p","B2 缺少两个合格训练年度。");
        for (const row of data.rows) {
          const d = node(dev, "details");
          node(d, "summary", row.inputs.cutoff + " · B0 " + number(row.values.B0) + " · B1 " + number(row.values.B1));
          row.inputs.inputs.forEach(i => node(d,"p",i.kind + " · " + i.source + " " + i.version + " · " +
            i.observed_start + " · 可得 " + (i.available_at ?? "未知") + " · " + i.reason));
        }
      }
      if (freeze) node(out,"p","冻结 " + freeze.id + " · " + freeze.saved_at + " · 三档 " +
        freeze.data.choices.map(x=>x.method).join(" / "));
      if (first_reveal) node(out,"p","首次揭示 " + first_reveal.at + " · " + first_reveal.batch);
      for (const [idx,run] of (issuances?.data.runs ?? []).entries()) {
        const group = node(out, "div");
        group.dataset.record = run.id;
        node(group, "p",run.issue + " · 本人记录 " + run.id + " · 摘要 " + run.prediction_sha256);
        for (const [i,item] of scores[idx].days.entries()) {
          const day=freeze.data.plans[idx].days[i];
          const label={pending:"待评分",scored:"已评分",missing_observation:"目标缺测",no_effective_area:"零有效面积"};
          node(group,"p",day.target_date + " · 提前 " + (i+1) + " 天 · 预测 " + number(day.intensity) +
            " · " + (label[item.status] ?? item.status) + " · " + (item.version ?? "—") + " · 绝对误差 " + number(item.absolute_error));
        }
      }
      if (issuances) node(out,"p","测试 MAE · " + metrics.map((m,i)=> (i+1) + " 天 " + number(m.mae) + "（n=" + m.n + "）").join(" / "));
    }
    return {
      sync(usable) {
        for (const b of controls) b.disabled = !usable ||
          (b.id === prefix+"Replay" && !state?.issuances) || (b.id === prefix+"RunDevelopment" && (!admission || admission.blockers.length > 0)) ||
          (b.id === prefix+"Baseline" && !state?.imports) || (b.id === prefix+"Freeze" && !state?.baseline) || (b.id === prefix+"Issue" && !state?.freeze) ||
          (b.id === prefix+"Reveal" && !state?.issuances);
        batch.disabled = !usable;
      },
      clear() {
        state = null; admission = null;
        delete real.dataset.admissionId; delete real.dataset.comparisonId;
        replayResult.replaceChildren(); out.replaceChildren(); real.replaceChildren();
      }
    };
  },
};
