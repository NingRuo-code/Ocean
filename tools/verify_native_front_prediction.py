"""Independently verify stored model inference, cutoffs and prediction metrics."""
import argparse
import json
from pathlib import Path
import joblib
import numpy as np
from sklearn.metrics import average_precision_score
from build_front_relationship_data import DAYS
from run_native_front_prediction import FOLDS,KINDS,shuffled


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('prediction',type=Path);a=p.parse_args();root=a.prediction
    with np.load(root/'prediction-data.npz') as f:x=f['x'];y=f['y'];days=f['day'];cells=f['cell'];events=f['event']
    assert len(x)==1655000 and x.shape[1]==22
    known=np.isfinite(y);checks=[]
    for fold,train_end,validation_end,test_end in FOLDS:
        ti=DAYS.index(train_end);vi=DAYS.index(validation_end);end=DAYS.index(test_end)
        train=np.flatnonzero(known&(days<=ti-5));validation=np.flatnonzero(known&(days>ti)&(days<=vi-5));test=np.flatnonzero(known&(days>vi)&(days<=end))
        assert days[train].max()<days[validation].min()-5 and days[validation].max()<days[test].min()-5
        assert (days[test]-5>days[validation].max()).all()
        for seed in [42,2026]:
            scores=json.loads((root/f'{fold}-{seed}-scores.json').read_text())
            with np.load(root/f'{fold}-{seed}-predictions.npz') as f:stored={k:f[k] for k in f.files}
            np.testing.assert_array_equal(stored['truth'],y[test]);np.testing.assert_array_equal(stored['cell'],cells[test]);np.testing.assert_array_equal(stored['event'],events[test])
            shuffled_x,_=shuffled(x[test],days[test],cells[test],seed)
            threshold=np.maximum(stored['mean7']+1,stored['mean7']*1.25)
            for kind,k in KINDS.items():
                take=np.random.default_rng(42).choice(len(test),min(256,len(test)),replace=False)
                xx=(shuffled_x if kind=='front_shuffled' else x[test])[take,:k]
                model=joblib.load(root/f'{fold}-{seed}-{kind}.joblib');p=np.maximum(0,model.predict(xx))
                np.testing.assert_allclose(p,stored[kind][take],rtol=1e-6,atol=1e-6)
                full=stored[kind];assert np.isfinite(full).all() and (full>=0).all()
                mae=np.abs(stored['truth'].astype('f8')-full.astype('f8')).mean()
                assert np.isclose(mae,scores['methods'][kind]['mae'],rtol=2e-6)
                ap=average_precision_score(stored['event'],full-threshold)
                assert abs(ap-scores['methods'][kind]['increase_pr_auc'])<1e-12
                checks.append({'fold':fold,'seed':seed,'model':kind,'checked_rows':len(take)})
    summary=json.loads((root/'prediction-summary.json').read_text());assert summary['fits']==24
    for seed in ['42','2026']:
        s=summary['by_seed'][seed];assert s['front_gain']['n']==400136
        difference=s['methods']['sst']['mae']-s['methods']['front']['mae'];assert abs(difference-s['front_gain']['point'])<1e-12
    result={'status':'passed','models':24,'inference_rows':sum(r['checked_rows'] for r in checks),'train_validation_test_cutoff_checks':6,'common_test_rows_per_seed':400136,'metric_checks':'MAE and event PR-AUC independently recomputed','checks':checks}
    (root/'verification.json').write_text(json.dumps(result,indent=2),encoding='utf8');print('passed',24,'models',sum(r['checked_rows'] for r in checks),'inference rows')


if __name__=='__main__':main()
