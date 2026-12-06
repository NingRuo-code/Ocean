"""Recompute component experiment scores and week intervals from saved predictions."""
from pathlib import Path
from datetime import date
import json
import numpy as np
import joblib
from run_native_front_prediction import DAYS,FOLDS
ROOT=Path(__file__).resolve().parent.parent;SRC=ROOT/'outputs/front-relations-20261205/prediction';OUT=ROOT/'outputs/front-representation-baselines-20261206'
summary=json.loads((OUT/'summary.json').read_text(encoding='utf8'))
with np.load(SRC/'prediction-data.npz') as f:x=f['x'];y=f['y'];days=f['day']
source_rows=0;score_checks=0;ci_checks=0
for seed in [42,2026]:
    errors={k:[] for k in summary['components']};counts=[];iso=[]
    for fold,_,ve,te in FOLDS:
        use=np.flatnonzero(np.isfinite(y)&(days>DAYS.index(ve))&(days<=DAYS.index(te)))
        with np.load(SRC/f'{fold}-{seed}-predictions.npz') as f:old={k:f[k] for k in f.files}
        with np.load(OUT/f'{fold}-{seed}-predictions.npz') as f:new={k:f[k] for k in f.files}
        for k,ncols in [('sst',17),('front',22)]:
            model=joblib.load(SRC/f'{fold}-{seed}-{k}.joblib');pred=np.maximum(0,model.predict(x[use][:128,:ncols])).astype('f4')
            np.testing.assert_allclose(pred,old[k][:128],rtol=1e-6,atol=1e-6);source_rows+=len(pred)
        for d in np.unique(old['day']):
            ix=old['day']==d;counts.append(int(ix.sum()));iso.append(date.fromisoformat(DAYS[int(d)]).isocalendar()[:2]);full=float(np.abs(old['truth'][ix]-old['front'][ix]).sum())
            for k in errors:errors[k].append(float(np.abs(old['truth'][ix]-new[k][ix]).sum())-full)
        for k in new:
            got=float(np.abs(old['truth']-new[k]).mean());expected=summary['by_seed'][str(seed)]['methods'][k]['folds'][fold]['mae']
            np.testing.assert_allclose(got,expected,rtol=0,atol=1e-12);score_checks+=1
    unique=sorted(set(iso));index={w:i for i,w in enumerate(unique)};week_counts=np.zeros(len(unique));week_delta={k:np.zeros(len(unique)) for k in errors}
    for i,w in enumerate(iso):
        j=index[w];week_counts[j]+=counts[i]
        for k in errors:week_delta[k][j]+=errors[k][i]
    draw=np.random.default_rng(42).integers(len(unique),size=(1000,len(unique)))
    for k in errors:
        v=week_delta[k];ci=np.quantile(v[draw].sum(axis=1)/week_counts[draw].sum(axis=1),[.025,.975]);target=summary['by_seed'][str(seed)]['methods'][k]['loss_vs_full']
        np.testing.assert_allclose(v.sum()/week_counts.sum(),target['point'],rtol=0,atol=1e-12);np.testing.assert_allclose(ci,target['ci95'],rtol=0,atol=1e-12);ci_checks+=1
result={'fold_method_score_checks':score_checks,'independent_week_ci_checks':ci_checks,'original_baseline_model_reload_rows':source_rows,'new_model_reload_rows_in_training_script':3072,'all_passed':True}
(OUT/'verification.json').write_text(json.dumps(result,indent=2),encoding='utf8');print(result)
