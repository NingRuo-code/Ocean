"""Show existing approved effort cells outside the selection circle; preserve all datasets."""
import argparse
import hashlib
import json
import re
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

ROOT=Path(__file__).resolve().parents[1];WEB='frontend/prototype/'
def sha(data):return hashlib.sha256(data).hexdigest()
def build(parent,output):
    with ZipFile(parent) as z:parts={n:z.read(n) for n in z.namelist()}
    previous=parts['release.json'];m=json.loads(previous)
    for n,pin in m['files'].items():
        if sha(parts[n])!=pin:raise ValueError('Parent digest mismatch: '+n)
    name=WEB+'prototype-fishing.js';code=parts[name].decode()
    old='''      if (state.layers.ground && hours!=null)
        el("circle",{cx:x,cy:y,r:3,fill:hours===0?"none":"#cfbfed",stroke:"#e1d7ee","data-effort-hours":hours},g);'''
    if code.count(old)!=1:raise ValueError('Unexpected old effort rendering')
    code=code.replace(old,'')
    code=code.replace('    if (!rows || lon<118 || lon>=150 || lat<18 || lat>=45) return null;',
                      '    if (!rows || lon<118 || lon>=150 || lat<18 || lat>=45) return null;')
    anchor='    return cell && (cell.observed_hours==null?"无记录，覆盖未知":cell.observed_hours.toFixed(2)+" 船·小时（0.25° 格）");'
    if code.count(anchor)!=1:raise ValueError('Unexpected effort probe')
    code=code.replace(anchor,'    return OceanEffortMap.at(lon,lat) || (cell && (cell.observed_hours==null?"无记录，覆盖未知":cell.observed_hours.toFixed(2)+" 船·小时（0.25° 格）"));')
    anchor='  drawLand(stage);'
    if code.count(anchor)!=1:raise ValueError('Unexpected foreground order')
    code=code.replace(anchor,'  OceanEffortMap.draw(stage,iso);\n'+anchor)
    # Keep coastlines on top; points remain visible in water without replacing the basemap.
    code=(ROOT/'deploy/public-v2/shared-chart/effort-map.js').read_text(encoding='utf8')+'\n'+code
    changed={name:code.encode(),'backend/app/classroom_queries.py':(ROOT/'backend/app/classroom_queries.py').read_bytes()}
    frame=parts[WEB+'prototype-fishing.html'].decode();frame=re.sub(r'prototype-fishing\.js\?v=[a-f0-9]+','prototype-fishing.js?v='+sha(changed[name])[:16],frame);changed[WEB+'prototype-fishing.html']=frame.encode()
    shell=parts[WEB+'prototype-shell.js'].decode();shell=re.sub(r'embedded=map&v=[a-f0-9]+','embedded=map&v='+sha(frame.encode())[:16],shell);changed[WEB+'prototype-shell.js']=shell.encode()
    html=parts[WEB+'index.html'].decode();html=re.sub(r'prototype-shell\.js\?v=[a-f0-9]+','prototype-shell.js?v='+sha(shell.encode())[:16],html)
    html=html.replace('<h3>图层</h3>','<h3>图层</h3><p class="small">活动点大小表示作业时长，空心为零。<br>活动记录覆盖 118–150°E、18–45°N。</p>');changed[WEB+'index.html']=html.encode()
    for n,data in changed.items():parts[n]=data;m['files'][n]=sha(data)
    m.update(parent_release_id='sha256:'+sha(previous),parent_package_sha256=sha(parent.read_bytes()))
    parts['release.json']=json.dumps(m,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
    with ZipFile(output,'x',ZIP_DEFLATED) as z:
        for n,data in parts.items():z.writestr(n,data)
    return 'sha256:'+sha(parts['release.json'])
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('parent',type=Path);p.add_argument('output',type=Path);a=p.parse_args();print(build(a.parent,a.output))
