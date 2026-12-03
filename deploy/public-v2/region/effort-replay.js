/* The normal replay and chart share the published effort scope and units. */
window.OceanEffortReplay = (() => {
  async function read({base = "/api", day, lon, lat, radius, signal}) {
    const query = new URLSearchParams({lon, lat, radius_km: radius});
    const response = await fetch(base + "/effort-replay/" + encodeURIComponent(day) + "?" + query,
      {signal, cache: "no-store", credentials: "omit"});
    if (!response.ok) throw Error("Effort summary HTTP " + response.status);
    const row = await response.json();
    if (row.date !== day || row.area?.center?.[0] !== lon || row.area.center[1] !== lat ||
        row.area.radius_km !== radius || row.evidence?.unit !== "fishing_hours" || !row.evidence_id) {
      throw Error("Effort summary scope mismatch");
    }
    return row;
  }

  let current;
  function mapResult(state, retry = false) {
    const scope = {day: state.date, lon: state.lon, lat: state.lat, radius: state.range};
    const key = JSON.stringify(scope);
    if (current?.key === key && !(retry && current.error)) return current;
    current?.request.abort();
    const request = new AbortController();
    const result = {key, request, label: "正在读取选区努力量"};
    current = result;
    const timeout = setTimeout(() => request.abort(), 12000);
    read({...scope, signal: request.signal}).then(row => {
      result.row = row;
      result.label = row.evidence.reported_hours != null ? "圈内归档 " + row.verdict : row.verdict;
    }).catch(() => {
      result.error = true;
      result.label = "选区努力量读取失败";
    }).finally(() => {
      clearTimeout(timeout);
      if (result === current) window.dispatchEvent(new Event("ocean-load-state"));
    });
    return result;
  }
  function showWeek(rows, failed) {
    const measured = rows.filter(r => r?.evidence?.reported_hours != null);
    const tally = document.getElementById("tally");
    tally.replaceChildren();
    for (const [label, value] of [
      ["已读日期", rows.filter(Boolean).length + "/7"],
      ["有归档小时", measured.length + "/7"],
      ["有正值", measured.filter(r => r.evidence.reported_hours > 0).length + " 天"],
      ["记录为零", measured.filter(r => r.evidence.reported_hours === 0).length + " 天"],
    ]) {
      const item = document.createElement("div"), n = document.createElement("b"), title = document.createElement("span");
      n.textContent = value; title.textContent = label; item.append(n, title); tally.append(item);
    }
    document.getElementById("tallyNote").textContent = failed ? "部分日期读取失败，可重新查询。" : "按当前选区的逐日归档统计，覆盖未知的日期单列。";
  }
  const bounds = document.querySelector('meta[name="ocean-effort-period"]')?.content.split(",") || [];
  function dateBounds(input, enabled) {
    input.min = enabled && bounds.length ? bounds[0] : "";
    input.max = enabled && bounds.length ? bounds[1] : "";
  }
  function week(day) {
    const ms = 86400000;
    const selected = Date.parse(day + "T00:00:00Z");
    const anchor = Date.UTC(2024, 7, 22);
    let start = anchor + 7 * ms * Math.floor((selected - anchor) / (7 * ms));
    if (bounds.length && day >= bounds[0] && day <= bounds[1]) {
      const first = Date.parse(bounds[0]+"T00:00:00Z");
      const last = Date.parse(bounds[1]+"T00:00:00Z");
      start = Math.max(first, Math.min(start, last - 6 * ms));
    }
    return Array.from({length:7}, (_,i) => new Date(start + i * ms).toISOString().slice(0,10));
  }
  return {read, mapResult, showWeek, week, dateBounds};
})();
