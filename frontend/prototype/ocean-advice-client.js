/* The legacy prediction tab and the v2 pages read the same validated daily contract. */
window.OceanDailyAdvice = async function ({base, day, lon, lat, radius, rehearsal = false, signal}) {
  const params = new URLSearchParams({lon, lat, radius_km: radius});
  if (rehearsal) params.set("rehearsal", "true");
  const response = await fetch(base + "/fishing-advice/" + encodeURIComponent(day) + "?" + params,
    {signal, cache: "no-store", credentials: "omit"});
  if (!response.ok) throw Error("Daily advice unavailable: " + response.status);
  const data = await response.json();
  if (data.date !== day || data.area?.center?.[0] !== lon || data.area.center[1] !== lat ||
      data.area.radius_km !== radius || !data.evidence_id || !data.status || !data.verdict || !data.reason ||
      (rehearsal && data.evidence?.scope !== "isolated_software_test")) {
    throw Error("Daily advice does not match the requested scope");
  }
  return data;
};
