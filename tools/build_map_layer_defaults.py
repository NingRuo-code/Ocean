"""Set public map overlays off initially, preserving all published data and APIs."""
import argparse,hashlib,json,re
from pathlib import Path
from zipfile import ZipFile,ZIP_DEFLATED

def sha(b):return hashlib.sha256(b).hexdigest()
def build(parent,output):
 with ZipFile(parent) as z:parts={n:z.read(n) for n in z.namelist()}
 original=parts.copy();previous=parts['release.json'];m=json.loads(previous);web='frontend/prototype/'
 for n,h in m['files'].items():
  if sha(parts[n])!=h:raise ValueError('Parent digest mismatch: '+n)
 code=parts[web+'prototype-fishing.js'].decode();old='layers: { sst: true, band: true, front: true, coldwarm: true, nodata: true, ground: false, fishing: false }'
 assert code.count(old)==1
 parts[web+'prototype-fishing.js']=code.replace(old,old.replace('band: true','band: false').replace('front: true','front: false').replace('coldwarm: true','coldwarm: false')).encode()
 embedded=parts[web+'prototype-embedded-view.js'].decode();old='if (view==="map") state.layers.ground=true;';assert embedded.count(old)==1
 parts[web+'prototype-embedded-view.js']=embedded.replace(old,'if (view==="map") Object.assign(state.layers,{ground:false,front:false,band:false,coldwarm:false});').encode()
 workbench=parts[web+'prototype-workbench.js'].decode();old='sst: pane !== "clim", band: true, front: true, coldwarm: true';assert workbench.count(old)==1
 parts[web+'prototype-workbench.js']=workbench.replace(old,old.replace('band: true','band: false').replace('front: true','front: false').replace('coldwarm: true','coldwarm: false')).encode()
 frame=parts[web+'prototype-fishing.html'].decode()
 frame=re.sub(r'prototype-fishing\.js\?v=[a-f0-9]+','prototype-fishing.js?v='+sha(parts[web+'prototype-fishing.js'])[:16],frame)
 frame=re.sub(r'prototype-embedded-view\.js(?:\?v=[a-f0-9]+)?','prototype-embedded-view.js?v='+sha(parts[web+'prototype-embedded-view.js'])[:16],frame)
 frame=re.sub(r'prototype-workbench\.js(?:\?v=[a-f0-9]+)?','prototype-workbench.js?v='+sha(parts[web+'prototype-workbench.js'])[:16],frame)
 parts[web+'prototype-fishing.html']=frame.encode()
 shell=parts[web+'prototype-shell.js'].decode();shell=re.sub(r'embedded=map&v=[a-f0-9]+','embedded=map&v='+sha(parts[web+'prototype-fishing.html'])[:16],shell);parts[web+'prototype-shell.js']=shell.encode()
 html=parts[web+'index.html'].decode()
 for layer in ['fronts','acts']:
  old=f'data-layer="{layer}" aria-pressed="true"';assert html.count(old)==1;html=html.replace(old,f'data-layer="{layer}" aria-pressed="false"')
 html=re.sub(r'prototype-shell\.js\?v=[a-f0-9]+','prototype-shell.js?v='+sha(parts[web+'prototype-shell.js'])[:16],html);parts[web+'index.html']=html.encode()
 changed=[n for n,b in parts.items() if b!=original[n]]
 assert len(changed)==6 and all(n.startswith(web) for n in changed)
 for n in changed:m['files'][n]=sha(parts[n])
 m.update(parent_release_id='sha256:'+sha(previous),parent_package_sha256=sha(parent.read_bytes()))
 parts['release.json']=json.dumps(m,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
 with ZipFile(output,'x',ZIP_DEFLATED) as z:
  for n,b in parts.items():z.writestr(n,b)
 return {'release_id':sha(parts['release.json']),'changed':changed,'data_and_backend_unchanged':True}
if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('parent',type=Path);p.add_argument('output',type=Path);a=p.parse_args();print(json.dumps(build(a.parent,a.output),indent=2))
