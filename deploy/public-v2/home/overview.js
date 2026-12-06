  async function loadHomePick(selection, request) {
    const label = $("homePickLabel"), cell = $("homePickCell");
    const open = $("homeOpenRegion"), edit = $("homeChangeScope"), retry = $("homeRetry");
    label.textContent = "正在读取推荐…";
    cell.textContent = "";
    open.hidden = false;
    edit.hidden = retry.hidden = true;
    try {
      const signal = AbortSignal.any([request.signal, AbortSignal.timeout(12000)]);
      const {row, unavailable} = await OceanPublicRegion.recommendation(selection, signal);
      if (request !== activeRequest || view !== "home") return;
      if (row?.recommendation) {
        label.textContent = "当前推荐";
        cell.textContent = row.recommendation.cell + " 格";
      } else if (unavailable === "date") {
        label.textContent = "该日期尚未开放区域推荐";
      } else {
        label.textContent = unavailable === "area" ? "该海域尚未开放区域推荐" : "当前选区暂无推荐格";
        open.hidden = true;
        edit.hidden = false;
      }
    } catch {
      if (request !== activeRequest || view !== "home") return;
      label.textContent = "推荐资料暂时无法读取";
      open.hidden = true;
      retry.hidden = false;
    }
  }
