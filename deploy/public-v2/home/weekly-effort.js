  function renderHomeEffort(days, isolated) {
    const container = $("homeDays");
    const formatter = new Intl.NumberFormat("zh-CN", {minimumFractionDigits: 2, maximumFractionDigits: 2});
    const statuses = {
      unknown: "无记录", no_grid_center: "无格心", outside_scope: "范围外",
      fixed_circle_only: "未开放", date_unavailable: "未开放"
    };
    const maximum = Math.max(0, ...days.map(day => data.get(day)?.evidence?.reported_hours ?? 0));
    $("homeWeekTitle").textContent = isolated ? "七日回放 · 隔离演练" : "七日努力量";
    $("homeWeekUnit").hidden = isolated;

    if (container.firstElementChild?.dataset.day !== days[0]) {
      container.replaceChildren(...days.map(day => {
        const button = node("button", null, "effort-day");
        button.type = "button";
        button.dataset.day = day;
        const plot = node("span", null, "effort-track");
        plot.setAttribute("aria-hidden", "true");
        plot.append(node("i"));
        button.append(node("span", null, "effort-reading"), plot,
          node("time", Number(day.slice(5, 7)) + "/" + Number(day.slice(8)), "effort-date"));
        button.lastChild.dateTime = day;
        return button;
      }));
    }
    for (const button of container.children) {
      const day = button.dataset.day;
      const record = data.get(day);
      const hours = record?.evidence?.reported_hours;
      const measured = !isolated && Number.isFinite(hours);
      const estimated = !isolated && record?.status === "estimate_only" && Number.isFinite(record.evidence.estimated_hours);
      let label = record?.verdict ?? (failures.has(day) ? "读取失败" : "读取中");
      if (measured) label = formatter.format(hours);
      else if (estimated) label = "估 " + formatter.format(record.evidence.estimated_hours);
      else if (!isolated && record) label = statuses[record.status] ?? label;
      button.firstChild.textContent = label;
      button.dataset.state = measured ? (hours === 0 ? "zero" : "measured") : "unmeasured";
      button.style.setProperty("--effort-size", (measured && maximum > 0 ? hours / maximum * 100 : 0) + "%");
      if (day === scope.day) button.setAttribute("aria-current", "date");
      else button.removeAttribute("aria-current");
      const detail = record?.verdict ?? label;
      const description = [day, weekday(day), detail, record?.reason].filter(Boolean).join(" · ");
      button.title = description;
      button.setAttribute("aria-label", description + "，查看当天回放");
    }
  }

  function dayButtons() {
    const days = week();
    const container = $("days");
    if (container.firstElementChild?.dataset.day !== days[0]) {
      container.replaceChildren(...days.map(day => {
        const button = node("button", null, "dbtn");
        button.dataset.day = day;
        button.setAttribute("role", "radio");
        const shape = node("i");
        shape.setAttribute("aria-hidden", "true");
        button.append(node("span", weekday(day), "wk"), node("span", day.slice(8), "dd"), shape);
        return button;
      }));
    }
    for (const button of container.children) {
      const day = button.dataset.day, record = data.get(day);
      const value = record?.verdict || (failures.has(day) ? "暂时无法查询" : "读取中…");
      button.querySelector("i").className = "glyph " + glyph(record);
      button.setAttribute("aria-checked", String(day === scope.day));
      button.tabIndex = day === scope.day || (!days.includes(scope.day) && day === days[0]) ? 0 : -1;
      button.setAttribute("aria-label", day + " " + weekday(day) + " " + value);
    }
  }
