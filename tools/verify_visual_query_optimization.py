"""Verify exact daily display values, spatial windows and query cost against published inputs."""
from pathlib import Path
import sys,json,time,hashlib,re,statistics
from datetime import date
from fastapi import FastAPI,Response
from fastapi.testclient import TestClient
import argparse
p=argparse.ArgumentParser(description=__doc__);p.add_argument('release',type=Path);p.add_argument('output',type=Path);args=p.parse_args();W=args.output;W.mkdir(parents=True,exist_ok=True);ROOT=args.release.resolve();sys.path.insert(0,str(ROOT/'backend'))
from app.classroom_queries import create_router
from app.front_overview import create_router as front_router
manifest=json.loads((ROOT/'release.json').read_bytes());regional=ROOT/'region-products';config=json.loads((regional/'catalog.json').read_bytes())
def read_effort(day):return json.loads((regional/f'frontend/prototype/data/effort/{day}.json').read_bytes())
app=FastAPI();router=create_router(regional,config,'benchmark',read_effort);app.include_router(router);app.include_router(front_router(ROOT,manifest,'benchmark'));client=TestClient(app)
# Independently parse the approved scripts, then verify each selected daily payload.
source={};sizes={}
for p in (ROOT/'frontend/prototype/assets/front-overview').glob('*.js'):
 for line in p.read_text(encoding='utf8').splitlines():
  match=re.match(r'window.OceanGlobalFronts.receive\("(2024-\d\d-\d\d)",(.*)\);$',line)
  if match:source[match[1]]=json.loads(match[2]);sizes[match[1]]=p.stat().st_size
assert len(source)==366
front_sizes=[]
for day,expected in sorted(source.items()):
 r=client.get('/api/front-overview/'+day);assert r.status_code==200
 actual=r.json();actual.pop('release_id');assert actual==expected
 front_sizes.append((sizes[day],len(r.content)))
# Bbox returns exactly the same records as filtering the complete published day.
bounds_list=[[122,30,126,34],[118,18,120,20],[146,42,150,45]];checked=0;effort_sizes=[];timings={'full':[],'window':[]}
for day in sorted(source)[::4]:
 full=client.get(f'/api/classroom/dates/{day}/effort-map');assert full.status_code==200;allrows={c['cell']:c for c in full.json()['cells']}
 for box in bounds_list:
  r=client.get(f'/api/classroom/dates/{day}/effort-map',params={'bbox':','.join(map(str,box))});assert r.status_code==200
  expected={k:v for k,v in allrows.items() if box[0]<=v['lon']<=box[2] and box[1]<=v['lat']<=box[3]};actual={c['cell']:c for c in r.json()['cells']};assert actual==expected
  checked+=1
  if box==bounds_list[0]:effort_sizes.append((len(full.content),len(r.content)))
for rep in range(20):
 for label,params in [('full',{}),('window',{'bbox':'122,30,126,34'})]:
  t=time.perf_counter();r=client.get('/api/classroom/dates/2024-07-28/effort-map',params=params);timings[label].append((time.perf_counter()-t)*1000)
report={'front_days_exact':len(source),'effort_windows_exact':checked,'effort_days_sampled':len(effort_sizes),
 'front_median_bytes_before':statistics.median(a for a,b in front_sizes),'front_median_bytes_after':statistics.median(b for a,b in front_sizes),
 'effort_median_bytes_before':statistics.median(a for a,b in effort_sizes),'effort_median_bytes_after':statistics.median(b for a,b in effort_sizes),
 'local_http_stack_ms':{k:{'median':statistics.median(v),'samples':len(v)} for k,v in timings.items()},
 'scope':'Exact same regional records and native display overview values. TestClient timings include HTTP ASGI/serialization, exclude network/browser. No full GPU cube implementation.'}
(W/'verification.json').write_text(json.dumps(report,indent=2),encoding='utf8');print(json.dumps(report,indent=2))
