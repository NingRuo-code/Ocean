"""Upgrade display loading while preserving all published source bytes."""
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
        if sha(parts[n])!=pin:raise ValueError('Parent mismatch '+n)
    code=parts[WEB+'prototype-fishing.js'].decode()
    old='const OceanEffortMap = (() => {';start=code.index(old);end=code.index('window.OceanEffortMap=OceanEffortMap;',start)+len('window.OceanEffortMap=OceanEffortMap;')
    code=code[:start]+(ROOT/'deploy/public-v2/shared-chart/effort-map.js').read_text(encoding='utf8')+code[end:]
    start=code.index('const OceanGlobalFronts = (() => {');end=code.index('window.OceanGlobalFronts=OceanGlobalFronts;',start)+len('window.OceanGlobalFronts=OceanGlobalFronts;')
    index=re.search(r'  const index = (\{[^\n]+\});',code[start:end]).group(1)
    front=(ROOT/'deploy/public-v2/shared-chart/global-fronts.js').read_text(encoding='utf8').replace('__GLOBAL_FRONT_INDEX__',index)
    code=code[:start]+front+code[end:]
    changed={WEB+'prototype-fishing.js':code.encode(),
             'backend/app/classroom_queries.py':(ROOT/'backend/app/classroom_queries.py').read_bytes(),
             'backend/app/front_overview.py':(ROOT/'backend/app/front_overview.py').read_bytes()}
    server=parts['server.py'].decode();anchor='app.mount("/", legacy_server.app)'
    if server.count(anchor)!=1:raise ValueError('Unexpected public server')
    server=server.replace(anchor,'from app.front_overview import create_router as overview_router\napp.include_router(overview_router(legacy_server.ROOT,legacy_server.manifest,identity["release_id"]))\n'+anchor)
    changed['server.py']=server.encode()
    frame=parts[WEB+'prototype-fishing.html'].decode();frame=re.sub(r'prototype-fishing\.js\?v=[a-f0-9]+','prototype-fishing.js?v='+sha(code.encode())[:16],frame);changed[WEB+'prototype-fishing.html']=frame.encode()
    shell=parts[WEB+'prototype-shell.js'].decode();shell=re.sub(r'embedded=map&v=[a-f0-9]+','embedded=map&v='+sha(frame.encode())[:16],shell);changed[WEB+'prototype-shell.js']=shell.encode()
    html=parts[WEB+'index.html'].decode();html=re.sub(r'prototype-shell\.js\?v=[a-f0-9]+','prototype-shell.js?v='+sha(shell.encode())[:16],html);changed[WEB+'index.html']=html.encode()
    for n,data in changed.items():parts[n]=data;m['files'][n]=sha(data)
    m.update(parent_release_id='sha256:'+sha(previous),parent_package_sha256=sha(parent.read_bytes()))
    parts['release.json']=json.dumps(m,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
    with ZipFile(output,'x',ZIP_DEFLATED) as z:
        for n,data in parts.items():z.writestr(n,data)
    return 'sha256:'+sha(parts['release.json'])
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('parent',type=Path);p.add_argument('output',type=Path);a=p.parse_args();print(build(a.parent,a.output))
