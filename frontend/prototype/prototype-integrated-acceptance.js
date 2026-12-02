/* Review and operate an admitted study using the signed operator documents on the host. */
window.OceanIntegratedAcceptance = {
  mount(root, {perform, node, status}) {
    const form = node(root, "details"), grid = node(root, "details");
    form.id = "formalControls";
    grid.id = "spatialControls";
    node(form, "summary", "研究准入、冻结与揭示");
    node(grid, "summary", "原生格与跨季节测试回放");
    const controls = [], fields = {}, actions = node(form, "div");
    const target = node(actions, "select");
    target.id = "formalTarget";
    target.setAttribute("aria-label", "获准揭示的目标版本");
    const report = node(form, "div"), detail = node(form, "div"), spatial = node(grid, "div");
    report.id = "formalResult";
    detail.id = "formalOriginal";
    spatial.id = "spatialResult";
    let state;
    const prior = {freeze:"review", issue:"freeze", authorize:"issuances", reveal:"authorization"};
    const num = x => x == null ? "—" : Number(x.toPrecision(9));
    const line = (parent, text) => node(parent, "p", text);
    function button(parent, id, label, work) {
      const b = node(parent, "button", label);
      b.id = id;
      b.onclick = () => perform(label, async (read, current) => {
        try {await work(read, current);}
        catch (e) {
          const reason = OceanBaselineEvaluation.reason(e);
          if (!reason) throw e;
          if (current()) status.textContent = "受阻 · " + reason;
          return;
        }
        if (current()) status.textContent = "已核对 · " + label;
      }, false, ["spatial-run", "formal-freeze", "formal-issue"].includes(id) ? 60000 : 10000);
      controls.push(b);
      return b;
    }
    function show(data) {
      state = data;
      report.replaceChildren();
      detail.replaceChildren();
      const selected = target.value;
      target.replaceChildren();
      for (const key of data.target_batches) node(target, "option", key).value = key;
      if (data.target_batches.includes(selected)) target.value = selected;
      line(report, (data.scope === "isolated_provider_rehearsal" ? "隔离提供方演练 · 测试评分" : "研究样本准入")+
        (data.freeze?.data.timing_mode?.startsWith("retrospective") ? " · 事后回放" : ""));
      if (data.admission?.blockers?.length) line(report, "待补 · " + data.admission.blockers.join(" / "));
      for (const [key, label] of Object.entries({review:"开发审核", freeze:"冻结", issuances:"签发", authorization:"揭示授权", first_open_attempt:"首次尝试开启", first_reveal:"首次成功揭示"})) {
        const step = data[key];
        if (step) line(report, label+" · "+step.saved_at+" · "+step.id);
      }
      for (const choice of data.freeze?.data.choices || []) line(report, "提前 "+choice.lead+" 天 · "+choice.method);
      const runs = data.issuances?.data.runs || [];
      for (const [i, record] of runs.entries()) {
        const item = node(report, "section");
        item.dataset.record = record.id;
        const reopen = node(item, "button", record.issue+" · 回读原签发 "+record.id);
        reopen.dataset.original = record.id;
        reopen.onclick = () => perform("读取原签发", async (read, current) => {
          const saved = await read("/formal-evaluation/runs/"+record.id);
          if (!current()) return;
          if (saved.record_id !== record.record_id || saved.result.prediction_sha256 !== record.prediction_sha256) throw Error("record mismatch");
          detail.replaceChildren();
          detail.dataset.record = saved.id;
          line(detail, saved.record_id+" · "+saved.result.prediction_sha256);
          line(detail, "输入截止 "+saved.result.prediction.as_of.cutoff);
          for (const day of saved.result.prediction.days) line(detail, day.target_date+" · 预测 "+num(day.intensity));
        });
        for (const d of data.scores[i].days) line(item, "提前 "+d.lead_days+" 天 · "+d.target_date+" · "+
          ({pending:"待评分",scored:"已评分",missing_observation:"缺测"}[d.status] || d.status)+
          " · "+(d.version || "—")+" · 绝对误差 "+num(d.absolute_error));
        for (const entry of data.scores[i].history) line(item,"评分版本 "+entry.version+" · "+entry.evaluation_id);
      }
      data.metrics.forEach((row, i) => line(report, "提前 "+(i+1)+" 天 · n="+row.n+" · MAE "+num(row.mae)));
    }
    for (const [key, label] of Object.entries({history:"读取本人研究记录", review:"审核开发结果", freeze:"冻结研究", issue:"签发冻结预测", authorize:"核验揭示授权", reveal:"导入获准观测并评分"})) {
      fields[key] = button(actions, "formal-"+key, label, async (read, current) => {
        const body = {action:key, expected_id:key === "review" ? state?.admission?.admission_id : state?.[prior[key]]?.id};
        if (key === "reveal") body.batch_id = target.value;
        const result = key === "history" ? await read("/formal-evaluation") : await read("/formal-evaluation", "POST", body);
        if (current()) show(result);
      });
    }
    for (const [id, label, method] of [["run","签发分格测试并回放","POST"],["read","读取空间回放","GET"]]) {
      button(grid, "spatial-"+id, label, async (read, current) => {
        const data = await read("/spatial-replay", method);
        if (!current()) return;
        spatial.replaceChildren();
        if (!data.record_id) {line(spatial,"尚无空间测试记录"); return;}
        spatial.dataset.record = data.record_id;
        line(spatial,"合成原生格测试 · "+data.record_id);
        for (const row of data.native.leads) line(spatial, "提前 "+row.lead+" 天 · 区域 H "+num(row.hours)+
          " h · E "+num(row.area_time)+" km²·日 · 强度 "+num(row.intensity)+" · 组成格 "+row.contributing_cells.join(" / "));
        for (const cell of data.native.cells) line(spatial,"格 "+cell.cell_id+" · 圆内海域 "+num(cell.circle_wet_km2)+
          " km² · "+cell.leads.map(r=>r.reason || ("E "+num(r.area_time))).join(" / "));
        for (const row of data.partitions.scores) line(spatial,row.partition+" · 提前 "+row.lead+" 天 · n="+row.n+
          "/"+row.opportunities+" · B0 MAE "+num(row.mae)+" · 共同配对 "+row.comparison.common_n+
          " · 无锋岭 MAE "+num(row.comparison.mae.ridge_base)+" · 有锋岭 MAE "+num(row.comparison.mae.ridge_front));
      });
    }
    return {
      sync(usable) {
        for (const b of controls) b.disabled = !usable;
        for (const [key, stage] of Object.entries(prior)) fields[key].disabled = !usable || !state?.[stage];
        fields.review.disabled = !usable || !state?.admission?.admission_id;
        target.disabled = !usable || !target.options.length;
      },
      clear() {
        state = null;
        for (const e of [target, report, detail, spatial]) {e.replaceChildren(); delete e.dataset.record;}
      },
    };
  },
};
