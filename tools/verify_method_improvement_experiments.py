"""Independently audit archived labels, availability boundaries and saved inference."""
import argparse
import json
from pathlib import Path
import sys

import joblib
import numpy as np
from threadpoolctl import threadpool_limits

from run_method_improvement_experiments import DAYS, Daily, sha, write


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('root',type=Path)
    p.add_argument('--features',type=Path,default=Path('outputs/global-forecast-20261204/run1'))
    p.add_argument('--daily',type=Path,default=Path('outputs/global-ocean-20261204'))
    p.add_argument('--deps',type=Path,default=Path('outputs/experiments/method-improvement-20261205/deps'))
    a=p.parse_args();sys.path.insert(0,str(a.deps.resolve()));import lightgbm
    manifest=json.loads((a.root/'input-manifest.json').read_text())
    for name,digest in manifest['daily'].items():
        if sha(a.daily/'daily'/name)!=digest:raise ValueError('Daily input changed '+name)
    for name,digest in manifest['derived'].items():
        if sha(a.root/'features'/name)!=digest:raise ValueError('Derived input changed '+name)
    contract=json.loads((a.root/'contract.json').read_text())
    if sha(Path(__file__).with_name('run_method_improvement_experiments.py'))!=contract['code']:
        raise ValueError('Runner differs from frozen source')
    if sha(Path('docs/research/method-improvement-experiment-protocol-2026-12-05.md'))!=contract['protocol']:
        raise ValueError('Protocol differs from frozen source')
    for name,digest in contract['input'].items():
        if sha(a.features/name)!=digest:raise ValueError('Original features changed '+name)
    x=np.load(a.features/'x.npy',mmap_mode='r');day=np.load(a.features/'day.npy',mmap_mode='r')
    cells=np.load(a.features/'cell.npy',mmap_mode='r');extra=np.load(a.root/'features/dynamic.npy',mmap_mode='r')
    loader=Daily(a.daily);rng=np.random.default_rng(42);feature_checks=0;model_checks=[];fold_checks=[]
    for i in rng.choice(len(day),30,replace=False):
        d=int(day[i])-5;c=int(cells[i]);last=loader.get(d)
        history=[loader.get(j) for j in range(max(0,d-13),d+1)]
        line=np.array([z['front_line'][c] if z['front_valid'][c]>=.8 else np.nan for z in history])
        side=np.array([z['front_warm'][c]-z['front_cold'][c] if z['front_valid'][c]>=.8 else np.nan for z in history])
        def mean(z):return float(np.nanmean(z)) if np.isfinite(z).any() else np.nan
        expected=[side[-1],mean(line[-7:]),mean(line),float(np.nanstd(line[-7:])) if np.isfinite(line[-7:]).any() else np.nan,
                  line[-1]-line[-2] if len(line)>1 else np.nan,line[-1]-line[-8] if len(line)>7 else np.nan,
                  mean(side[-7:]),np.mean([z['front_valid'][c]>=.8 for z in history[-7:]])]
        if not np.allclose(extra[i],expected,equal_nan=True,atol=1e-6):raise ValueError('Dynamic feature differs')
        if not np.allclose(x[i,21:28],[last[k][c] for k in ['sst','sst_std','sst_valid','front_valid','front_line','front_warm','front_cold']],equal_nan=True):
            raise ValueError('Static source mismatch')
        feature_checks+=1
    with threadpool_limits(limits=4):
        for result in sorted(a.root.glob('h*-s*-Q*/results.json')):
            folder=result.parent;r=json.loads(result.read_text(encoding='utf-8'));h=r['horizon']
            with np.load(folder/'predictions.npz') as f:
                rows=f['row'];target_day=f['day'];target=f['truth'];cell=f['cell']
                if not np.array_equal(cells[rows],cell):raise ValueError('Cell mismatch')
                if not np.array_equal(day[rows]+h-1,target_day):raise ValueError('Target date mismatch')
                if not np.array_equal(day[rows]-5,target_day-h-4):raise ValueError('Availability boundary differs')
                labels=np.load(a.root/f'features/y-h{h}.npy',mmap_mode='r')
                if not np.array_equal(labels[rows],target,equal_nan=True):raise ValueError('Archived target mismatch')
                sample=np.sort(rng.choice(len(rows),min(100,len(rows)),replace=False));rr=rows[sample]
                xx=np.column_stack([x[rr],extra[rr]]).astype('f4')
                xx[:,19]=np.sin(2*np.pi*target_day[sample]/366);xx[:,20]=np.cos(2*np.pi*target_day[sample]/366)
                for k in sample[:5]:
                    z=loader.get(int(target_day[k]));c=int(cell[k])
                    expected=z['effort'][c] if z['presence'][c]>0 else np.nan
                    if not np.allclose(target[k],expected,equal_nan=True):raise ValueError('Raw daily label mismatch')
                base=None
                for path in sorted(folder.glob('*.joblib')):
                    if 'shuffled' in path.name:continue  # shuffle seed changes row ordering, separately audited in runner
                    b=joblib.load(path);pred=b['model'].predict(xx[:,:b['features']])
                    if path.stem.startswith('residual_'):
                        if base is None:
                            bm=joblib.load(folder/'lgb_activity_raw.joblib');base=np.maximum(0,bm['model'].predict(xx[:,:21]))
                        pred=np.maximum(0,base+b['alpha']*pred)
                    else:pred=np.maximum(0,np.expm1(np.minimum(pred,20)) if b['logged'] else pred)
                    if not np.allclose(pred,f[path.stem][sample],atol=1e-3,rtol=1e-5):raise ValueError('Saved inference mismatch '+str(path))
                    model_checks.append(str(path.relative_to(a.root)))
            fold_checks.append({'fold':folder.name,'label_index_and_availability':'passed','source_label_samples':min(5,len(sample))})
        for subdir in ['support-controls','spline-controls']:
            for q in ['Q2','Q3','Q4']:
                prediction=a.root/subdir/f'{q}-predictions.npz'
                if not prediction.exists():continue
                with np.load(a.root/f'h1-s42-{q}'/'predictions.npz') as original:rows=original['row']
                sample=np.sort(rng.choice(len(rows),min(100,len(rows)),replace=False));rr=rows[sample]
                xx=np.column_stack([x[rr],extra[rr]]).astype('f4')
                xx[:,19]=np.sin(2*np.pi*day[rr]/366);xx[:,20]=np.cos(2*np.pi*day[rr]/366)
                with np.load(prediction) as f:
                    for path in sorted((a.root/subdir).glob(q+'-*.joblib')):
                        b=joblib.load(path);name=path.stem[len(q)+1:]
                        z=xx[:,b['columns']] if 'columns' in b else xx[:,:b['features']]
                        pred=b['model'].predict(z)
                        pred=np.maximum(0,np.expm1(np.minimum(pred,20)) if b.get('logged') else pred)
                        if not np.allclose(pred,f[name][sample],atol=1e-3,rtol=1e-5):
                            raise ValueError('Supplement inference mismatch '+str(path))
                        model_checks.append(str(path.relative_to(a.root)))
    receipt={'status':'passed','daily_hashes':len(manifest['daily']),'derived_hashes':len(manifest['derived']),
             'original_hashes':len(contract['input']),'independent_dynamic_static_rows':feature_checks,
             'saved_model_inference_checks':len(model_checks),'models':model_checks,'fold_checks':fold_checks,
             'manifest_captured_after_feature_build':manifest['captured_after_feature_build']}
    write(a.root/'report/verification.json',receipt)
    print(json.dumps({k:v for k,v in receipt.items() if k not in ['models','fold_checks']}))


if __name__=='__main__':main()
