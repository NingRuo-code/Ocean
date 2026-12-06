function renderReplayWeek(days, rows, failed, selected) {
  const fronts = [];
  for (const [id, title] of [["weekEffort", "努力量"], ["weekFront", "锋面强度"]]) {
    const host = document.getElementById(id);
    // Update in place so a keyboard or pointer selection retains focus.
    days.forEach((day, index) => {
      const row = rows[index];
      const front = row?.retrospective_front;
      const stats = front?.statistics;
      let label = failed.has(day) ? "读取失败" : "读取中";
      let detail = label;
      if (row && id === "weekEffort") {
        const hours = row.evidence?.reported_hours;
        if (Number.isFinite(hours)) label = hours.toLocaleString("zh-CN", {minimumFractionDigits:2, maximumFractionDigits:2});
        else if (row.status === "unknown") label = "覆盖未知";
        else label = row.verdict || "无资料";
        detail = [row.verdict, row.reason].filter(Boolean).join(" · ");
      } else if (row) {
        if (front?.status === "available" && Number.isFinite(stats?.mean)) {
          label = stats.mean.toFixed(3);
          detail = label + " °C/100 km · 有效格心 " + stats.valid_pixel_count + "/" + stats.pixel_count;
          fronts.push({day, value: stats.mean});
        } else {
          label = ({missing_day:"缺档", restricted:"未开放", outside_scope:"范围外", no_valid_pixels:"无有效格心"})[front?.status] || "无资料";
          detail = label;
        }
      }
      let button = host.children[index];
      if (!button) {
        button = document.createElement("button");
        button.type = "button";
        host.append(button);
      }
      button.dataset.day = day;
      button.setAttribute("aria-pressed", String(day === selected));
      button.textContent = label;
      button.title = day + " · " + title + " · " + detail;
      button.setAttribute("aria-label", button.title);
    });
  }
  fronts.sort((a,b) => a.value - b.value);
  let description = "锋面有读数 " + fronts.length + "/7 天";
  if (fronts.length > 1 && fronts[0].value !== fronts.at(-1).value)
    description += " · 最高 " + fronts.at(-1).day.slice(5) + " · 最低 " + fronts[0].day.slice(5);
  document.getElementById("frontWeekSummary").textContent = description;
}
