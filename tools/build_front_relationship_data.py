"""Native global front/activity alignment for the registered relationship study."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from datetime import date,timedelta
import hashlib
import json
from pathlib import Path
import time

import h5py
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

R=6371.0088
DAYS=[str(date(2024,1,1)+timedelta(days=i)) for i in range(366)]
DISTANCE=np.array([0,10,25,50,100,200,np.inf])
STRENGTH=np.array([0,.5,1,2,4,8,np.inf])


def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda:f.read(8*1024**2),b''):h.update(chunk)
    return h.hexdigest()


def xyz(lon,lat):
    lon=np.radians(lon);lat=np.radians(lat);c=np.cos(lat)
    return np.column_stack([c*np.cos(lon),c*np.sin(lon),np.sin(lat)])


def nearest_front(line_ids,query_ids):
    def coords(ids):return xyz(-179.975+(ids%7200)*.05,-89.975+(ids//7200)*.05)
    if not len(line_ids):return np.full(len(query_ids),np.nan),np.full(len(query_ids),-1,dtype='i8')
    tree=cKDTree(coords(line_ids))
    chord,where=tree.query(coords(query_ids),workers=1)
    return (2*R*np.arcsin(np.clip(chord/2,0,1))).astype('f4'),line_ids[where]


def area(ids):
    lat=-89.975+(ids//7200)*.05
    return R**2*np.radians(.05)*(np.sin(np.radians(lat+.025))-np.sin(np.radians(lat-.025)))


def zone(ids):
    lon=-179.975+(ids%7200)*.05;lat=-89.975+(ids//7200)*.05
    z=np.where((lon>=120)|(lon<-70),2,np.where(lon<20,4,6))+(lat<0)
    return np.where(lat>=60,0,np.where(lat<=-60,1,z)).astype('i1')


def side(codes):
    # 0 non-front, 1 cold non-line, 2 warm non-line, 3 front line.
    out=np.zeros(len(codes),dtype='i1');out[codes==-20]=1;out[codes==20]=2
    out[np.isin(codes,[-10,10,30])]=3
    return out


def decode_strength(raw):
    result=np.full(raw.shape,np.nan,dtype='f4');ok=(raw!=-128)&(raw>=-100)
    result[ok]=np.power(10.,(raw[ok].astype(float)+100)/100)-1
    return result


def aggregate_activity(path,day):
    chunks=[];total_e=total_h=0.;n=0
    for c in pd.read_csv(path,usecols=['date','cell_ll_lat','cell_ll_lon','hours','fishing_hours'],chunksize=250000):
        if not c.date.eq(day).all():raise ValueError('Activity date mismatch')
        x=np.rint(c.cell_ll_lon.to_numpy()*100).astype('i4');y=np.rint(c.cell_ll_lat.to_numpy()*100).astype('i4')
        h=c.hours.to_numpy(dtype='f8');e=c.fishing_hours.to_numpy(dtype='f8')
        if not (np.isfinite(h).all() and np.isfinite(e).all() and (h>=0).all() and (e>=0).all()):raise ValueError('Invalid activity')
        valid=(x>=-18000)&(x<18000)&(y>=-9000)&(y<9000)
        if not valid.all():raise ValueError('Activity outside globe')
        ids=((y+9000)//5)*7200+(x+18000)//5
        unique,inverse=np.unique(ids,return_inverse=True)
        chunks.append((unique,np.bincount(inverse,weights=h),np.bincount(inverse,weights=e)))
        total_e+=e.sum();total_h+=h.sum();n+=len(c)
    ids=np.concatenate([r[0] for r in chunks]);unique,inverse=np.unique(ids,return_inverse=True)
    h=np.bincount(inverse,weights=np.concatenate([r[1] for r in chunks]));e=np.bincount(inverse,weights=np.concatenate([r[2] for r in chunks]))
    if not np.isclose(e.sum(),total_e,rtol=1e-12) or not np.isclose(h.sum(),total_h,rtol=1e-12):raise ValueError('Activity aggregation lost hours')
    known=h>0
    if np.any(e[~known]>0):raise ValueError('Fishing without observed presence')
    return unique[known],h[known].astype('f4'),e[known].astype('f4'),{'rows':n,'fishing_hours':float(total_e),'presence_hours':float(total_h),'observed_native_cells':int(known.sum())}


def one_day(job):
    root,intensity_root,out,day=job;root=Path(root);out=Path(out);intensity_root=Path(intensity_root)
    target=out/'daily'/f'{day}.npz';meta=target.with_suffix('.json')
    if target.exists() and meta.exists():return day,'cached'
    start=time.monotonic();stamp=day.replace('-','')
    files={'activity':root/'fishing/raw-2024'/f'fleet-daily-csvs-100-v3-{day}.csv',
           'front':root/'front/2024'/f'front_location{stamp}.nc',
           'sst':root/'sst/originals-2024'/f'{stamp}000000-OSPO-L4_GHRSST-SSTfnd-Geo_Polar_Blended_Night-GLOB-v02.0-fv01.0.nc',
           'intensity':intensity_root/f'front_intensity_{stamp}.nc'}
    # Downloader is allowed to run concurrently; wait with a bounded failure threshold.
    for _ in range(240):
        if files['intensity'].exists():break
        time.sleep(2)
    if not files['intensity'].exists():raise FileNotFoundError(files['intensity'])
    ids,h,e,source_totals=aggregate_activity(files['activity'],day)
    with h5py.File(files['front']) as f:
        codes=f['front'][:,:,0].ravel();lat=f['lat'][:];lon=f['lon'][:]
        if codes.size!=25920000 or not np.allclose(lat,-89.975+np.arange(3600)*.05,atol=2e-5,rtol=0) or not np.allclose(lon,-179.975+np.arange(7200)*.05,atol=2e-5,rtol=0):raise ValueError('Native grid changed')
        observed_codes=np.unique(codes)
        if not np.isin(observed_codes,[-128,-20,-10,0,10,20,30]).all():raise ValueError('Unknown front category')
        front_time=float(f['time'][0])
    with h5py.File(files['sst']) as f:
        v=f['analysed_sst'];raw=v[0,:,:].ravel()
        if not np.allclose(f['lat'][:],lat,atol=2e-5,rtol=0) or not np.allclose(f['lon'][:],lon,atol=2e-5,rtol=0):raise ValueError('SST alignment changed')
        sst=raw.astype('f4')*float(v.attrs['scale_factor'][0])+float(v.attrs['add_offset'][0])-273.15
        valid=(f['mask'][0,:,:].ravel()==1)&(raw!=v.attrs['_FillValue'][0])&(codes!=-128)&np.isfinite(sst)&(sst>-5)&(sst<45)
    good=valid[ids];excluded_hours=float(e[~good].sum());ids,h,e=ids[good],h[good],e[good]
    valid_ids=np.flatnonzero(valid);rng=np.random.default_rng(42+DAYS.index(day))
    bg=rng.choice(valid_ids,size=min(100000,len(valid_ids)),replace=False)
    expansion=len(valid_ids)/len(bg)
    del valid_ids,raw,valid
    line=np.flatnonzero(np.isin(codes,[-10,10,30]));queries=np.r_[ids,bg]
    distance,closest=nearest_front(line,queries)
    with h5py.File(files['intensity']) as f:
        v=f['frontal_intensity']
        if v.shape!=(3600,7200,1) or float(f['time'][0])!=front_time or not np.allclose(f['lat'][:],lat,atol=2e-5,rtol=0) or not np.allclose(f['lon'][:],lon,atol=2e-5,rtol=0):raise ValueError('Intensity source alignment changed')
        native=v[:,:,0].ravel();strength=decode_strength(native[np.maximum(closest,0)]);strength[closest<0]=np.nan
    n=len(ids);a=area(queries);s=side(codes[queries]);z=zone(queries)
    data={'id':ids.astype('i4'),'hours':h,'effort':e,'sst':sst[ids].astype('f4'),'distance':distance[:n],
          'strength':strength[:n],'side':s[:n],'zone':z[:n],'area':a[:n].astype('f4'),
          'bg_distance':distance[n:],'bg_strength':strength[n:],'bg_side':s[n:],'bg_zone':z[n:],
          'bg_area':(a[n:]*expansion).astype('f4')}
    np.savez_compressed(target,**data)
    source_hashes={k:sha(v) for k,v in files.items()}
    meta.write_text(json.dumps({'day':day,'source_sha256':source_hashes,'totals':source_totals,
        'retained_native_cells':n,'retained_fishing_hours':float(e.sum()),'excluded_environment_fishing_hours':excluded_hours,
        'background_sample':len(bg),'background_expansion':expansion,'front_pixels':len(line),
        'front_time_raw':front_time,'time_alignment':'filename retrospective; source epoch unresolved',
        'seconds':time.monotonic()-start},indent=2),encoding='utf8')
    return day,round(time.monotonic()-start,2)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('root',type=Path);p.add_argument('intensity',type=Path);p.add_argument('output',type=Path)
    p.add_argument('--workers',type=int,default=2);p.add_argument('--days',nargs='+');a=p.parse_args();(a.output/'daily').mkdir(parents=True,exist_ok=True)
    days=a.days or DAYS
    (a.output/'calendar.json').write_text(json.dumps({'days':days,'resolution_deg':.05,'protocol':'docs/research/front-activity-relationship-protocol-2026-12-05.md'},indent=2),encoding='utf8')
    with ProcessPoolExecutor(max_workers=a.workers) as pool:
        for i,(day,seconds) in enumerate(pool.map(one_day,[(a.root,a.intensity,a.output,d) for d in days]),1):
            print(i,'/',len(days),day,seconds,flush=True)


if __name__=='__main__':main()
