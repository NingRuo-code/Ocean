// Carry only public chart settings when navigating between the two archive pages.
window.OceanChartNavigation = {
  recentScope() {
    try { return JSON.parse(localStorage.getItem("ocean-classroom-scope")); }
    catch { return null; }
  },
  rememberScope({day, lon, lat, radius}) {
    try { localStorage.setItem("ocean-classroom-scope", JSON.stringify({day, lon, lat, radius})); }
    catch { /* Navigation remains available without persistent storage. */ }
  },
  recommendation(item, origin, point, km, hours) {
    const rad = Math.PI / 180;
    const delta = (point.lon - origin.lon) * rad;
    const lat = point.lat * rad, from = origin.lat * rad;
    const bearing = Math.atan2(Math.sin(delta) * Math.cos(lat),
      Math.cos(from) * Math.sin(lat) - Math.sin(from) * Math.cos(lat) * Math.cos(delta));
    const direction = ["北","东北","东","东南","南","西南","西","西北"][(Math.round(bearing / (Math.PI / 4)) + 8) % 8];
    const title = document.createElement("strong");
    title.textContent = "推荐格 " + (point.cell ?? point.id);
    item.replaceChildren(title);
    const relativePosition = km === 0 ? "就在选点" : "选点" + direction + "方 " + km.toFixed(1) + " 公里";
    const amount = Number.isFinite(hours) ? "预计作业量 " + hours.toFixed(1) + " 船·小时" : "预计作业量暂无数据";
    const detail = document.createElement("li");
    detail.textContent = [title.textContent, relativePosition, amount].join(" · ");
    return detail;
  },
  bindFocus(button, frame, day, id) {
    if(!button)return;
    const available=id!=null && typeof frame.contentWindow?.OceanEmbedded?.focusRegional==="function";
    button.hidden = !available;
    button.onclick = !available ? null : () => {
      if(frame.contentWindow?.OceanEmbedded?.focusRegional?.(day,id))
        frame.scrollIntoView({block:"nearest",behavior:"instant"});
    };
  },
  attach(query, engine, metric) {
    if (metric === "hours" || metric === "prob") query.set("region_layer", metric);
    const camera = engine?.camera();
    if (camera) query.set("camera", JSON.stringify(camera));
  },
  readCamera(query) {
    try {
      const camera = JSON.parse(query.get("camera"));
      if (!camera || ![camera.zoom, camera.center_lon, camera.center_lat].every(Number.isFinite) ||
          camera.zoom <= 0 || camera.zoom > 10000 || Math.abs(camera.center_lon) > 180 ||
          Math.abs(camera.center_lat) > 90) return null;
      return {...camera, layers:Object.fromEntries(Object.entries(camera.layers || {}).filter(
        ([key, value]) => /^[a-z]+$/.test(key) && typeof value === "boolean"))};
    } catch { return null; }
  },
  area({lon,lat,radius}) {
    if (radius===50 && lon===124 && lat===30) return "main";
    if (radius===50 && lon===119.125 && lat===24.875) return "comparison";
    return "q:"+lon+","+lat+","+radius;
  }
};
