"""Gear-stratified local warm/cold contrasts; source grids remain private."""
import argparse
import json
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
import numpy as np
import pandas as pd
from build_front_relationship_data import DAYS
from analyze_front_relationships import matched,pair_ci

GEARS=['trawlers','drifting_longlines','purse_seines_combined','squid_jigger','fixed_gears_combined','other_or_unspecified']
MAPPING={'trawlers':0,'drifting_longlines':1,'purse_seines':2,'other_purse_seines':2,'tuna_purse_seines':2,'squid_jigger':3,
         'set_gillnets':4,'set_longlines':4,'fixed_gear':4,'pots_and_traps':4}


def one_day(job):
    raw,native,out,day=job
    raw=Path(raw);native=Path(native);out=Path(out);target=out/'gear-daily'/f'{day}.npz'
    if target.exists():
        with np.load(target) as f:return f['pairs'],f['totals']
    with np.load(native/'daily'/f'{day}.npz') as f:a={k:f[k] for k in ['id','side','area','zone']}
    n=len(a['id']);e=np.zeros((6,n));h=np.zeros((6,n));totals=np.zeros((6,4))
    for c in pd.read_csv(raw/f'fleet-daily-csvs-100-v3-{day}.csv',usecols=['cell_ll_lon','cell_ll_lat','geartype','hours','fishing_hours'],chunksize=250000):
        x=np.rint(c.cell_ll_lon.to_numpy()*100).astype('i4');y=np.rint(c.cell_ll_lat.to_numpy()*100).astype('i4')
        ids=((y+9000)//5)*7200+(x+18000)//5
        gear=c.geartype.map(MAPPING).fillna(5).to_numpy(dtype='i1');hours=c.hours.to_numpy();effort=c.fishing_hours.to_numpy()
        where=np.searchsorted(a['id'],ids);keep=where<n;keep[keep]&=a['id'][where[keep]]==ids[keep]
        key=gear[keep].astype('i8')*n+where[keep]
        h+=np.bincount(key,weights=hours[keep],minlength=6*n).reshape(6,n)
        e+=np.bincount(key,weights=effort[keep],minlength=6*n).reshape(6,n)
        for g in range(6):
            mask=gear==g;totals[g,0]+=effort[mask].sum();totals[g,1]+=hours[mask].sum()
    cell=(a['id']//7200//20)*360+(a['id']%7200//20);which=np.where(a['side']==1,0,np.where(a['side']==2,1,-1))
    pairs=[]
    for g in range(6):
        known=h[g]>0;pairs.append(matched(cell[known],which[known],e[g,known],h[g,known],a['area'][known],a['zone'][known]))
        totals[g,2]=e[g].sum();totals[g,3]=h[g].sum()
    pairs=np.stack(pairs);np.savez_compressed(target,pairs=pairs,totals=totals)
    return pairs,totals


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('raw',type=Path);p.add_argument('native',type=Path);p.add_argument('output',type=Path);p.add_argument('--workers',type=int,default=3);a=p.parse_args();(a.output/'gear-daily').mkdir(parents=True,exist_ok=True)
    results=[];totals=[]
    with ProcessPoolExecutor(max_workers=a.workers) as pool:
        for i,(r,t) in enumerate(pool.map(one_day,[(a.raw,a.native,a.output,d) for d in DAYS]),1):
            results.append(r);totals.append(t)
            if i%60==0:print('gear days',i,flush=True)
    rows=np.stack(results);summaries={}
    for period,days in [('annual',np.arange(366)),('Apr_Dec',np.arange(91,366))]:
        summaries[period]={g:pair_ci(rows[days,j,0],days) for j,g in enumerate(GEARS)}
    result={'groups':GEARS,'source_mapping':MAPPING,'other':'all other labels including fishing and missing',
            'source_totals':dict(zip(GEARS,np.stack(totals).sum(0).tolist())),'matched':summaries}
    (a.output/'gear-results.json').write_text(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False),encoding='utf8')
    np.savez_compressed(a.output/'gear-statistics.npz',pairs=rows,totals=np.stack(totals))
    print('gear done',flush=True)


if __name__=='__main__':main()
