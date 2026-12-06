/* Display the already-public regional records across the map, independently of query circles. */
const OceanEffortMap = (() => {
  const cache=new Map(), pending=new Map(), failed=new Map();
  const contains=(outer,inner)=>outer[0]<=inner[0] && outer[1]<=inner[1] && outer[2]>=inner[2] && outer[3]>=inner[3];
  function visibleQuery(){
    if(globeMode())return [118,18,150,45];
    const b=OFMap.visibleBounds(_view,mapAspect());if(!b)return null;
    const q=[Math.max(118,Math.floor(b.lonMin/2)*2),Math.max(18,Math.floor(b.latMin/2)*2),
      Math.min(150,Math.ceil(b.lonMax/2)*2),Math.min(45,Math.ceil(b.latMax/2)*2)];
    return q[0]<q[2] && q[1]<q[3]?q:null;
  }
  function load(day,bounds) {
    if(!bounds)return;
    const key=day+'/'+bounds.join(',');
    if((cache.get(day) && contains(cache.get(day).bbox,bounds)) || pending.has(key) || (failed.get(key)||0)>Date.now())return;
    // Keep just the newest view request; late responses must not replace the current tile.
    for(const controller of pending.values())controller.abort();pending.clear();
    const controller=new AbortController();pending.set(key,controller);
    fetch('/api/classroom/dates/'+day+'/effort-map?bbox='+bounds.join(','),{cache:'no-store',signal:controller.signal})
      .then(r=>{if(!r.ok)throw Error('Effort map HTTP '+r.status);return r.json();})
      .then(data=>{
        if(controller.signal.aborted)return;
        if(data.day!==day || data.unit!=='fishing_hours' || !contains(data.bbox,bounds))throw Error('Effort map identity differs');
        data.lookup=new Map(data.cells.map(c=>[c.cell,c]));
        cache.set(day,data);while(cache.size>3)cache.delete(cache.keys().next().value);
        if(state.date===day)requestChartDraw();
      }).catch(error=>{if(error.name!=='AbortError')failed.set(key,Date.now()+5000);})
      .finally(()=>{if(pending.get(key)===controller)pending.delete(key);});
  }
  function draw(host,day) {
    if(!state.layers.ground)return;
    const query=visibleQuery();load(day,query);const data=cache.get(day);if(!data || !query)return;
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
    const id=Math.floor((lat-18)*4)*128+Math.floor((lon-118)*4);
    const cell=cache.get(state.date)?.lookup.get(id);
    return cell?cell.hours.toFixed(2)+' 船·小时（0.25° 格）':null;
  }
  return {draw,at};
})();
window.OceanEffortMap=OceanEffortMap;
