(() => {
  const catalog = window.OceanClassroomDates;
  if (location.protocol === "file:" || catalog?.query_api !== "ocean-classroom-query/v1") return;
  let service;
  async function read(path,signal) {
    const response = await fetch(path,{signal,cache:"no-store"});
    if (!response.ok) throw Error(response.status===404 ? "当前版本没有此日期或格点。" : "查询服务暂时无法读取，请重试。");
    return response.json();
  }
  async function request(day,path,signal) {
    const entry=catalog.days[day];
    if (!entry) throw Error("此日期尚未开放。");
    if (!service) service=read("/api/classroom/dates").catch(error=>{service=null;throw error;});
    const [server,value]=await Promise.all([service,read("/api/classroom/dates/"+day+path,signal)]);
    if (server.query_api!==catalog.query_api || value.release_id!==server.release_id || value.stage!==catalog.stage ||
        value.day!==day || server.days[day]?.products?.prediction.sha256!==entry.products.prediction.sha256) {
      throw Error("页面和查询数据版本不同，请刷新后重试。");
    }
    return value;
  }
  window.OceanClassroomQuery={
    async circle({day,lon,lat,radius},signal) {
      const query=new URLSearchParams({lon,lat,radius_km:radius});
      const result=await request(day,"/recommendation?"+query,signal);
      if (result.center.lon!==lon || result.center.lat!==lat || result.radius_km!==radius ||
          result.prediction_sha256!==catalog.days[day].products.prediction.sha256 ||
          !["ok","no_candidate"].includes(result.status) || Boolean(result.recommendation)!==(result.status==="ok"))
        throw Error("查询返回的海域或预测版本不符。");
      return result;
    },
    async cell(day,id,signal) {
      const result=await request(day,"/cells/"+id,signal);
      if (result.cell!==id || result.lon!==118.125+(id%128)/4 || result.lat!==18.125+Math.floor(id/128)/4 ||
          result.unit!=="fishing_hours" || result.prediction_sha256!==catalog.days[day].products.prediction.sha256 ||
          result.history?.length!==7 || result.input_observations?.length!==3 ||
          (result.estimated_hours!=null && !["spatial","temporal","arcgis"].includes(result.estimate_method)))
        throw Error("查询返回的格点与所选位置不符。");
      return result;
    }
  };
})();
