/* The consumer result and the protected research controls share the original prediction tab. */
(() => {
  const pane = document.getElementById("pane-future");
  const initial = new URLSearchParams(location.search);
  if (initial.get("view") !== "research") {
    const researchControls = document.createElement("div");
    researchControls.hidden = true;
    researchControls.append(...pane.childNodes);
    pane.append(researchControls, document.getElementById("dailyPredictionTemplate").content.cloneNode(true));

    const input = document.getElementById("adviceDate");
    const demoDate = document.getElementById("adviceDemoDate");
    const badge = document.getElementById("adviceDemoBadge");
    const verdict = document.getElementById("adviceVerdict");
    const reason = document.getElementById("adviceReason");
    const retry = document.getElementById("adviceRetry");
    const front = document.getElementById("adviceFront");
    const frontValue = document.getElementById("adviceFrontValue");
    const frontSource = document.getElementById("adviceFrontSource");

    function displayFront(data) {
      frontValue.textContent = "";
      frontSource.textContent = "";
      front.hidden = !data || data.status === "outside_scope";
      if (front.hidden) return;
      const row = data.statistics;
      if (data.status === "available" && Number.isFinite(row?.mean)) {
        frontValue.textContent = "均值 " + row.mean.toFixed(3) + " °C/100 km · 有效格心 " +
          row.valid_pixel_count + "/" + row.pixel_count;
      } else {
        frontValue.textContent = ({
          missing_day: "本批次缺少当日日档。",
          restricted: "当前无权查看锋面资料。",
          no_valid_pixels: "本日档没有有效格心。"
        })[data.status] || "锋面资料暂不可读取。";
      }
      if (data.source_version) frontSource.textContent = "事后环境特征 · Zenodo 20356239 " +
        data.source_version + "（" + data.source_publication_date + "）· 合成日界待核";
    }
    const demoArea = document.getElementById("adviceDemoArea");
    const realButton = document.getElementById("adviceRealMode");
    const demoButton = document.getElementById("adviceDemoMode");
    const demo = window.OceanAdviceDemo;
    const days = Object.keys(demo?.inputs || {}).sort();
    for (const day of days) demoDate.add(new Option(day, day));
    const demonstrationLink = initial.get("advice") === "demo";
    let demonstration = demonstrationLink, mapReady = false, dayEdited = false, areaEdited = false;
    let target = initial.get("day") || (demonstration ? days[0] : state.date) || "";
    let mapDate = state.date, previousKey, request, integrity;

    function showDates() {
      if (input.value !== target) input.value = target;
      if (demoDate.options[0]?.dataset.extra) demoDate.options[0].remove();
      if (!days.includes(target) && target) {
        const other = new Option(target, target);
        other.dataset.extra = "true";
        demoDate.add(other, 0);
      }
      demoDate.value = target;
      realButton.setAttribute("aria-pressed", String(!demonstration));
      demoButton.setAttribute("aria-pressed", String(demonstration));
      realButton.textContent = "真实资料";
      badge.hidden = !demonstration;
      badge.textContent = "演示结果 · 合成数据";
      document.getElementById("adviceDateLabel").htmlFor = demonstration ? demoDate.id : input.id;
      input.hidden = demonstration;
      demoDate.hidden = !demonstration;
    }

    function applyArea(lon, lat, radius) {
      if (state.lon === lon && state.lat === lat && state.range === radius) return;
      state.range = radius;
      setOrigin(lon, lat, "input");
    }

    function rememberScope(lon, lat, radius) {
      const url = new URL(location.href);
      url.searchParams.delete("evidence_id");
      url.searchParams.set("advice", demonstration ? "demo" : "real");
      if (target) url.searchParams.set("day", target);
      else url.searchParams.delete("day");
      url.searchParams.set("lon", lon);
      url.searchParams.set("lat", lat);
      url.searchParams.set("radius_km", radius);
      url.hash = "prediction";
      if (url.href !== location.href && location.protocol !== "file:") history.replaceState(history.state, "", url);
      url.searchParams.set("view", "research");
      document.getElementById("adviceEvidenceLink").href = url.href;
    }

    function result(title, message) {
      verdict.textContent = title;
      reason.textContent = message;
    }

    async function update() {
      if (state.tab !== "future" || !mapReady) return;
      if (state.date !== mapDate) {
        target = mapDate = state.date;
        showDates();
      }
      const day = target;
      const {lon, lat, range} = state;
      const mode = OFData.serverMode();
      const key = JSON.stringify([demonstration, day, lon, lat, range, mode.base, mode.userMode]);
      if (key === previousKey) return;
      previousKey = key;
      request?.abort();
      displayFront(null);
      realButton.textContent = "真实资料";
      badge.hidden = !demonstration;
      badge.textContent = "演示结果 · 合成数据";
      const controller = new AbortController();
      request = controller;
      rememberScope(lon, lat, range);
      retry.hidden = demoArea.hidden = true;
      document.getElementById("adviceLocation").textContent = fmtCoord(lon, lat) + " · 半径 " + range + " 公里";
      if (demonstration) {
        result("正在读取演示…", "");
        try {
          if (!window.OceanAdviceModel) throw Error("缺少演示计算模块 fishing-advice-model.js。");
          integrity ??= window.OceanAdviceModel.verify(demo);
          await integrity;
          if (request !== controller) return;
          const area = demo.geometry;
          if (lon !== area.longitude || lat !== area.latitude || range !== area.radius_km) {
            demoArea.hidden = false;
            result("暂无演示结果", "模型只覆盖东经 124°、北纬 30° 周边 20 公里。");
          } else if (!Object.hasOwn(demo.inputs, day)) {
            result("暂无演示结果", "请选择有合成样本的日期（8 月 27–29 日）。");
          } else {
            const advice = window.OceanAdviceModel.describe(window.OceanAdviceModel.predict(demo, demo.inputs[day]));
            result(advice.verdict, advice.reason);
          }
        } catch (error) {
          if (request === controller) result("演示资料未就绪", error.message);
        }
        return;
      }
      if (!day || !input.value || !input.validity.valid) {
        result("请选择日期", "");
        return;
      }
      if (!mode.base || mode.userMode === "offline") {
        result("暂时无法查询", "当前处于离线模式。");
        return;
      }
      result("正在查询…", "");
      const timeout = setTimeout(() => controller.abort(), 12000);
      try {
        const data = await OceanDailyAdvice({base:mode.base, day, lon, lat, radius:range, signal:controller.signal});
        if (request !== controller) return;
        const link = document.getElementById("adviceEvidenceLink");
        const evidenceUrl = new URL(link.href);
        evidenceUrl.searchParams.set("evidence_id", data.evidence_id);
        link.href = evidenceUrl.href;
        if (data.evidence?.historical_replay) {
          const isolated = data.evidence.scope === "isolated_software_test";
          realButton.textContent = isolated ? "审核测试" : "真实资料";
          badge.textContent = isolated ? "隔离测试 · 作业规则回放" : "真实资料 · 历史回放";
          badge.hidden = false;
        } else if ((data.evidence?.scope === "isolated_software_test" && data.status === "reviewed_recommendation") ||
            data.evidence?.publication_lookup?.scope === "isolated_software_test") {
          realButton.textContent = "审核测试";
          badge.textContent = "隔离测试 · 作业规则回放";
          badge.hidden = false;
        }
        displayFront(data.retrospective_front);
        result(data.verdict, data.reason);
      } catch {
        if (request !== controller) return;
        result("暂时无法查询", "渔场资料暂时无法读取。");
        retry.hidden = false;
      } finally {
        clearTimeout(timeout);
      }
    }

    function chooseDay(event) {
      target = event.target.value;
      dayEdited = true;
      showDates();
      update();
    }
    function setMode(useDemo) {
      demonstration = useDemo;
      showDates();
      update();
    }
    input.addEventListener("change", chooseDay);
    input.addEventListener("input", chooseDay);
    demoDate.addEventListener("change", chooseDay);
    realButton.onclick = () => setMode(false);
    demoButton.onclick = () => setMode(true);
    demoArea.onclick = () => applyArea(demo.geometry.longitude, demo.geometry.latitude, demo.geometry.radius_km);
    retry.onclick = () => { previousKey = null; update(); };
    window.addEventListener("ocean-applied-context", update);
    window.addEventListener("ocean-result-tab", () => {
      if (state.tab === "future") update();
      else {
        request?.abort();
        request = null;
        previousKey = null;
        if (location.hash === "#prediction" && location.protocol !== "file:") {
          const url = new URL(location.href);
          for (const key of ["advice", "day", "lon", "lat", "radius_km"]) url.searchParams.delete(key);
          url.hash = "";
          history.replaceState(history.state, "", url);
        }
      }
    });
    showDates();
    const startup = new AbortController();
    const markAreaEdit = event => {
      if (event.target.closest("#map, #locateBtn, #rangeSeg")) areaEdited = true;
    };
    document.addEventListener("click", markAreaEdit, {capture: true, signal: startup.signal});
    // Restore the workbench's saved filters before applying an explicit prediction URL.
    // A bare demo link selects its registered circle; a refreshed link retains the selected area.
    Promise.resolve(window.OceanMapReady).catch(() => {}).then(() => {
      startup.abort();
      if (location.hash === "#prediction" && !areaEdited) {
        const params = ["lon", "lat", "radius_km"];
        if (params.every(k => initial.get(k)?.trim())) {
          const [lon, lat, radius] = params.map(k => Number(initial.get(k)));
          if (Number.isFinite(lon) && Math.abs(lon) <= 180 && Number.isFinite(lat) && Math.abs(lat) <= 90 &&
              [10, 20, 30].includes(radius)) applyArea(lon, lat, radius);
        } else if (demonstrationLink && demonstration && !params.some(k => initial.has(k))) applyArea(124, 30, 20);
      }
      mapDate = state.date;
      if (!dayEdited && !initial.has("day") && !demonstrationLink) target = state.date;
      showDates();
      mapReady = true;
      update();
    });
  }
  if (location.hash === "#prediction") {
    if (document.getElementById("resultPanel").hidden) document.getElementById("resultToggle").click();
    pane.ownerDocument.querySelector('#tabs [data-pane="future"]').click();
  }
})();
