/* Read the three registered archive days from the active service. */
(function () {
  const {source, sameSource, json} = OceanPublicRead;
  // Evidence initialization moves the original history cards into its detail panel.
  document.getElementById("pane-clim").prepend(document.getElementById("demoEffortCard"));
  const button = document.getElementById("readEffortSummary");
  const status = document.getElementById("effortSummaryStatus");
  const rows = document.getElementById("effortSummaryRows");
  const table = document.getElementById("effortSummaryTable");
  let activeSource = null;
  let request = null;

  function reset() {
    request?.abort();
    request = null;
    activeSource = null;
    rows.replaceChildren();
    table.hidden = true;
    status.textContent = "";
    button.disabled = false;
  }

  button.addEventListener("click", async () => {
    reset();
    const from = source();
    if (from.kind !== "server") {
      status.textContent = "请连接演示服务后读取。";
      return;
    }
    const controller = new AbortController();
    request = controller;
    activeSource = from;
    button.disabled = true;
    status.textContent = "正在读取三日汇总…";
    try {
      const summary = await json(from.base + "/query/demo-effort", controller.signal);
      if (request !== controller || !sameSource(from, source())) return;
      if (summary.schema !== "ocean-effort-demo/v1" || summary.daily?.length !== 3) {
        throw new Error("contract");
      }
      const entries = document.createDocumentFragment();
      for (const day of summary.daily) {
        const row = document.createElement("tr");
        for (const value of [day.date, day.reported_hours, day.reported_zero_cells, day.unreported_cells]) {
          const cell = document.createElement("td");
          cell.textContent = value;
          row.append(cell);
        }
        entries.append(row);
      }
      rows.replaceChildren(entries);
      table.hidden = false;
      status.textContent = "三日合计 " + summary.reported_hours_total + " 小时。";
    } catch (error) {
      if (request !== controller || !sameSource(from, source())) return;
      status.textContent = error.message === "http_404" ? "此服务未发布这组三日汇总。" : "读取失败，请重试。";
    } finally {
      if (request === controller) button.disabled = false;
    }
  });
  window.addEventListener("ocean-load-state", () => {
    if (activeSource && !sameSource(activeSource, source())) reset();
  });
  window.addEventListener("offline", reset);
})();
