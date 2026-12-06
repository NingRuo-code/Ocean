/* Display the already-public regional records across the map, independently of query circles. */
const OceanEffortMap = (() => {
  const cache=new Map(), pending=new Set(), failed=new Set();
  function load(day) {
    if(cache.has(day) || pending.has(day) || failed.has(day))return;
    pending.add(day);
    fetch('/api/classroom/dates/'+day+'/effort-map',{cache:'no-store'})
      .then(r=>{if(!r.ok)throw Error('Effort map HTTP '+r.status);return r.json();})
      .then(data=>{
        if(data.day!==day || data.unit!=='fishing_hours')throw Error('Effort map identity differs');
        cache.set(day,data);while(cache.size>3)cache.delete(cache.keys().next().value);
        if(state.date===day)requestChartDraw();
      }).catch(()=>failed.add(day)).finally(()=>pending.delete(day));
  }
  function draw(host,day) {
    if(!state.layers.ground)return;
    load(day);const data=cache.get(day);if(!data)return;
    const g=el('g',{'data-effort-map-date':day,'data-resolution-deg':.25},host);
    const bounds=globeMode()?null:OFMap.visibleBounds(_view,mapAspect());
    const pixel=currentView().w/Math.max(1,$('mapSvg').clientWidth);
    for(const cell of data.cells){
      const {lon,lat,hours}=cell;
      if(bounds && (lon<bounds.lonMin || lon>bounds.lonMax || lat<bounds.latMin || lat>bounds.latMax))continue;
      if(globeMode() && !OFMap.visible(lon,lat,_view))continue;
      const [x,y]=xy(lon,lat);
      const radius=(hours===0?3.5:4+Math.min(4,Math.log1p(hours)))*pixel;
      const dot=el('circle',{cx:x,cy:y,r:radius,fill:hours===0?'none':'#ddc5ff',
        stroke:hours===0?'#f3e9ff':'#38234f','stroke-width':hours===0?1.3:1.5,
        'vector-effect':'non-scaling-stroke','data-effort-hours':hours,'data-effort-cell':cell.cell},g);
      el('title',{},dot).textContent=day+' · '+lon+'°E '+lat+'°N · '+hours.toFixed(2)+' 船·小时';
    }
  }
  function at(lon,lat){
    const cell=cache.get(state.date)?.cells.find(c=>Math.abs(c.lon-lon)<=.125 && Math.abs(c.lat-lat)<=.125);
    return cell?cell.hours.toFixed(2)+' 船·小时（0.25° 格）':null;
  }
  return {draw,at};
})();
window.OceanEffortMap=OceanEffortMap;
