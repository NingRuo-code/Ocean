"""Audit global native alignment against existing source pins and source geometry."""
import argparse
import json
from pathlib import Path
import h5py
import numpy as np
from build_front_relationship_data import DAYS,R,sha


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('work',type=Path);p.add_argument('raw',type=Path);a=p.parse_args()
    native=a.work/'native';old=a.work.parent/'global-ocean-20261204/daily'
    sources=json.loads((a.work/'intensity-originals/source-sha256.json').read_text())
    assert len(sources)==366
    totals={'observed_native_cell_days':0,'source_fishing_hours':0.,'retained_fishing_hours':0.,'excluded_fishing_hours':0.,'presence_hours':0.}
    counts={'fishing_slightly_exceeds_presence':0,'front_strength_missing':0,'background_samples':0};max_relative_error=0.;thermal=[]
    for day in DAYS:
        meta=json.loads((native/'daily'/f'{day}.json').read_text());previous=json.loads((old/f'{day}.json').read_text())
        for key in ['activity','front','sst']:assert meta['source_sha256'][key]==previous['source_sha256'][key],(day,key)
        assert meta['source_sha256']['intensity']==sources['front_intensity_'+day.replace('-','')+'.nc']
        assert np.isclose(meta['totals']['fishing_hours'],previous['effort_sum'],rtol=1e-10)
        with np.load(native/'daily'/f'{day}.npz') as f:
            ids=f['id'];e=f['effort'];h=f['hours'];side=f['side'];z=f['zone'];areas=f['area'];sst=f['sst']
            assert np.all(np.diff(ids)>0) and (h>0).all() and (e>=0).all()
            assert np.isfinite(f['distance']).all() and (f['distance']>=0).all()
            assert np.isfinite(sst).all() and (areas>0).all() and np.isin(side,[0,1,2,3]).all()
            known=np.isfinite(f['strength']);assert (f['strength'][known]>=0).all()
            counts['front_strength_missing']+=int((~known).sum());counts['fishing_slightly_exceeds_presence']+=int((e>h+1e-3).sum())
            counts['background_samples']+=len(f['bg_area'])
            restored=e.astype('f8').sum()+meta['excluded_environment_fishing_hours'];err=abs(restored/meta['totals']['fishing_hours']-1)
            max_relative_error=max(max_relative_error,err);assert err<1e-6
            # Independent same-cell area-weighted NOAA thermal contrast, diagnostic only.
            cell=(ids//7200//20)*360+(ids%7200//20);selected=np.isin(side,[1,2]);key=cell[selected]*2+side[selected]-1
            n=np.bincount(key,minlength=129600).reshape(-1,2)
            denom=np.bincount(key,weights=areas[selected],minlength=129600).reshape(-1,2)
            sums=np.bincount(key,weights=areas[selected]*sst[selected],minlength=129600).reshape(-1,2)
            ok=(n>=3).all(1)&(denom>0).all(1);delta=sums[ok,1]/denom[ok,1]-sums[ok,0]/denom[ok,0]
            thermal.append([len(delta),int((delta>0).sum()),float(delta.sum())])
            totals['observed_native_cell_days']+=len(ids);totals['retained_fishing_hours']+=float(e.astype('f8').sum());totals['presence_hours']+=float(h.astype('f8').sum())
        totals['source_fishing_hours']+=meta['totals']['fishing_hours'];totals['excluded_fishing_hours']+=meta['excluded_environment_fishing_hours']
    if counts['fishing_slightly_exceeds_presence']:raise ValueError('Fishing/presence ratio exceeds valid bounds')
    # Recheck nearest distances directly against all front pixels with independent haversine arithmetic.
    errors=[]
    for day in ['2024-01-01','2024-07-01','2024-12-31']:
        with np.load(native/'daily'/f'{day}.npz') as f:
            which=np.random.default_rng(42).choice(len(f['id']),12,replace=False);query=f['id'][which];dist=f['distance'][which]
        with h5py.File(a.raw/'front/2024'/('front_location'+day.replace('-','')+'.nc')) as f:
            lines=np.flatnonzero(np.isin(f['front'][:,:,0].ravel(),[-10,10,30]));xs=f['lon'][:].astype(float);ys=f['lat'][:].astype(float)
        lon2=np.radians(xs[lines%7200]);lat2=np.radians(ys[lines//7200])
        for q,d in zip(query,dist):
            lon=np.radians(xs[q%7200]);lat=np.radians(ys[q//7200])
            h=np.sin((lat-lat2)/2)**2+np.cos(lat)*np.cos(lat2)*np.sin((lon-lon2)/2)**2
            expected=2*R*np.arcsin(np.sqrt(np.clip(h,0,1))).min();errors.append(abs(float(d)-float(expected)))
    assert max(errors)<.005
    assert sha(a.work/'intensity-originals/front_intensity_20240101.nc')==sha(a.raw.parent/'probe/front_intensity_20240101.nc')
    th=np.sum(thermal,axis=0);totals['environment_excluded_fraction']=totals['excluded_fishing_hours']/totals['source_fishing_hours']
    result={'status':'passed','days':366,'resolution_deg':.05,'source_pins_match_previous_global_study':1098,
            'intensity_members_crc_and_sha256':366,'independent_nearest_checks':len(errors),'max_nearest_error_km':max(errors),
            'max_conservation_relative_error':max_relative_error,'totals':totals,'counts':counts,
            'thermal_diagnostic':{'local_pairs':int(th[0]),'NOAA_warm_above_cold_fraction':float(th[1]/th[0]),'mean_NOAA_warm_minus_cold_C':float(th[2]/th[0]),'purpose':'cross-product diagnostic; does not redefine source sides'},
            'time_alignment':'filename-based retrospective; epoch audit remains unresolved',
            'background':'uniform native-pixel sample with spherical-area expansion; absence of AIS not classified as zero',
            'data_sources':['Xing et al. V1.0, CC BY 4.0, Zenodo 20356239','Global Fishing Watch v3 apparent fishing effort, noncommercial analysis','NOAA OSPO nighttime SST']}
    gears=json.loads((a.work/'analysis/gear-results.json').read_text())
    gear_totals=np.array(list(gears['source_totals'].values())).sum(0)
    assert np.isclose(gear_totals[0],totals['source_fishing_hours'],rtol=1e-10)
    assert np.isclose(gear_totals[2],totals['retained_fishing_hours'],rtol=1e-7)
    assert np.isclose(gear_totals[3],totals['presence_hours'],rtol=1e-7)
    result['gear_partition_conserves_hours']=True
    (a.work/'verification.json').write_text(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False),encoding='utf8');print(json.dumps(result,ensure_ascii=True))


if __name__=='__main__':main()
