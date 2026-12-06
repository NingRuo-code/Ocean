/* One-degree display overview; precise local source patches take precedence. */
const OceanGlobalFronts = (() => {
  const index = __GLOBAL_FRONT_INDEX__;
  const cache = new Map(), pending = new Map(), failed = new Map();
  function load(day) {
    if (cache.has(day) || pending.has(day) || (failed.get(day)||0)>Date.now() || !index[day]) return;
    for(const [old,script] of pending)if(old!==day){script.remove();pending.delete(old);}
    const script=document.createElement('script');pending.set(day,script);
    // The hash pins the source bundle while browser caching reuses a single day.
    script.src='/api/front-overview/'+day+'.js?v='+index[day];
    script.onload=()=>{if(pending.get(day)===script)pending.delete(day);script.remove();};
    script.onerror=()=>{if(pending.get(day)===script)pending.delete(day);failed.set(day,Date.now()+5000);script.remove();};
    document.head.append(script);
  }
  function receive(day,data) {
    if(!pending.has(day))return;
    pending.delete(day);
    if(data.date!==day || data.grid?.nx!==360 || data.grid?.ny!==180) return;
    data.grid={...data.grid,lon0:-180,lat0:-90};
    cache.set(day,data);
    while(cache.size>3)cache.delete(cache.keys().next().value);
    if(state.date===day)requestChartDraw();
  }
  function draw(host,day) {
    if(!state.layers.front && !state.layers.coldwarm && !state.layers.band)return;
    load(day);const data=cache.get(day);if(!data)return;
    const precise=globeMode()?[]:OFData.patches(day).filter(p=>p.front && p.resolutionDeg<=.1);
    // Do not paint overview cells over the locally published native patch.
    const outside=(row,col)=>!precise.some(p=>{
      const g=p.grid,x=-179.5+col,y=-89.5+row;
      return x+.5>g.lon0-g.dlon/2 && x-.5<g.lon0+(g.nx-.5)*g.dlon &&
        y+.5>g.lat0-g.dlat/2 && y-.5<g.lat0+(g.ny-.5)*g.dlat;
    });
    function clip(runs){
      if(!precise.length)return runs;
      const out=[];
      for(const [row,start,len] of runs){let open=-1;
        for(let col=start;col<=start+len;col++){
          const yes=col<start+len && outside(row,col);
          if(yes && open<0)open=col;
          if(!yes && open>=0){out.push([row,open,col-open]);open=-1;}
        }
      }return out;
    }
    const front={...data,cold_side_rle:clip(data.cold_side_rle),warm_side_rle:clip(data.warm_side_rle),front_band_rle:clip(data.front_band_rle)};
    const layer=el('g',{'data-global-front-overview':day,'data-resolution-deg':'1'},host);
    drawFrontPatch(layer,{front,grid:data.grid,overview:true},null);
  }
  return {receive,draw};
})();
window.OceanGlobalFronts=OceanGlobalFronts;
