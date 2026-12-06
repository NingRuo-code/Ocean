"""Derive global one-degree overview display from native Xing front codes."""
import argparse
import hashlib
import json
from pathlib import Path
import h5py
import numpy as np

def rle(mask):
    out=[]
    for row, values in enumerate(mask):
        edges=np.diff(np.r_[False,values,False].astype('i1'))
        out.extend([row,int(a),int(b-a)] for a,b in zip(np.flatnonzero(edges==1),np.flatnonzero(edges==-1)))
    return out

def overview(codes):
    if codes.shape!=(3600,7200): raise ValueError('Expected native global 0.05 degree grid')
    def count(mask):return mask.reshape(180,20,360,20).sum(axis=(1,3))
    cold=count(codes==-20);warm=count(codes==20)
    line=count(np.isin(codes,[-10,10,30]))
    # A coarse cell displays the predominant side among side-labelled native pixels.
    # Ties and cells without side labels remain uncoloured, never recoded as non-front.
    return {'cold_side_rle':rle(cold>warm),'warm_side_rle':rle(warm>cold),
            'front_band_rle':rle(line>0),'objects':[],
            'counts':{'cold':int(cold.sum()),'warm':int(warm.sum()),'line':int(line.sum())}}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('source',type=Path);p.add_argument('output',type=Path);a=p.parse_args();a.output.mkdir(parents=True,exist_ok=True)
    files=sorted(a.source.glob('front_location2024*.nc'))
    if len(files)!=366:raise ValueError('Expected complete 2024 source calendar')
    index={};sources={}
    for n,path in enumerate(files,1):
        stamp=path.stem[-8:];day=f'{stamp[:4]}-{stamp[4:6]}-{stamp[6:]}'
        with h5py.File(path) as f:
            np.testing.assert_allclose(f['lon'][[0,-1]],[-179.975,179.975],atol=1e-4)
            np.testing.assert_allclose(f['lat'][[0,-1]],[-89.975,89.975],atol=1e-4)
            data=overview(f['front'][:,:,0])
        data.update(date=day,grid={'lon0':-180,'lat0':-90,'dlon':1,'dlat':1,'nx':360,'ny':180})
        raw=('window.OceanGlobalFronts.receive('+json.dumps(day)+','+json.dumps(data,separators=(',',':'))+');').encode()
        name=day+'-'+hashlib.sha256(raw).hexdigest()[:12]+'.js';(a.output/name).write_bytes(raw);index[day]=name;sources[day]=hashlib.sha256(path.read_bytes()).hexdigest()
        if n%60==0:print(n,'/366',flush=True)
    bundled={}
    calendar=sorted(index)
    for offset in range(0,len(calendar),7):
        days=calendar[offset:offset+7]
        raw=b'\n'.join((a.output/index[d]).read_bytes() for d in days)
        if len(raw)>=16*1024**2:raise ValueError('Weekly frontend asset exceeds deployment bound')
        name=days[0]+'-'+hashlib.sha256(raw).hexdigest()[:12]+'.js'
        (a.output/name).write_bytes(raw);bundled.update({d:name for d in days})
    (a.output/'index.json').write_text(json.dumps(bundled,indent=2),encoding='utf8')
    (a.output/'sources.json').write_text(json.dumps({'source':'Xing V1.0 CC BY 4.0','doi':'10.5281/zenodo.20356239','resolution_deg':1,'method':'line presence; dominant cold/warm native pixel count; ties uncoloured','source_sha256':sources},indent=2),encoding='utf8')
    print('Built',len(index),'global overviews',flush=True)

if __name__=='__main__':main()
