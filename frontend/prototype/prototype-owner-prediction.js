/* Owner-only reading of the registered activity persistence example. */
(function () {
  const purpose = "known_activity_persistence";
  const schema = "ocean-owner-activity-persistence-run/v1";
  const sample = "cc0-east-china-sea-development/v1";
  const comparisonSample = "cc0-local-model-comparison/v1";
  const api = "/query/monthly-analysis/owner-runs";
  const hash = /^sha256:[0-9a-f]{64}$/;
  const identifier = /^[0-9a-f]{32}$/;
  const days = [1, 2, 3];
  const draftKeys = ["issue_date", "longitude", "latitude", "radius_km", "sample_id"];
  const {source, sameSource, json} = OceanPublicRead;

  function node(parent, tag, text) {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = text;
    parent.append(item);
    return item;
  }

  function describe(request) {
    return request.issue_date + " UTC · " + fmtCoord(request.longitude, request.latitude) + " · " + request.radius_km + " km" +
      (request.sample_id === comparisonSample ? " · 合成模型比较" : "");
  }

  function validRequest(request) {
    return request?.purpose === purpose && ((request.method_version === "activity-persistence/v1" && request.sample_id === sample) ||
      (request.method_version === "local-model-comparison/v1" && request.sample_id === comparisonSample)) && hash.test(request.input_version) &&
      /^\d{4}-\d{2}-\d{2}$/.test(request.issue_date) &&
      [request.longitude, request.latitude, request.radius_km].every(Number.isFinite) &&
      Array.isArray(request.leads) && request.leads.join(",") === "1,2,3";
  }

  function check(record, expected = {}) {
    if (record?.schema_version !== schema || !identifier.test(record.id) ||
        !identifier.test(record.intent_id) || !hash.test(record.record_id) ||
        !validRequest(record.request) || record.input_sha256 !== record.request.input_version ||
        (expected.id && record.id !== expected.id) ||
        (expected.intent_id && record.intent_id !== expected.intent_id) ||
        (expected.record_id && record.record_id !== expected.record_id) ||
        (expected.request && [...draftKeys, "input_version"].some(key => record.request[key] !== expected.request[key]))) throw Error("contract");
    if (record.state === "failed" && record.result === null && record.error?.code === "calculation_failed") return record;
    const result = record.result;
    if (record.state !== "completed" || !hash.test(result?.result_id) ||
        result.evidence_kind !== "synthetic_example" || result.research_ready !== false ||
        result.units?.hours !== "h" || result.units?.exposure !== "km²·d" ||
        result.units?.intensity !== "h/(km²·d)" || result.source?.partition !== "development_only" ||
        result.prediction?.issued_at !== record.request.issue_date + "T12:00:00Z" ||
        !Array.isArray(result.prediction.days) || result.prediction.days.length !== days.length ||
        !Array.isArray(result.evaluation?.days) || result.evaluation.days.length !== days.length) throw Error("contract");
    for (const [index, lead] of days.entries()) {
      const row = result.prediction.days[index], score = result.evaluation.days[index];
      const target = addDays(record.request.issue_date, lead);
      if (row.lead_days !== lead || score.lead_days !== lead || row.target_date !== target ||
          score.target_date !== target || ![row.hours, row.exposure, row.intensity].every(Number.isFinite) ||
          !(score.status === "scored" && score.n === 1 &&
            [score.observed_hours, score.observed_exposure, score.observed_intensity, score.mae].every(Number.isFinite) ||
            score.status === "unobserved" && score.n === 0 && score.mae === null &&
            score.observed_hours === null && score.observed_exposure === null && score.observed_intensity === null)) throw Error("contract");
    }
    return record;
  }

  function render(parent, record, expected) {
    check(record, expected);
    parent.replaceChildren();
    parent.dataset.runId = record.id;
    node(parent, "p", "原条件 " + describe(record.request) + " · 第 1、2、3 日");
    node(parent, "p", "任务 " + record.id + " · 意图 " + record.intent_id).className = "result-identity";
    if (!record.result) {
      node(parent, "p", "计算失败。已保存失败记录，没有发布预测。");
      return;
    }
    const {prediction, evaluation, result_id, source: provenance} = record.result;
    const input = prediction.last_observation;
    node(parent, "p", "签发 " + prediction.issued_at + " · 最近活动 " + input.date +
      "，" + input.available_at + " 可用，距签发日 " + prediction.observation_lag_days + " 天。");
    node(parent, "p", "合成开发小例 · " + provenance.license + " · H 为活动小时，E 为有效面积时间，H/E 为活动强度。");
    const predictions = node(parent, "ol");
    prediction.days.forEach(row => {
      const item = node(predictions, "li", "第 " + row.lead_days + " 日 " + row.target_date +
        "：预测 H " + row.hours + " h / E " + row.exposure + " km²·d，H/E " + row.intensity + " h/(km²·d)");
      item.dataset.lead = row.lead_days;
    });
    node(parent, "h3", "事后评分");
    const scores = node(parent, "ol");
    evaluation.days.forEach(row => {
      const score = row.n ? "实值 " + row.observed_intensity + " h/(km²·d)，MAE " + row.mae + " h/(km²·d)，n=1" :
        "目标缺测，MAE 未计算，n=0";
      const item = node(scores, "li", "第 " + row.lead_days + " 日 " + row.target_date + "：" + score);
      item.dataset.score = row.lead_days;
    });
    if (record.result.comparison) {
      node(parent, "h3", "合成时间验证 · 模型比较");
      const comparison = record.result.comparison;
      node(parent, "p", "训练截至 " + comparison.train_until + "，验证始于 " + comparison.validation_from +
        "。签发前最近三日中可用的活动日期：" + comparison.history_dates.join("、") + "。");
      node(parent, "p", "scikit-learn " + comparison.environment.sklearn + " · 逐提前量等权 MAE · 固定训练集与模型，输出保留原值。");
      const labels = {persistence:"最近值", recent_mean:"三日均值", seasonal:"往年同期", ridge_base:"回归", ridge_front:"回归加锋面", tree_base:"提升树", tree_front:"提升树加锋面"};
      for (const item of comparison.leads) {
        const group = node(parent, "details");
        node(group, "summary", "提前 " + item.lead + " 日 · 验证签发 " + item.evaluation.issued + " 次 · 有效目标 " + item.evaluation.valid_labels + " 个");
        const latest = item.forecasts.at(-1);
        for (const [key, m] of Object.entries(item.evaluation.metrics)) {
          const val = latest.estimates[key];
          node(group, "p", labels[key] + " · 本次预测 " + (val?.toFixed(3) ?? "缺输入") +
            " · 验证 MAE " + (m.mae?.toFixed(3) ?? "待验") + " h/(km²·d) · n=" + m.n);
        }
        node(group,"p","相对往年同期的变化（最近值基线） " +
          (latest.relative_to_seasonal.persistence == null ? "常态不足或为零" : (100 * latest.relative_to_seasonal.persistence).toFixed(1) + "%"));
        node(group,"p","训练样本 " + item.fit_count + " · 训练版本 " + item.fit_id).className = "result-identity";
        if (item.split) node(group,"p","最后训练目标 " + item.split.last_training_target + " · 首个验证输入 " +
          item.split.first_validation_input + " · 间隔 " + item.split.separation_days + " 天。");
        for (const [key, pair] of Object.entries(item.evaluation.paired)) {
          if ("base_mae" in pair) node(group, "p", labels[key+"_base"] + " · 同一批目标的 MAE，基础模型 " +
            (pair.base_mae?.toFixed(3) ?? "—") + "，加入锋面 " + (pair.front_mae?.toFixed(3) ?? "—") + " h/(km²·d)");
          node(group, "p", labels[key+"_base"] + "加入锋面后的配对 MAE 降幅 " +
            (pair.mae_gain?.toFixed(3) ?? "待验") + " · n=" + pair.paired + "。单个连续验证块不足以估计跨组区间。");
        }
      }
      if (comparison.spatial) {
        node(parent,"h4","合成 0.01° 原生格 · 圆内部分范围");
        const table = node(parent,"table");
        const head = node(table,"tr");
        for (const label of ["格网西南角","第 1 日","第 2 日","第 3 日"]) node(head,"th",label);
        for (const cell of comparison.spatial.cells) {
          const tr = node(table,"tr");
          node(tr,"th",cell.lon.toFixed(2) + "°E " + cell.lat.toFixed(2) + "°N");
          for (const lead of days) {
            const row = cell.leads.find(item=>item.lead===lead);
            node(tr,"td",row ? row.intensity.toFixed(3) : "缺支持");
          }
        }
        for (const row of comparison.spatial.supported_aggregates) {
          node(parent,"p","第 " + row.lead + " 日格网合计 H " + row.hours.toFixed(3) + " h，E " +
            row.area_time.toFixed(3) + " km²·d，H/E " + row.intensity.toFixed(3) + " h/(km²·d)。");
        }
      }
    }
    node(parent, "p", "单日各自评分。结果仅用于核验软件链路。");
    const locate = node(parent, "button", "地图定位到原签发日和固定圆");
    locate.onclick = () => {
      const r = record.request;
      const radius = document.querySelector('#rangeSeg button[data-range="' + r.radius_km + '"]');
      if (!radius || clampDate(r.issue_date) !== r.issue_date) return;
      if (state.range !== r.radius_km) radius.click();
      setOrigin(r.longitude, r.latitude, "prediction");
      setDate(r.issue_date);
      OceanEvidence.close(false);
    };
    node(parent, "p", record.request.method_version + " · " + evaluation.method_version +
      " · 输入 " + record.input_sha256 + " · 结果 " + result_id).className = "result-identity";
  }

  const card = document.createElement("section");
  card.className = "card";
  card.id = "activityPrediction";
  card.innerHTML = '<h3>活动持续性基线</h3><p class="result-note">合成开发小例 · 历史签发 · 表观捕捞活动</p>' +
    '<details id="activityPredictionControls"><summary>本人提交与历史</summary>' +
    '<label class="monthly-select">本人服务令牌<input id="activityPredictionToken" type="password" autocomplete="off" spellcheck="false"></label>' +
    '<label class="monthly-select">签发日（12:00 UTC）<select id="activityPredictionIssue"><option>2024-08-05</option><option>2024-08-06</option></select></label>' +
    '<label class="monthly-select">开发样例<select id="activityPredictionMode"><option value="known">可手算持续性</option><option value="models">基线与模型比较</option></select></label>' +
    '<p id="activityPredictionConditions"></p><div class="monthly-actions">' +
    '<button id="activityPredictionSample">选用登记圆</button><button id="activityPredictionDraft">采用工作台条件</button>' +
    '<button id="activityPredictionPrepare">核对条件</button><button id="activityPredictionSubmit">明确提交持续性预测</button>' +
    '<button id="activityPredictionFind">读取原意图</button><button id="activityPredictionRetry" hidden>按原意图重试</button>' +
    '<button id="activityPredictionHistory">读取我的预测历史</button>' +
    '<button id="activityPredictionReadiness">核对真实预测资料</button></div>' +
    '<div id="activityPredictionInventory"></div><div id="predictionIssuancePanel"></div>' +
    '<div id="activityPredictionEntries" class="case-candidates"></div></details>' +
    '<p id="activityPredictionStatus" role="status"></p>' +
    '<p id="activityPredictionSummary" class="result-brief"></p><p id="activityPredictionStale" class="result-stale"></p>' +
    '<div class="monthly-actions"><button id="activityPredictionDetails">预测与评分详情</button>' +
    '<button id="activityPredictionLock">锁定预测</button></div>';
  $("pane-future").prepend(card);

  const evidence = document.createElement("section");
  evidence.id = "activityPredictionEvidence";
  const token = $("activityPredictionToken"), issue = $("activityPredictionIssue");
  const status = $("activityPredictionStatus"), details = $("activityPredictionDetails");
  const actions = Object.fromEntries(["Prepare", "Submit", "Find", "Retry", "History"].map(key => [key, $("activityPrediction" + key)]));
  const entries = $("activityPredictionEntries");
  const issuance = OceanPredictionIssuance.mount($("predictionIssuancePanel"), {perform, node, status});
  const decisionStudy = new URLSearchParams(location.search).get("view") === "research"
    ? OceanDecisionStudy.mount($("activityPredictionControls"), {perform, node, status}) : null;
  let workbenchDraft = null, geometrySource = "applied";
  let prepared = null, displayed = null, evidenceRecord = null, active = null, session = null, pending = null, retry = null;
  const registered = {longitude: 124.6, latitude: 30.2, radius_km: 20};
  const storageKey = from => "ocean/known-persistence/intent/" + from.base;
  const applied = () => ({longitude: state.lon, latitude: state.lat, radius_km: state.range});
  const draft = () => {
    const geometry = geometrySource === "workbench" ? workbenchDraft : geometrySource === "registered" ? registered : applied();
    return geometry && {...geometry, issue_date: issue.value, sample_id: $("activityPredictionMode").value === "models" ? comparisonSample : sample};
  };
  const sameDraft = (a, b) => Boolean(a && b && draftKeys.every(key => a[key] === b[key]));
  const stale = record => record && !sameDraft(record.request, draft()) ? "条件已改变，保留原条件，待更新。" : "";
  const available = () => {
    const from = source();
    return from.kind === "server" && new URL(from.base, location.href).origin === location.origin && navigator.onLine;
  };
  function savedIntent() {
    if (pending) return pending;
    try {
      const raw = sessionStorage.getItem(storageKey(source()));
      if (identifier.test(raw)) return {intent_id: raw};
      const saved = JSON.parse(raw);
      if (!identifier.test(saved?.intent_id)) return null;
      if (validRequest(saved.request) && saved.input_sha256 === saved.request.input_version) return saved;
      return {intent_id: saved.intent_id};
    } catch {return null;}
  }

  function remember(body) {
    try {sessionStorage.setItem(storageKey(source()), JSON.stringify(body));} catch {}
  }
  function sync() {
    actions.Submit.textContent = $("activityPredictionMode").value === "models" ? "提交合成模型比较" : "明确提交持续性预测";
    const usable = available() && Boolean(token.value);
    const current = draft();
    const original = savedIntent();
    $("activityPredictionConditions").textContent = current ? "待核对 " + describe(current) + " · 第 1、2、3 日" :
      "工作台草稿没有有效固定点或公里范围。可修改草稿或明确选择登记圆。";
    actions.Prepare.disabled = !usable || Boolean(active) || !current;
    actions.Submit.disabled = !usable || Boolean(active) || !prepared || !sameDraft(prepared.request, current) ||
      Boolean(original?.request);
    actions.Find.disabled = !usable || Boolean(active) || !original;
    actions.Retry.hidden = !retry;
    actions.Retry.disabled = !usable || Boolean(active) || !retry;
    actions.History.disabled = !usable || Boolean(active);
    $("activityPredictionReadiness").disabled = !usable || Boolean(active);
    issuance.sync(usable && !active);
    decisionStudy?.sync(usable && !active);
    for (const button of entries.querySelectorAll("button")) button.disabled = !usable || Boolean(active);
    details.disabled = !evidenceRecord;
    details.textContent = evidenceRecord?.state === "failed" ? "所选失败记录详情" : "预测与评分详情";
    $("activityPredictionLock").disabled = !token.value && !displayed;
    $("activityPredictionStale").textContent = stale(displayed) ? "条件已改变，保留原预测，待更新。" : "";
    OceanEvidence.sync();
  }

  OceanEvidence.register("activity-persistence", {button: details, content: evidence, view: () => evidenceRecord && ({
    title: evidenceRecord.state === "failed" ? "活动持续性预测失败详情" : "活动持续性预测与评分",
    identity: evidenceRecord.result?.result_id ?? evidenceRecord.record_id,
    stale: stale(evidenceRecord),
  })});

  function clear(keepToken = false) {
    active?.abort();
    active = null;
    session = null;
    prepared = null;
    displayed = null;
    evidenceRecord = null;
    pending = null;
    retry = null;
    entries.replaceChildren();
    $("activityPredictionInventory").replaceChildren();
    issuance.clear();
    decisionStudy?.clear();
    evidence.replaceChildren();
    delete evidence.dataset.runId;
    if (details.getAttribute("aria-expanded") === "true") OceanEvidence.close(false);
    $("activityPredictionSummary").textContent = "";
    if (!keepToken) token.value = "";
    const embedded = new URLSearchParams(location.search).get("embedded") === "user";
    status.textContent = available() ? (embedded ? "" : "使用本人令牌核对或读取已保存的预测。") :
      (embedded && location.protocol === "file:" ? "本地文件可预览样例条件。读取个人记录需打开本机服务。" : "当前来源不能读取本人预测。");
    sync();
  }

  function change() {
    if (prepared || active?.checking) status.textContent = "条件已改变，请重新核对。";
    prepared = null;
    if (active?.checking) {
      active.abort();
      active = null;
    }
    sync();
  }

  async function request(path, method, body, signal, from) {
    const options = {method, redirect:"error", headers:{Authorization:"Bearer " + token.value,"Content-Type":"application/json"},
      ...(body ? {body:JSON.stringify(body)} : {})};
    if (path.startsWith("/business-studies") || path === "/august-window-audit")
      return OceanDecisionStudy.read(from.base + api + path, options, signal);
    return json(from.base + api + path, signal, options);
  }

  async function perform(message, work, checking = false, timeoutMs = 10000) {
    if (active || !available() || !token.value) return;
    const from = source(), controller = new AbortController();
    controller.checking = checking;
    active = controller;
    session = from;
    const current = () => active === controller && sameSource(from, source());
    status.textContent = message;
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    sync();
    try {
      await work((path, method = "GET", body) => request(path, method, body, controller.signal, from), current);
    } catch (error) {
      if (!current()) return;
      if (["http_401", "http_403"].includes(error.message)) {
        clear();
        status.textContent = "本人认证失败，私有显示已清除。";
      } else {
        const known = {http_409: "原条件或输入身份已改变，请重新核对。", http_422: "当前签发日或固定圆无已登记小例。",
          http_404: "没有可核实的原记录，可保留原意图稍后读取。", http_503: "本人预测服务不可用或正在执行另一项任务。"};
        status.textContent = error.studyDetail || (known[error.message] ?? "服务结果暂不可核实。保留上次核实的结果，可读取原意图。");
      }
    } finally {
      clearTimeout(timer);
      if (active === controller) {active = null; sync();}
    }
  }

  function selectEvidence(record) {
    if (evidenceRecord?.record_id !== record.record_id && details.getAttribute("aria-expanded") === "true") {
      OceanEvidence.close(false);
    }
    evidenceRecord = record;
    render(evidence, record);
  }

  function show(record, expected, explicitRead = false) {
    check(record, expected);
    if (record.state === "failed" && displayed?.state === "completed") {
      if (explicitRead) selectEvidence(record);
      status.textContent = explicitRead ? "已读取所选失败记录。摘要保留上次成功的预测。" :
        "本次计算失败，已保存失败记录。继续显示上次成功的预测。";
      sync();
      return;
    }
    displayed = record;
    selectEvidence(record);
    const result = record.result;
    $("activityPredictionSummary").textContent = result ?
      result.prediction.issued_at + " 签发 · 第 1/2/3 日 H/E " +
      result.prediction.days.map(row => row.intensity).join(" / ") + " h/(km²·d)" : "所选任务失败，无可读预测。";
    status.textContent = result ? "已读取冻结预测。" : "已读取失败记录。";
    sync();
  }

  function renderReview(panel, review) {
    panel.replaceChildren();
    node(panel, "h4", review.issue + " · 真实事后回测准入核查");
    for (const gate of review.gates) {
      node(panel, "p", gate.stage + "（#" + gate.ticket + "）· " + gate.missing.join(" "));
    }
    for (const field of review.sst_vintages) {
      node(panel,"p","海温滞后 " + field.lag_days + " 日 · 观测 " + field.observed_from + " 至 " +
        field.observed_until + " · 原件生成 " + field.created + " · " +
        (field.at_issue === "created_after_issue" ? "签发时尚未生成" : "首次公开时刻待核"));
    }
    const states = {blind:"只核目录，目标保持盲态", missing_support:"有效面积时间待核", outside_activity_audit:"超出八月逐格核验范围"};
    for (const row of review.targets) {
      node(panel,"p","提前 " + row.lead + " 日 · " + row.date + " · " + states[row.status] +
        (row.reported_hours == null ? "" : " · 记录小时 " + row.reported_hours.toFixed(4)) +
        (row.record_bounds ? " · 格内位置未知时的归档范围 " + row.record_bounds.join("–") + " h" : "") +
        " · 真实 MAE " + (row.mae ?? "—"));
    }
  }

  $("activityPredictionReadiness").onclick = () => void perform("读取固定版本与候选签发日。", async (read, current) => {
    const data = await read("/prediction-readiness");
    if (!current()) return;
    if (data.scope !== "blind_feasibility" || data.real_scoring_enabled !== false) throw Error("contract");
    const panel = $("activityPredictionInventory");
    panel.replaceChildren();
    node(panel, "h4", "东海真实资料");
    node(panel, "p", "八月原档 " + data.archive_days + "/31 天，冻结圆共同有效覆盖 " + data.common_days + "/31 天。逐格接收范围、有效面积时间和 UTC 日界待核。");
    node(panel, "p", "活动固定版发布于 " + data.fixed_vintages.activity + "，锋面固定版发布于 " + data.fixed_vintages.front + "。采用这些输入时仅可作事后回测。");
    node(panel, "p", "已核几何：" + data.geometries.map(g => g.center.join("°, ") + "° / " + g.radius_km + " km").join("；"));
    node(panel, "h4", "P08 公开依据");
    for (const item of data.public_evidence.sources) {
      const line = node(panel, "p", item.scope + " ");
      const link = node(line, "a", item.name);
      link.href = item.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
    }
    const coast = node(panel, "p", data.shoreline.version + " · 全分辨率海岸线与固定圆相交的陆地多边形 " +
      data.shoreline.land_polygons_intersecting + " 个，静态海域 " + data.shoreline.ocean_km2 +
      " km²。八月各日仍缺 AIS 有效接收时长。");
    const coastLink = node(coast, "a", "海岸线发布说明");
    coastLink.href = "https://www.soest.hawaii.edu/wessel/gshhg/";
    coastLink.target = "_blank";
    coastLink.rel = "noopener noreferrer";
    const circle = node(panel, "details");
    circle.id = "activityCircleEvidence";
    node(circle, "summary", "东经 124°、北纬 30°，20 km 圆 · 八月逐日活动");
    node(circle, "p", "GFW v3 · CC BY-NC 4.0。按 0.01° 格与圆相交的面积比例分配记录小时。圆内几何面积 " + data.activity_circle.geometric_area_km2 + " km²。有行格面积仅表示空间位置，接收时长与有效海域面积时间待核。");
    for (const day of data.activity_circle.days) {
      node(circle, "p", day.date + " · 记录小时 " + (day.reported_hours?.toFixed(4) ?? "缺记录") +
        " · 按格内位置分配的可能范围 " + day.record_bounds.join("–") + " h" +
        " · 有记录格 " + day.observed_cells + "（其中零值 " + day.zero_record_cells + "）· 缺行格 " + day.absent_cells +
        " · 有行格圆内面积 " + day.record_footprint_km2 + " km²（其中零记录 " + day.zero_record_footprint_km2 + " km²）" +
        " · 超自然日容量的在场／捕捞分组 " + day.boundary_check.presence_above_capacity + "／" + day.boundary_check.fishing_above_capacity +
        (day.water_mask ? " · NOAA 0.05° 水域格 " + (day.water_mask.cells.water ?? 0) + " 个，圆内 " +
          (day.water_mask.area_km2.water ?? 0) + " km²；AIS 接收时长待核" : ""));
    }
    for (const candidate of data.candidates) {
      const section = node(panel, "details");
      node(section, "summary", candidate.start + " 至 " + candidate.end + " · " + candidate.days.length + " 个签发日");
      for (const day of candidate.days) {
        const targets = day.targets.map(t => t.date + (t.listed ? " 已列档" : " 无目录依据")).join("，");
        node(section, "p", day.issue + " · 三个目标日 " + targets + "。同日海温生成 " + day.sst_created +
          "，前一日海温生成 " + day.prior_sst_created + "。首次对外发布待核。");
      }
    }
    const select = node(panel, "select");
    const design = data.public_evidence.prospective_design;
    node(panel, "h4", "新候选 · 本机预登记草案");
    node(panel, "p", design.first_issue + " 至 " + design.last_issue + " 每日 12:00 UTC 签发。最近三日输入 " +
      design.first_lag_input + " 至 " + design.last_lag_input + "，目标 " + design.first_target + " 至 " + design.last_target + "。");
    node(panel, "p", design.isolation);
    node(panel, "p", design.first_reveal);
    node(panel, "p", design.availability);
    const proposal = data.register.windows.find(w => w.role === "proposed_calendar_only");
    node(panel, "p", "备选签发日 " + proposal.first_issue + " 至 " + proposal.last_issue +
      "，两个原档目录均列有输入至目标的 17 天。研究组接触与共享事件待确认。");
    select.setAttribute("aria-label", "真实资料签发日");
    for (const day of [...data.activity_circle.days.map(d=>d.date), ...data.candidates.flatMap(c=>c.days.map(d=>d.issue.slice(0,10)))]) {
      node(select, "option", day).value = day;
    }
    const button = node(panel, "button", "核对该日三个提前量");
    const issueReview = node(panel, "div");
    select.onchange = () => {issueReview.replaceChildren();};
    button.onclick = () => void perform("核对选定签发日的活动支持。", async (load, selected) => {
      const day = select.value;
      const review = await load("/prediction-readiness/" + day);
      if (!selected() || day !== select.value) return;
      if (review.issue !== day || review.eligible !== false) throw Error("contract");
      renderReview(issueReview, review);
      const save = node(issueReview, "button", "保存到本人准入核查历史");
      save.onclick = () => void perform("保存本次核查。", async (sendReview, stillCurrent) => {
        const saved = await sendReview("/prediction-reviews", "POST", {issue:day, input_version:review.review_id});
        if (stillCurrent() && select.value === day && saved.result.review.review_id === review.review_id) {
          status.textContent = "已保存 " + day + " 的准入核查，可从本人历史重开。";
        }
      });
      status.textContent = "已核对 " + day + "，可评分目标 0 个。";
    });
    status.textContent = "候选保持盲态。训练与验证分区、研究组接触登记和独立观测标签待核，真实评分尚未开放。";
  });

  actions.Prepare.onclick = () => {
    const chosen = draft();
    if (!chosen) return;
    const expected = {...chosen, leads: days};
    prepared = null;
    void perform("核对登记条件，不执行预测。", async (read, current) => {
      const data = await read("/prediction-options", "POST", expected);
      if (!current() || !sameDraft(chosen, draft())) return;
      if (data?.schema_version !== "ocean-owner-prediction-options/v1" || !validRequest(data.request) ||
          !sameDraft(chosen, data.request) || data.input_sha256 !== data.request.input_version ||
          data.research_ready !== false) throw Error("contract");
      prepared = {request: data.request, input_sha256: data.input_sha256};
      status.textContent = "已核对 " + data.issued_at + " · 登记合成圆。";
    }, true);
  };
  function confirmed(record, expected, explicitRead = false) {
    check(record, expected);
    remember({intent_id: record.intent_id});
    pending = null;
    retry = null;
    prepared = null;
    show(record, expected, explicitRead);
  }

  function send(body) {
    pending = body;
    retry = null;
    remember(body);
    void perform("已发送原意图，等待服务确认。", async (read, current) => {
      try {
        const record = await read("", "POST", body);
        if (current()) confirmed(record, body);
      } catch (error) {
        const rejected = error.message === "http_422" ||
          (error.message === "http_409" && error.cause?.get("X-Ocean-Submission-State") === "rejected");
        if (current() && rejected) {
          remember({intent_id: body.intent_id});
          pending = null;
          retry = null;
          prepared = null;
        }
        throw error;
      }
    });
  }

  actions.Submit.onclick = () => {
    if (actions.Submit.disabled) return;
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    const intent_id = Array.from(bytes, byte => byte.toString(16).padStart(2, "0")).join("");
    send({...prepared, intent_id});
  };
  actions.Retry.onclick = () => {if (!actions.Retry.disabled) send(retry);};
  const query = "?purpose=" + purpose;
  actions.Find.onclick = () => {
    const original = savedIntent();
    if (!original) return;
    retry = null;
    void perform("读取原意图，不重复计算。", async (read, current) => {
      try {
        const record = await read("/intents/" + original.intent_id + query);
        if (current()) confirmed(record, original, true);
      } catch (error) {
        if (!current() || error.message !== "http_404" || !original.request) throw error;
        retry = original;
        status.textContent = "服务尚无原记录。可以明确按原意图重试 " + describe(original.request) + "。";
      }
    });
  };
  actions.History.onclick = () => void perform("读取本人历史。", async (read, current) => {
    const data = await read(query);
    if (!current()) return;
    if (data?.schema_version !== "ocean-owner-synthetic-history/v1" || !Array.isArray(data.runs) ||
        data.runs.length > 64 || data.runs.some(row => !identifier.test(row.id) || !hash.test(row.record_id) ||
          !identifier.test(row.intent_id) || !validRequest(row.request) || !["completed", "failed"].includes(row.state))) throw Error("contract");
    const historyRows = document.createDocumentFragment();
    for (const item of data.runs) {
      const button = node(historyRows, "button", describe(item.request) + (item.state === "completed" ? " · 已完成" : " · 失败"));
      button.dataset.runId = item.id;
      button.onclick = () => void perform("读取所选历史。", async (load, selected) => {
        const record = await load("/" + item.id + query);
        if (selected()) show(record, item, true);
      });
    }
    const reviews = await read("/prediction-reviews");
    if (!current()) return;
    for (const item of reviews.runs) {
      const button = node(historyRows, "button", item.request.issue + " · 真实事后回测准入核查");
      button.onclick = () => void perform("重开已保存的准入核查。", async (load, selected) => {
        const saved = await load("/prediction-reviews/" + item.id);
        if (selected() && saved.record_id === item.record_id) {
          renderReview($("activityPredictionInventory"), saved.result.review);
          status.textContent = "已重开 " + item.request.issue + " 的原始核查记录。";
        }
      });
    }
    const issuedCount = await issuance.addHistory(historyRows, read, current);
    if (!current()) return;
    entries.replaceChildren(historyRows);
    status.textContent = "本人历史含 " + data.runs.length + " 条样例预测、" + issuedCount + " 条先签发预测和 " + reviews.runs.length + " 条准入核查。";
  });

  $("activityPredictionSample").onclick = () => {geometrySource = "registered"; change();};
  $("activityPredictionDraft").onclick = () => {geometrySource = "workbench"; change();};
  issue.onchange = change;
  $("activityPredictionMode").onchange = change;
  token.oninput = () => clear(true);
  $("activityPredictionLock").onclick = () => clear();
  $("ownerRunLock").addEventListener("click", () => clear());
  window.addEventListener("ocean-month-draft", event => {
    const value = event.detail;
    workbenchDraft = value?.longitude == null ? null :
      {longitude: value.longitude, latitude: value.latitude, radius_km: value.radius_km};
    if (geometrySource === "workbench") change();
  });
  window.addEventListener("ocean-applied-context", () => {if (geometrySource === "applied") change();});
  window.addEventListener("ocean-load-state", () => {
    if (session && !sameSource(session, source()) || !available() && token.value) clear();
    else sync();
  });
  window.addEventListener("offline", () => clear());
  window.addEventListener("online", sync);
  window.OceanOwnerPrediction = {purpose, validRequest, describe, render};
  clear();
})();
