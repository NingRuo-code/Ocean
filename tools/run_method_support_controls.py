"""Supplement: separate past front availability from front-content increments."""
import argparse
import json
from pathlib import Path
import sys

import joblib
import numpy as np
from threadpoolctl import threadpool_limits
from run_method_improvement_experiments import DAYS,model,predict,write


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('root',type=Path)
    p.add_argument('--features',type=Path,default=Path('outputs/global-forecast-20261204/run1'))
    p.add_argument('--deps',type=Path,default=Path('outputs/experiments/method-improvement-20261205/deps'))
    a=p.parse_args();sys.path.insert(0,str(a.deps.resolve()));import lightgbm as lgb
    x=np.load(a.features/'x.npy',mmap_mode='r');day=np.load(a.features/'day.npy',mmap_mode='r')
    extra=np.load(a.root/'features/dynamic.npy',mmap_mode='r');y=np.load(a.root/'features/y-h1.npy',mmap_mode='r')
    dates=DAYS[day];out=a.root/'support-controls';out.mkdir(exist_ok=True);cap=json.loads((a.root/'contract.json').read_text())['train_cap']
    with threadpool_limits(limits=4):
        for q in ['Q2','Q3','Q4']:
            if (out/f'{q}.json').exists():continue
            folder=a.root/f'h1-s42-{q}';result=json.loads((folder/'results.json').read_text(encoding='utf-8'))
            tr_all=np.flatnonzero((dates<=result['train_label_end'])&np.isfinite(y))
            tr=np.sort(np.random.default_rng(42).choice(tr_all,min(cap,len(tr_all)),replace=False))
            lock=json.loads((folder/'selection-frozen.json').read_text(encoding='utf-8'))
            with np.load(folder/'predictions.npz') as f:te=f['row'].copy();truth=f['truth'].copy()
            X=np.column_stack([x[tr],extra[tr]]);T=np.column_stack([x[te],extra[te]])
            X[:,19]=np.sin(2*np.pi*day[tr]/366);X[:,20]=np.cos(2*np.pi*day[tr]/366)
            T[:,19]=np.sin(2*np.pi*day[te]/366);T[:,20]=np.cos(2*np.pi*day[te]/366)
            predictions={};fits=[]
            for name,cols in [('coverage_history',list(range(25))+[35]),('static_history',list(range(28))+[35])]:
                print(q,name,flush=True);m=model('lgb',False,42,lgb);m.fit(X[:,cols],y[tr]);predictions[name]=predict(m,T[:,cols])
                joblib.dump({'model':m,'columns':cols},out/f'{q}-{name}.joblib');fits.append(name)
            np.savez_compressed(out/f'{q}-predictions.npz',day=day[te],truth=truth,**predictions)
            known=np.isfinite(truth)
            write(out/f'{q}.json',{'quarter':q,'fit_count':len(fits),'metrics':{k:float(np.abs(v[known]-truth[known]).mean()) for k,v in predictions.items()},
                'control_definition':'add historical front support fraction to current-coverage and static-front controls; fixed raw-L1 tree'})
    print('SUPPORT_CONTROLS_COMPLETE',flush=True)


if __name__=='__main__':main()
