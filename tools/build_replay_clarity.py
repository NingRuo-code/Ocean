"""Apply concise replay labels to a verified installed release without altering data."""
import argparse
import hashlib
import json
import re
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
WEB = 'frontend/prototype/'
def sha(raw): return hashlib.sha256(raw).hexdigest()

def build(parent, output, global_fronts=None):
    with ZipFile(parent) as z:
        parts = {n:z.read(n) for n in z.namelist()}
    previous = parts['release.json']; manifest = json.loads(previous)
    for name, pin in manifest['files'].items():
        if sha(parts[name]) != pin: raise ValueError('Input differs: '+name)
    html = parts[WEB+'index.html'].decode()
    html = html.replace('归档捕捞努力量', '捕捞作业时长').replace('事后锋面强度', '海温变化强度')
    shell = parts[WEB+'prototype-shell.js'].decode()
    shell, a = re.subn(r'\$\("vReason"\)\.textContent=record\?\.reason \|\| \(failed\?[^\n]+',
                      '$("vReason").textContent=replayEffortNote(record,failed);', shell)
    shell, b = re.subn(r'\$\("frontNote"\)\.textContent="有效格点 "[^\n]+',
                      '$("frontNote").textContent=replayFrontNote(front);', shell)
    if (a,b) != (1,1): raise ValueError('Unexpected replay implementation')
    shell = shell.replace('无记录，覆盖未知', '当天该范围暂无记录')
    anchor='if(b.dataset.layer==="fronts" && map().layers().band!==map().layers().front)map().toggle("band");'
    if shell.count(anchor)!=1: raise ValueError('Unexpected front layer control')
    shell=shell.replace(anchor,anchor+'\n      if(b.dataset.layer==="fronts" && map().layers().coldwarm!==map().layers().front)map().toggle("coldwarm");')
    helper = (ROOT/'deploy/public-v2/replay/clear-metrics.js').read_text(encoding='utf8')
    payload = (helper+'\n'+shell).encode()
    old = sha(parts[WEB+'prototype-shell.js'])
    html = re.sub(r'prototype-shell\.js\?v='+old[:12]+r'[a-f0-9]*',
                  'prototype-shell.js?v='+sha(payload)[:16], html)
    changed = {WEB+'index.html':html.encode(), WEB+'prototype-shell.js':payload}
    if global_fronts:
        index=json.loads((global_fronts/'index.json').read_text(encoding='utf8'))
        if len(index)!=366:raise ValueError('Expected complete global front calendar')
        front_js=(ROOT/'deploy/public-v2/shared-chart/global-fronts.js').read_text(encoding='utf8').replace('__GLOBAL_FRONT_INDEX__',json.dumps(index,separators=(',',':')))
        old_map=parts[WEB+'prototype-fishing.js']; map_js=old_map.decode()
        anchor='  if(!skipData)regionChartOverlay.background(stage);'
        if map_js.count(anchor)!=1:raise ValueError('Unexpected map drawing order')
        map_js=front_js+'\n'+map_js.replace(anchor,anchor+'\n  if(!skipData)OceanGlobalFronts.draw(stage,iso);')
        changed[WEB+'prototype-fishing.js']=map_js.encode()
        map_html=parts[WEB+'prototype-fishing.html'].decode()
        map_html=re.sub(r'prototype-fishing\.js\?v=[a-f0-9]+','prototype-fishing.js?v='+sha(changed[WEB+'prototype-fishing.js'])[:16],map_html)
        changed[WEB+'prototype-fishing.html']=map_html.encode()
        linked_shell=re.sub(r'embedded=map&v=[a-f0-9]+','embedded=map&v='+sha(changed[WEB+'prototype-fishing.html'])[:16],changed[WEB+'prototype-shell.js'].decode())
        changed[WEB+'prototype-shell.js']=linked_shell.encode()
        html=re.sub(r'prototype-shell\.js\?v=[a-f0-9]+','prototype-shell.js?v='+sha(changed[WEB+'prototype-shell.js'])[:16],html)
        html=re.sub(r'embedded=map&v=[a-f0-9]+','embedded=map&v='+sha(changed[WEB+'prototype-fishing.html'])[:16],html)
        html=html.replace('锋面<span class="tg">','锋面（线 / 冷暖侧）<span class="tg">')
        html=html.replace('<div id="shellLayers"', '<div id="shellLayers"')
        marker='<h3>图层</h3>'
        html=html.replace(marker,marker+'<p class="small">蓝色冷侧 · 红色暖侧<br>全球 1° 概览，东海 0.05° 明细</p>')
        changed[WEB+'index.html']=html.encode()
        for filename in set(index.values()):changed[WEB+'assets/front-overview/'+filename]=(global_fronts/filename).read_bytes()
        # Source hashes and aggregation method are display provenance, no raw fields.
        source=(global_fronts/'sources.json').read_text(encoding='utf8')
        changed[WEB+'assets/front-overview/provenance.js']=('window.OceanFrontOverviewSource='+source+';').encode()
    for n,raw in changed.items(): parts[n]=raw;manifest['files'][n]=sha(raw)
    manifest.update(parent_release_id='sha256:'+sha(previous),parent_package_sha256=sha(parent.read_bytes()))
    parts['release.json']=json.dumps(manifest,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
    with ZipFile(output,'x',ZIP_DEFLATED) as z:
        for n,raw in parts.items():z.writestr(n,raw)
    return 'sha256:'+sha(parts['release.json'])

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('parent',type=Path);p.add_argument('output',type=Path);p.add_argument('--global-fronts',type=Path);a=p.parse_args()
    print(build(a.parent,a.output,a.global_fronts))
