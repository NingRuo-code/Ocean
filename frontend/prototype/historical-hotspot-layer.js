/* Project the quantized archive through the existing map and point-probe geometry. */
(() => {
  if (new URLSearchParams(location.search).get("embedded") !== "map") return;
  let field, values, raster;
  const colors = Array.from({length:256}, (_, byte) => {
    const score = byte / 255;
    const [a,b,t] = score < .5
      ? [[39,86,115],[69,183,174],score*2]
      : [[69,183,174],[255,206,89],score*2-1];
    return a.map((v,k) => Math.round(v+(b[k]-v)*t));
  });
  function cell(lon,lat) {
    const {lon0,lat0,dlon,dlat,nx,ny} = field.grid;
    if (lon<lon0 || lat<lat0 || lon>=lon0+nx*dlon || lat>=lat0+ny*dlat) return null;
    const col=Math.floor((lon-lon0)/dlon), row=Math.floor((lat-lat0)/dlat);
    return {col,row,byte:values[row*nx+col]};
  }
  function image(width,height,sample) {
    const canvas=document.createElement("canvas");
    canvas.width=width; canvas.height=height;
    const ctx=canvas.getContext("2d"), pixels=ctx.createImageData(width,height);
    for(let y=0;y<height;y++) for(let x=0;x<width;x++){
      const b=sample(x,y);
      if(b==null)continue;
      const i=4*(y*width+x);
      pixels.data.set(colors[b],i);
      pixels.data[i+3]=255;
    }
    ctx.putImageData(pixels,0,0);
    return canvas.toDataURL();
  }
  window.OceanHotspotLayer = {
    set(next) {
      field=next; values=null; raster=null;
      if(!field)return;
      values=Uint8Array.from(atob(field.encoded), c=>c.charCodeAt(0));
      const {nx,ny}=field.grid;
      raster=image(nx,ny,(x,y)=>values[(ny-1-y)*nx+x]);
    },
    draw(stage,day,globe) {
      if(!field || field.source_date!==day)return false;
      const {lon0,lat0,nx,ny,dlon,dlat}=field.grid;
      let href=raster, [x,y]=xy(lon0,lat0+ny*dlat);
      const [east,south]=xy(lon0+nx*dlon,lat0);
      let width=east-x, height=south-y;
      if(globe){
        const box=currentView();
        x=box.x;y=box.y;width=box.w;height=box.h;
        const w=320,h=Math.max(1,Math.min(480,Math.round(w*height/width)));
        href=image(w,h,(i,j)=>{
          const g=geoOfXY(x+(i+.5)*width/w,y+(j+.5)*height/h);
          return g && cell(...g)?.byte;
        });
      }
      el("image",{id:"historicalHotspotRaster","data-day":day,href,x,y,width,height,
        preserveAspectRatio:"none",style:"image-rendering:pixelated;pointer-events:none",opacity:.82},stage);
      return true;
    },
    sameCell(lon,lat,nextLon,nextLat) {
      const a=cell(lon,lat), b=cell(nextLon,nextLat);
      return a && b && a.row===b.row && a.col===b.col;
    },
    probe(day,lon,lat) {
      if(!field || field.source_date!==day)return "";
      const c=cell(lon,lat), g=field.grid;
      const title="<b>历史捕捞活动热点 · "+day+"</b><br>";
      if(!c)return title+"位置在网格范围外";
      return title+ (g.lon0+(c.col+.5)*g.dlon).toFixed(3)+"°E、"+
        (g.lat0+(c.row+.5)*g.dlat).toFixed(3)+"°N<br>活动分数 "+
        (c.byte/255).toFixed(5)+"（字节 "+c.byte+"）";
    }
  };
})();
