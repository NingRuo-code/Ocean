/* Read exactly the public or synthetic forecast opened by a research link. */
(() => {
  const query = new URLSearchParams(location.search);
  if (query.get("view") !== "research") return;

  const panel = document.createElement("details");
  panel.className = "card";
  panel.id = "adviceResearchEvidence";
  const add = (parent, tag, text) => {
    const element = document.createElement(tag);
    if (text != null) element.textContent = text;
    parent.append(element);
    return element;
  };
  add(panel, "summary", "追溯普通预测页的结论");
  const form = add(panel, "form");
  function field(label, tag, value, type) {
    const node = add(add(form, "label", label + " "), tag);
    if (type) node.type = type;
    node.value = value;
    node.required = true;
    return node;
  }
  const mode = field("证据", "select", "");
  mode.add(new Option("真实资料", "real"));
  mode.add(new Option("模型演示", "demo"));
  mode.value = query.get("advice") === "demo" ? "demo" : "real";
  const day = field("UTC 目标日", "input", query.get("day") || state.date, "date");
  const lon = field("经度", "input", query.get("lon") ?? state.lon, "number");
  const lat = field("纬度", "input", query.get("lat") ?? state.lat, "number");
  const radius = field("半径（公里）", "input", query.get("radius_km") ?? state.range, "number");
  for (const [el, min, max] of [[lon,-180,180],[lat,-90,90],[radius,0,null]]) {
    el.step = "any";
    el.min = min;
    if (max != null) el.max = max;
  }
  const button = add(form, "button", "读取此结论的依据");
  button.type = "submit";
  button.id = "adviceResearchRead";
  const result = add(panel, "div");
  result.id = "adviceResearchResult";
  result.setAttribute("role", "status");
  add(panel, "p", "八包研究回放另用九月隔离签发批次：+1、+2 天选含锋面梯度提升树，+3 天选基础梯度提升树。本人研究记录可查该次冻结的批次、产物和评分版本。");
  add(panel, "p", "单位努力渔获量需同一作业群体、海域和 UTC 日的实测渔获（kg）与大于零的有效日志捕捞小时。确认零渔获可配对，未知值留空。");
  add(panel, "p", "净收益需同日归属的收入、币种和批准成本清单的逐项金额。两种业务规则各需适用作业类型、单位、阈值来源、研究组批准及独立验证。");
  add(panel, "p", "包内说明：deploy/FISHING-OUTCOMES.md。生成登记表：python tools/validate_fishing_outcomes.py template definition --metric cpue --output definition.json。净收益选 net_return。");
  add(panel, "p", "隔离配对演练：python tools/validate_fishing_outcomes.py demo --metric cpue 或 --metric net_return。");
  document.getElementById("pane-future").append(panel);
  let request;

  async function read() {
    request?.abort();
    const controller = new AbortController();
    request = controller;
    const iso = day.value;
    const center = [lon.valueAsNumber, lat.valueAsNumber];
    const km = radius.valueAsNumber;
    result.textContent = "正在核对…";
    const lines = [];
    try {
      if (!form.checkValidity() || km <= 0) throw Error("请填写有效日期、坐标和正半径。");
      lines.push(iso + " UTC · " + fmtCoord(...center) + " · " + km + " km");
      if (mode.value === "demo") {
        const data = window.OceanAdviceDemo, model = window.OceanAdviceModel;
        if (!data || !model) throw Error("缺少普通页冻结模型或特征版本。");
        const verified = await model.verify(data);
        if (verified === false) throw Error("冻结模型或输入摘要校验未通过。");
        lines.push("八月合成日历 · " + data.method + " · 提前 " + data.lead_days + " 天",
          "来源批次 " + data.batch + " · 版本 " + data.input_version + " · " + data.batch_sha256,
          "冻结 " + data.freeze, "模型产物 " + data.artifact);
        if (data.geometry.longitude !== center[0] || data.geometry.latitude !== center[1] || data.geometry.radius_km !== km) {
          lines.push("所选海域超出冻结演示范围。");
        } else if (!data.inputs[iso]) {
          lines.push("所选目标日缺少演示输入。");
        } else {
          const intensity = model.predict(data, data.inputs[iso]);
          lines.push("签发 " + data.issues[iso].issued_at + " · 输入 " + data.issues[iso].input_sha256,
            "预测活动强度 " + intensity.toFixed(6) + " " + data.units + " · 演示阈值 " + data.threshold);
        }
      } else {
        const service = OFData.serverMode();
        if (!service.base || service.userMode === "offline") throw Error("当前处于离线模式。");
        const params = new URLSearchParams({lon:center[0], lat:center[1], radius_km:km});
        const response = await fetch(service.base + "/fishing-advice/" + encodeURIComponent(iso) + "?" + params,
          {cache:"no-store", credentials:"omit", signal:controller.signal});
        if (!response.ok) throw Error("资料查询失败，HTTP " + response.status);
        const info = await response.json(), e = info.evidence;
        if (info.date !== iso || info.area?.center?.[0] !== center[0] || info.area?.center?.[1] !== center[1] ||
            info.area?.radius_km !== km || !e || !info.evidence_id) throw Error("返回的目标日、支持范围或证据标识不匹配。");
        const originalId = query.get("evidence_id");
        if (originalId && query.get("advice") === "real" && iso === query.get("day") &&
            center[0] === Number(query.get("lon")) && center[1] === Number(query.get("lat")) &&
            km === Number(query.get("radius_km")) && originalId !== info.evidence_id) {
          lines.push("版本已变化 · 原证据标识 " + originalId + "；下列为当前发布版本。");
        }
        lines.push(info.verdict + " · " + info.reason, "证据状态 " + info.status + " · " + e.scope,
          "来源 " + e.source + " · 版本 " + e.version + " · 单位 " + e.units,
          "来源摘要 " + e.source_sha256 + " · 许可 " + e.license);
        if (e.source_url) lines.push(e.source_url);
        const front = info.retrospective_front;
        if (front?.source_version) {
          lines.push("事后环境特征 · 锋面强度 · " + front.source_version + "（" +
            front.source_publication_date + "） · 合成日界待核",
            front.source + " · " + front.attribution + " · " + front.license);
          if (front.status === "available") {
            const f = front.statistics;
            lines.push("强度均值 " + f.mean.toFixed(3) + " °C/100 km · 有效格心 " +
              f.valid_pixel_count + "/" + f.pixel_count,
              "最小值 " + f.min.toFixed(3) + " · 中位数 " + f.median.toFixed(3) +
              " · P90 " + f.p90.toFixed(3) + " · 最大值 " + f.max.toFixed(3),
              "日成员 " + f.member + " · SHA-256 " + f.sha256);
          } else {
            lines.push(front.status === "missing_day" ? "本批次缺少当日日档。" : "本日档没有有效格心。");
          }
        } else if (front?.status === "restricted") {
          lines.push("当前无权查看锋面资料。");
        } else if (front?.status === "unavailable") {
          lines.push("锋面资料暂不可读取。");
        }
        if (e.publication_lookup) {
          const lookup = e.publication_lookup;
          lines.push((lookup.scope === "isolated_software_test" ? "隔离测试" : "审核发布") + " · 批次 " + lookup.batch,
            "该目标日无获准发布的签发建议 · " + lookup.release_sha256);
        }
        if (e.observation) {
          const obs = e.observation;
          if (obs.reported_hours != null) lines.push("归档作业 " + obs.reported_hours + " h · 分配口径 " + obs.allocation);
          lines.push("合格支持内 H " + (obs.hours ?? "—") + " h · E " + (obs.area_time ?? "—") + " km²·日");
        }
        if (e.historical_replay) {
          lines.push(e.scope === "isolated_software_test" ? "隔离测试 · 作业规则回放" : "真实资料 · 历史回放",
            "独立评价" + (e.historical_replay.assessment_passed ? "已达到" : "未达到") + "预登记标准");
          const gap = e.historical_replay.unissued;
          if (gap) lines.push("该日未签发 · 模拟截止 " + gap.cutoff + " · 输入摘要 " + gap.input_sha256,
            "规则 " + e.business.rule_version + " · " + e.business.rule_id,
            "历史回放展示审核 " + e.business.approved_at + " · " + e.business.approval_id);
        }
        if (e.forecast) {
          const f = e.forecast;
          if (f.reconstructed_at) lines.push("实际重建 " + f.reconstructed_at);
          if (f.activity_date) lines.push("活动前值 UTC 日 " + f.activity_date);
          lines.push((e.historical_replay ? "模拟签发 " : "签发 ") + f.issued_at + " · 提前 " + f.lead_days + " 天 · " + f.method + " · " + f.method_version,
            "活动预测 " + f.intensity + " " + e.units + " · " + f.timing_mode,
            "输入截止 " + f.input_cutoff + " · " + f.input_sha256, "预测摘要 " + f.prediction_sha256);
          if (f.model_artifact) lines.push("模型产物 " + f.model_artifact);
        }
        if (info.status === "reviewed_recommendation" || info.status === "historical_replay_recommendation") {
          const b = e.business;
          if (!e.historical_replay) lines.push(e.scope === "isolated_software_test" ? "隔离测试 · 作业规则回放" : "已审核的独立研究");
          lines.push("业务评价批次 " + b.batch + " · 研究登记 " + b.study_id,
            "作业类型 " + b.operation_type + " · 适用范围 " + e.support_id,
            "原签发 " + b.issuance_id + " · " + e.forecast.record_id,
            "规则 " + b.rule_version + " · " + b.rule_id,
            "建议阈值 ≥ " + b.trigger + " " + e.units + " · 参照阈值 ≥ " + b.reference_trigger + " " + e.units,
            "作业达标条件 " + b.metric + " ≥ " + b.outcome_threshold + " " + b.unit,
            "可评价 " + b.evaluable + " / 签发 " + b.issued + " · 登记规则正确 " + b.correct + " / " + b.evaluable +
            " · 同样本参照正确 " + b.reference_correct + " / " + b.evaluable,
            "预登记验收标准 " + b.criteria_id, "授权揭示 " + b.validation_release_id,
            "独立评价 " + b.evaluated_at + " · " + b.assessment_id, (e.historical_replay ? "历史回放展示审核 " : "发布审核 ") + b.approved_at + " · " + b.approval_id);
        } else {
          if (!e.historical_replay) lines.push("单位努力渔获量待验证 · 指定成本净收益待验证");
          lines.push("仍缺 " + e.missing.join("、"));
        }
        lines.push("证据标识 " + info.evidence_id);
      }
      if (controller !== request) return;
      result.replaceChildren();
      for (const text of lines) add(result, "p", text);
    } catch (error) {
      if (controller === request) result.textContent = "证据不可用：" + error.message;
    }
  }
  form.onsubmit = event => { event.preventDefault(); read(); };
  form.oninput = () => {
    request?.abort();
    request = null;
    result.textContent = "查询条件已更改，请读取对应依据。";
  };
  if (query.has("day")) {
    panel.open = true;
    read();
  }
})();
