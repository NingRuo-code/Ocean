  function ring(stage) {
    const publicChart = new URLSearchParams(location.search).get("embedded") === "map";
    if (!publicChart && !scope && ![50, 100].includes(state.range)) return false;
    const radii = publicChart ? [...new Set([...CHART_RADII, state.range])] : [state.range];
    const rad = Math.PI / 180, phi = state.lat * rad;
    const group = el("g", {"pointer-events": "none"}, stage);
    for (const km of radii) {
      const delta = km / 6371;
      const points = Array.from({length: 97}, (_, i) => {
        const angle = i * Math.PI / 48;
        const lat = Math.asin(Math.sin(phi) * Math.cos(delta) + Math.cos(phi) * Math.sin(delta) * Math.cos(angle));
        const dlon = Math.atan2(Math.sin(angle) * Math.sin(delta) * Math.cos(phi), Math.cos(delta) - Math.sin(phi) * Math.sin(lat));
        return [state.lon + dlon / rad, lat / rad];
      });
      if (globeMode() && !points.every(p => OFMap.visible(...p, _view))) continue;
      const active = km === state.range;
      el("path", {d: pathOf(points), fill: "none", stroke: active ? "#61ddd3" : "#a5dcd8",
        "stroke-width": active ? 2 : 1, "stroke-opacity": active ? 1 : .7,
        "stroke-dasharray": active ? "none" : "5 4", "vector-effect": "non-scaling-stroke",
        "data-radius-km": km, "data-selected": String(active)}, group);
      if (publicChart && !globeMode()) {
        const [x,y] = xy(...points[0]);
        el("text", {x, y: y-2, "text-anchor": "middle", "font-size": active ? 10 : 9,
          fill: active ? "#97fff5" : "#e1f8f6", stroke: "#193331", "stroke-width": 2,
          "paint-order": "stroke", "data-radius-label": km}, group).textContent = km + " km";
      }
    }
    return true;
  }
