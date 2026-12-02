/* Owner workbench for imported observations and forecasts saved before scoring. */
window.OceanPredictionIssuance = {
  mount(root, {perform, node, status}) {
    const section = node(root, "details");
    section.id = "issuedPredictionControls";
    node(section, "summary", "导入观测与签发预测");
    function control(label, tag, id) {
      const field = node(section, "label", label);
      field.className = "monthly-select";
      const input = node(field, tag);
      input.id = id;
      return input;
    }
    const batches = control("登记批次", "select", "issuedBatch");
    const date = control("签发日（12:00 UTC）", "input", "issuedDate");
    date.type = "date";
    date.value = "2024-08-07";
    const actions = node(section, "div");
    actions.className = "monthly-actions";
    function button(label, id, action) {
      const element = node(actions, "button", label);
      element.id = id;
      element.onclick = action;
      return element;
    }
    let imported, prepared, intent, displayed, enabled = false;
    const catalog = button("读取登记批次", "issuedCatalog", () => perform("读取可导入的批次。", async (read, current) => {
      const data = await read("/prediction-batches");
      if (!current()) return;
      clear();
      for (const row of data.batches) {
        node(batches, "option", row.title).value = row.batch_id;
      }
      status.textContent = "已读取 " + batches.options.length + " 个登记批次。";
    }));
    const check = button("检查批次并查看逐日缺项", "issuedCheck", () => perform("核对批次。", async (read, current) => {
      const receipt = await read("/prediction-batches/check", "POST", {batch_id:batches.value});
      if (!current()) return;
      summary.replaceChildren();
      summary.dataset.receipt = receipt.receipt_id;
      node(summary, "p", [receipt.batch_id, receipt.source, receipt.version, receipt.status].join(" · "));
      node(summary, "p", "回执 "+receipt.receipt_id+" · 授权 "+receipt.authorization_ref);
      if (receipt.geometry) {
        node(summary, "p", [receipt.day_boundary, receipt.geometry.longitude+"°E", receipt.geometry.latitude+"°N",
          receipt.geometry.radius_km+" km", receipt.hours_unit, receipt.area_time_unit, receipt.license].join(" · "));
        node(summary, "p", receipt.support_id+" · "+receipt.support_definition);
        node(summary, "p", "质量说明 · "+(receipt.quality_note || "未单列，逐日完整性声明见下方"));
      }
      const problem = issue => typeof issue === "string" ? issue : [issue.date, issue.field, issue.reason].filter(Boolean).join(" ");
      for (const issue of receipt.issues) node(summary, "p", problem(issue));
      for (const row of receipt.rows) node(summary, "p", [row.date, row.status, row.reason,
        row.coverage_complete == null ? null : "接收完整 "+(row.coverage_complete ? "是" : "否"),
        row.activity_complete == null ? null : "活动完整 "+(row.activity_complete ? "是" : "否"),
        ...row.issues.map(problem)].filter(Boolean).join(" · "));
      status.textContent = "已检查批次 · 合格 " + receipt.qualified_days + " 日";
    }));
    const intake = button("导入所选批次", "issuedImport", () => perform("核对来源与有效支持。", async (read, current) => {
      const batch = await read("/prediction-batches/import", "POST", {batch_id:batches.value});
      if (!current()) return;
      imported = batch;
      resetDraft();
      summary.replaceChildren();
      node(summary, "p", batch.source + " · " + batch.version + " · " +
        (batch.run_scope === "isolated_provider_rehearsal" ? "隔离提供方演练" : batch.evidence_kind === "synthetic_development" ? "合成测试资料" : "提供方开发批次"));
      node(summary, "p", "导入记录 " + batch.import_id + " · 固定圆 124°E、30°N、20 km").className = "result-identity";
      if (batch.authorization_ref) node(summary, "p", "授权依据 · "+batch.authorization_ref);
      const labels = {valid:"有效", valid_zero:"有效零", no_effective_area:"零有效面积",
        missing_observation:"缺观测", unknown_support:"支持未知",
        different_activity_and_reception_support:"活动与接收范围不一致", reception_support_unconfirmed:"接收覆盖未经确认"};
      for (const row of batch.rows) {
        const item = node(summary, "p", row.date + " · " + (labels[row.status] || row.status) +
          " · H " + (row.hours ?? "—") + " h · E " + (row.area_time ?? "—") +
          " km²·日 · 强度 " + (row.intensity ?? "—") +
          (row.reason && row.reason !== row.status ? " · " + (labels[row.reason] || row.reason) : ""));
        item.dataset.day = row.date;
      }
      status.textContent = "已导入并核对 " + batch.rows.length + " 个 UTC 日。";
    }));
    const prepare = button("核对签发输入", "issuedPrepare", () => perform("按签发时刻筛选三日输入。", async (read, current) => {
      const data = await read("/prediction-issuances/options", "POST", {batch_id:batches.value,issue_date:date.value});
      if (!current()) return;
      prepared = data;
      intent = null;
      showAsOf(data.as_of);
      status.textContent = data.as_of.latest_activity == null ? "缺合格历史活动，无法签发。" : "已核对输入，可以签发。";
    }));
    const submit = button("保存三个提前量的预测", "issuedSubmit", () => perform("正在保存本人签发记录。", async (read, current) => {
      intent ??= crypto.randomUUID().replaceAll("-", "");
      const body = {batch_id:prepared.batch_id, issue_date:prepared.issue_date, input_sha256:prepared.input_sha256, intent_id:intent};
      const record = await read("/prediction-issuances", "POST", body);
      if (!current()) return;
      if (record.intent_id !== intent || record.input_sha256 !== prepared.input_sha256) throw Error("contract");
      showRecord(record);
      await loadScores(record, read, current);
      if (!current()) return;
      prepared = null;
      status.textContent = "已保存三个提前量，可从本人历史重开。";
    }));
    const summary = node(section, "div");
    summary.id = "issuedBatchSummary";
    const inputList = node(section, "div");
    inputList.id = "issuedInputs";
    const result = node(section, "div");
    result.className = "result-identity";
    result.id = "issuedRecord";
    const scorePanel = node(section, "section");
    scorePanel.hidden = true;
    node(scorePanel, "h4", "晚到观测评分");
    const targetLabel = node(scorePanel, "label", "目标观测批次 ");
    const targets = node(targetLabel, "select");
    targets.id = "scoreTarget";
    const leadLabel = node(scorePanel, "label", " 提前量 ");
    const lead = node(leadLabel, "select");
    lead.id = "scoreLead";
    for (const n of [1,2,3]) node(lead, "option", n + " 天").value = String(n);
    const scoreButton = node(scorePanel, "button", "导入目标观测并追加评分");
    scoreButton.id = "scoreAppend";
    const versions = node(scorePanel, "div");
    versions.id = "scoreVersions";
    const evaluation = OceanBaselineEvaluation.mount(root, {perform, node, status});
    const models = OceanBaselineEvaluation.mount(root, {perform, node, status}, true);
    const integrated = OceanIntegratedAcceptance.mount(root, {perform, node, status});
    scoreButton.onclick = () => perform("核对目标观测与原签发。", async (read, current) => {
      const record = displayed, batch_id = targets.value, lead_days = Number(lead.value);
      const batch = await read("/prediction-batches/import", "POST", {batch_id});
      if (!current()) return;
      let data;
      try {
        data = await read("/prediction-issuances/" + record.id + "/scores", "POST", {
          record_id:record.record_id, prediction_sha256:record.result.prediction_sha256, import_id:batch.import_id, lead_days});
      } catch (error) {
        if (!current()) return;
        if (error.message === "http_422" || error.message === "http_409") {
          status.textContent = error.message === "http_422" ? "观测与所选目标日或有效范围未能配对，评价未追加。" :
            "签发顺序、记录摘要或修订版本不相容，评价未追加。";
          return;
        }
        throw error;
      }
      if (current()) {
        renderScores(record, data);
        status.textContent = "已核对该提前量，历史含 " + data.history.length + " 份评价。";
      }
    });
    const scoreLabels = {pending:"待评分", scored:"已评分", valid_zero:"有效零", missing_observation:"目标缺测",
      no_effective_area:"零有效面积", unknown_support:"支持未知"};
    function renderScores(record, data) {
      if (data.run_id !== record.id || data.prediction_sha256 !== record.result.prediction_sha256 ||
          data.record_id !== record.record_id || data.days.length !== 3) throw Error("contract");
      const scope = data.evidence_kind === "synthetic_development" ? "测试结果" : "事后回测 · 开发资料";
      for (const row of data.days) {
        const item = result.querySelector('[data-lead="' + row.lead_days + '"]');
        const forecast = record.result.prediction.days[row.lead_days-1];
        if (!item || row.target_date !== forecast.target_date) throw Error("contract");
        item.textContent = "提前 " + row.lead_days + " 日 · " + row.target_date + " · 预测 " +
          forecast.intensity + " h/(km²·日) · " + (scoreLabels[row.status] || row.status) + " · " + scope +
          " · 绝对误差 " + (row.absolute_error == null ? "—" : Number(row.absolute_error.toPrecision(10))) +
          " · n=" + row.n + (row.status === "pending" ? " · MAE —" : "");
      }
      versions.replaceChildren();
      versions.dataset.count = data.history.length;
      for (const entry of data.history) {
        const d = node(versions, "details");
        node(d, "summary", "提前 " + entry.lead_days + " 日 · " + entry.source + " " + entry.version + " · " +
          (scoreLabels[entry.status] || entry.status) + " · 绝对误差 " +
          (entry.absolute_error == null ? "—" : Number(entry.absolute_error.toPrecision(10))));
        node(d, "p", "H " + (entry.hours ?? "—") + " · E " + (entry.area_time ?? "—") + " · 来源可得 " +
          (entry.source_available_at ?? "未知") + " · 本人导入 " + entry.owner_imported_at + " · 评价 " + entry.scored_at);
        node(d, "p", "评价 " + entry.evaluation_id + " · 前版 " + (entry.previous_evaluation_id ?? "无")).className = "result-identity";
      }
    }
    async function loadScores(record, read, current) {
      const data = await read("/prediction-issuances/" + record.id + "/scores");
      if (!current()) return;
      renderScores(record, data);
      const controlled = Boolean(record.result.prediction.freeze);
      targetLabel.hidden = leadLabel.hidden = scoreButton.hidden = controlled;
      if (controlled) {
        targets.replaceChildren();
        scorePanel.hidden = false;
        return;
      }
      const list = await read("/prediction-batches?targets=true");
      if (!current()) return;
      targets.replaceChildren();
      for (const batch of list.batches) {
        if ((batch.scope === "synthetic_development") === (record.result.evidence_kind === "synthetic_development"))
          node(targets, "option", batch.title).value = batch.batch_id;
      }
      scorePanel.hidden = false;
    }

    function showAsOf(asOf) {
      inputList.replaceChildren();
      node(inputList, "p", "输入截止 " + asOf.cutoff + " · 最近可用活动强度 " + (asOf.latest_activity ?? "—"));
      node(inputList, "p", "最近值基线使用活动强度。海温和锋面在此核对签发时的可用性。");
      const kinds = {activity:"活动", sst:"海温", front:"锋面"};
      const reasons = {availability_unknown:"可得时间未知", released_after_cutoff:"晚于截止",
        unqualified_activity:"活动观测未达到标签要求", missing_value:"缺观测值",
        superseded_at_issue:"签发时已有新版", ambiguous_revision:"版本冲突"};
      for (const row of asOf.inputs) {
        const item = node(inputList, "p", (kinds[row.kind] || row.kind) + " · " + row.source + " " + row.version +
          " · 观测 " + row.observed_start + " 至 " + row.observed_end + " · 可得 " + (row.available_at ?? "未知") +
          " · " + (row.selected ? "采用 " + row.value : "排除 · " + (reasons[row.reason] || row.reason)));
        item.dataset.reason = row.reason;
      }
    }
    function showRecord(record) {
      const snapshot = record.result.prediction;
      if (!/^[a-f0-9]{32}$/.test(record.id) || !/^sha256:[a-f0-9]{64}$/.test(record.result.prediction_sha256) ||
          snapshot.days.length !== 3 || snapshot.days.some((row,i) => row.lead_days !== i+1 || !Number.isFinite(row.intensity))) throw Error("contract");
      section.open = true;
      displayed = record;
      showAsOf(snapshot.as_of);
      result.replaceChildren();
      result.dataset.runId = record.id;
      result.dataset.digest = record.result.prediction_sha256;
      node(result, "p", (snapshot.input_mode === "synthetic_replay" ? "合成测试资料" : "事后回测 · 开发资料") +
        " · 本人记录 " + record.id + " · 历史签发 " + snapshot.issued_at + " · 实际提交 " + record.submitted_at);
      for (const row of snapshot.days) {
        const item = node(result, "p", "提前 " + row.lead_days + " 日 · " + row.target_date + " · 强度 " +
          row.intensity + " h/(km²·日) · 正在读取评价");
        item.dataset.lead = row.lead_days;
      }
      if (snapshot.freeze?.artifact_ids) node(result,"p","逐档模型 "+snapshot.freeze.methods.join(" / ")+" · 产物 "+snapshot.freeze.artifact_ids.join(" / "));
      node(result, "p", "预测摘要 " + record.result.prediction_sha256);
    }
    function sync(usable) {
      enabled = usable;
      evaluation.sync(usable);
      models.sync(usable);
      integrated.sync(usable);
      check.disabled = !usable || !batches.value;
      catalog.disabled = !usable;
      batches.disabled = !usable || !batches.options.length;
      date.disabled = !usable;
      intake.disabled = !usable || !batches.value;
      prepare.disabled = !usable || !imported || !date.value;
      submit.disabled = !usable || prepared?.as_of.latest_activity == null;
      targets.disabled = lead.disabled = scoreButton.disabled = !usable || !displayed || !targets.value;
    }
    function resetDraft() {
      intent = prepared = null;
      displayed = null;
      scorePanel.hidden = true;
      versions.replaceChildren();
      delete versions.dataset.count;
      targets.replaceChildren();
      inputList.replaceChildren();
      result.replaceChildren();
      delete result.dataset.runId;
      delete result.dataset.digest;
      sync(enabled);
    }
    function clear() {
      evaluation.clear();
      models.clear();
      integrated.clear();
      batches.replaceChildren();
      imported = null;
      summary.replaceChildren();
      resetDraft();
    }
    batches.onchange = () => {imported = null; summary.replaceChildren(); resetDraft();};
    date.onchange = resetDraft;
    async function addHistory(entries, read, current) {
      const data = await read("/prediction-issuances");
      if (!current()) return 0;
      for (const row of data.runs) {
        const item = node(entries, "button", row.request.issue_date + " · 先签发预测 · " + row.request.batch_id);
        item.dataset.issuanceId = row.id;
        item.onclick = () => perform("读取原签发快照。", async (load, selected) => {
          const original = await load("/prediction-issuances/" + row.id);
          if (!selected()) return;
          if (original.id !== row.id || original.record_id !== row.record_id) throw Error("contract");
          resetDraft();
          summary.replaceChildren();
          showRecord(original);
          await loadScores(original, load, selected);
          if (!selected()) return;
          status.textContent = "已从本人历史读回原签发预测。";
        });
      }
      return data.runs.length;
    }
    return {sync, clear, addHistory};
  },
};
