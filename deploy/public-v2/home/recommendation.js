  async function recommendation(selection, signal) {
    const {day, lon, lat, radius} = selection;
    if (!catalog) {
      const next = await read("/api/classroom/dates", signal);
      signal.throwIfAborted();
      catalog = next;
    }
    if (selection.rehearsal || !catalog.days.includes(day)) return {unavailable: "date"};
    if (!inArea(lon, lat)) return {unavailable: "area"};
    const params = new URLSearchParams({lon, lat, radius_km: radius});
    const row = await read("/api/classroom/dates/" + day + "/recommendation?" + params, signal);
    signal.throwIfAborted();
    if (row.release_id !== catalog.release_id) {
      catalog = null;
      throw Error("版本已更新");
    }
    return {row};
  }
