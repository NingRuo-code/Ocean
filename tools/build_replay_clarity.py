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

def build(parent, output):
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
    helper = (ROOT/'deploy/public-v2/replay/clear-metrics.js').read_text(encoding='utf8')
    payload = (helper+'\n'+shell).encode()
    old = sha(parts[WEB+'prototype-shell.js'])
    html = re.sub(r'prototype-shell\.js\?v='+old[:12]+r'[a-f0-9]*',
                  'prototype-shell.js?v='+sha(payload)[:16], html)
    changed = {WEB+'index.html':html.encode(), WEB+'prototype-shell.js':payload}
    for n,raw in changed.items(): parts[n]=raw;manifest['files'][n]=sha(raw)
    manifest.update(parent_release_id='sha256:'+sha(previous),parent_package_sha256=sha(parent.read_bytes()))
    parts['release.json']=json.dumps(manifest,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
    with ZipFile(output,'x',ZIP_DEFLATED) as z:
        for n,raw in parts.items():z.writestr(n,raw)
    return 'sha256:'+sha(parts['release.json'])

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('parent',type=Path);p.add_argument('output',type=Path);a=p.parse_args()
    print(build(a.parent,a.output))
