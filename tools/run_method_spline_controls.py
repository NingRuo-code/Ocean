"""Log-target additive-spline controls; preserve original validation selection."""
import argparse
import json
from pathlib import Path
import numpy as np
import joblib
from threadpoolctl import threadpool_limits
from run_method_improvement_experiments import DAYS,FOLDS,model,predict,write


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('root',type=Path)
    p.add_argument('--features',type=Path,default=Path('outputs/global-forecast-20261204/run1'))
    a=p.parse_args();out=a.root/'spline-controls';out.mkdir(exist_ok=True)
    x=np.load(a.features/'x.npy',mmap_mode='r');day=np.load(a.features/'day.npy',mmap_mode='r')
    extra=np.load(a.root/'features/dynamic.npy',mmap_mode='r');y=np.load(a.root/'features/y-h1.npy',mmap_mode='r')
    dates=DAYS[day];cap=json.loads((a.root/'contract.json').read_text())['train_cap']
    with threadpool_limits(limits=4):
        for q,train_end,valid_end,test_end in FOLDS:
            if (out/f'{q}.json').exists():continue
            folder=a.root/f'h1-s42-{q}';r=json.loads((folder/'results.json').read_text(encoding='utf-8'))
            tr_all=np.flatnonzero((dates<=r['train_label_end'])&np.isfinite(y))
            tr=np.sort(np.random.default_rng(42).choice(tr_all,min(cap,len(tr_all)),replace=False))
            va=np.flatnonzero((dates>train_end)&(dates<=r['validation_label_end'])&np.isfinite(y))
            with np.load(folder/'predictions.npz') as f:te=f['row'].copy();truth=f['truth'].copy()
            def inputs(ids):
                z=np.column_stack([x[ids],extra[ids]])
                z[:,19]=np.sin(2*np.pi*day[ids]/366);z[:,20]=np.cos(2*np.pi*day[ids]/366);return z
            X,V,T=inputs(tr),inputs(va),inputs(te);pv={};pt={};selection={};fit_count=0
            for group,n in [('activity',21),('coverage',25),('static',28),('dynamic',36)]:
                name='spline_'+group+'_log';print(q,name,flush=True)
                m=model('spline',True,42,None);m.fit(X[:,:n],np.log1p(y[tr]))
                pv[name]=predict(m,V[:,:n],True);pt[name]=predict(m,T[:,:n],True)
                joblib.dump({'model':m,'logged':True,'features':n},out/f'{q}-{name}.joblib');fit_count+=1
                vm=float(np.abs(pv[name]-y[va]).mean());raw='spline_'+group+'_raw'
                selection[group]={'chosen':name if vm<r['selection']['validation_mae'][raw] else raw,
                                  'log_validation_mae':vm,'raw_validation_mae':r['selection']['validation_mae'][raw]}
                rawb=joblib.load(folder/(raw+'.joblib'));rawp=predict(rawb['model'],T[:,:n])
                pt['selected_spline_'+group]=pt[name] if selection[group]['chosen']==name else rawp
            np.savez_compressed(out/f'{q}-predictions.npz',day=day[te],truth=truth,**pt)
            known=np.isfinite(truth)
            write(out/f'{q}.json',{'quarter':q,'fit_count':fit_count,'validation_selection':selection,
                'metrics':{k:float(np.abs(v[known]-truth[known]).mean()) for k,v in pt.items()}})
    print('SPLINE_CONTROLS_COMPLETE',flush=True)


if __name__=='__main__':main()
