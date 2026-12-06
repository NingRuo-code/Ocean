"""Exploratory component ablation on the frozen native prediction dataset."""
import sys
import json
import time
import hashlib
from pathlib import Path
import numpy as np
import lightgbm as lgb
import joblib
from run_native_front_prediction import DAYS, FOLDS, FEATURES, summarize, gain_ci

SOURCE=Path(sys.argv[1]); OUT=Path(sys.argv[2]); OUT.mkdir(parents=True,exist_ok=True)
COMPONENTS={'line_marker':[20],'front_zone':[22],'near10km':[23],'distance':[17]}
with np.load(SOURCE/'prediction-data.npz') as f:
    x=f['x'];y=f['y'];day=f['day'];cell=f['cell'];event=f['event']
x=np.column_stack([x,np.clip(x[:,18:21].sum(axis=1),0,1),(x[:,17]<=np.log1p(10)).astype('f4')]);FEATURES=FEATURES+['front_zone','near10km'];known=np.isfinite(y);results=[]
for fold,train_end,val_end,test_end in FOLDS:
    ti=DAYS.index(train_end);vi=DAYS.index(val_end);end=DAYS.index(test_end)
    train=np.flatnonzero(known&(day<=ti-5));test=np.flatnonzero(known&(day>vi)&(day<=end))
    for seed in [42,2026]:
        marker=OUT/f'{fold}-{seed}.json'
        if marker.exists():results.append(json.loads(marker.read_text()));continue
        selected=np.random.default_rng(seed).choice(train,min(len(train),200000),replace=False)
        with np.load(SOURCE/f'{fold}-{seed}-predictions.npz') as f:
            old={k:f[k] for k in f.files}
        for key,actual in [('truth',y[test]),('day',day[test]),('cell',cell[test])]:
            np.testing.assert_array_equal(old[key],actual)
        threshold=np.maximum(np.expm1(x[test,6])+1,np.expm1(x[test,6])*1.25)
        row={'fold':fold,'seed':seed,'train_rows':len(selected),'test_rows':len(test),'methods':{}}
        preds={}
        for method,indices in COMPONENTS.items():
            cols=list(range(17))+indices;start=time.monotonic()
            model=lgb.LGBMRegressor(n_estimators=200,num_leaves=31,learning_rate=.05,min_child_samples=50,
                objective='regression_l1',reg_lambda=1,n_jobs=4,random_state=seed,verbosity=-1,deterministic=True,force_col_wise=True)
            model.fit(x[selected][:,cols],y[selected]);pred=np.maximum(0,model.predict(x[test][:,cols])).astype('f4')
            joblib.dump(model,OUT/f'{fold}-{seed}-{method}.joblib',compress=3)
            check=np.maximum(0,joblib.load(OUT/f'{fold}-{seed}-{method}.joblib').predict(x[test][:128,cols])).astype('f4')
            np.testing.assert_allclose(pred[:128],check,rtol=1e-6,atol=1e-6)
            score=summarize(y[test],pred,day[test],event[test],threshold)
            score['front_splits']=int(model.booster_.feature_importance()[17:].sum())
            score['feature_names']=[FEATURES[i] for i in cols];row['methods'][method]=score;preds[method]=pred
            print(f'{fold} seed={seed} {method} MAE={score["mae"]:.6f} front_splits={score["front_splits"]} sec={time.monotonic()-start:.1f}',flush=True)
        np.savez_compressed(OUT/f'{fold}-{seed}-predictions.npz',**preds)
        marker.write_text(json.dumps(row,ensure_ascii=False,indent=2),encoding='utf8');results.append(row)
summary={'type':'posthoc exploratory component ablation','fits':24,'source_sha256':hashlib.sha256((SOURCE/'prediction-data.npz').read_bytes()).hexdigest(),
    'fixed_config':True,'input_lag_days':5,'seeds':[42,2026],'components':COMPONENTS,'lightgbm_version':lgb.__version__,
    'ci':'1000 ISO-week block resamples seed42; exploratory 95% intervals, no multiplicity adjustment','by_seed':{}}
old_summary=json.loads((SOURCE/'prediction-summary.json').read_text(encoding='utf8'))
for seed in [42,2026]:
    old=old_summary['by_seed'][str(seed)]['methods'];methods={}
    for name in COMPONENTS:
        daily=[d for r in results if r['seed']==seed for d in r['methods'][name]['daily']];n=sum(d['n'] for d in daily)
        assert n==old['sst']['n']==400136
        methods[name]={'n':n,'mae':sum(d['abs_sum'] for d in daily)/n,
            'log_rmse':float(np.sqrt(sum(d['log_sq_sum'] for d in daily)/n)),
            'gain_vs_sst':gain_ci(old['sst']['daily'],daily),
            'loss_vs_full':gain_ci(daily,old['front']['daily']),
            'folds':{r['fold']:{k:v for k,v in r['methods'][name].items() if k not in ['daily','feature_names']} for r in results if r['seed']==seed},'daily':daily}
    summary['by_seed'][str(seed)]={'baseline_sst_mae':old['sst']['mae'],'full_front_mae':old['front']['mae'],'methods':methods}
(OUT/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
print('DONE 24 fits; common 400136 targets; reload verification 3072 rows',flush=True)
