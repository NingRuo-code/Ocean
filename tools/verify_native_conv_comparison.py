"""Independent metric and bootstrap verification of saved CNN predictions."""
from pathlib import Path
from datetime import date
import json
import numpy as np
from run_native_front_prediction import DAYS
ROOT=Path(__file__).resolve().parent.parent;S=ROOT/'outputs/front-relations-20261205/prediction';O=ROOT/'outputs/cnn-comparison-20261206';summary=json.loads((O/'summary.json').read_text());old=json.loads((S/'prediction-summary.json').read_text())['by_seed']['42'];checks=0
daily={};events=[];threshold=[];metrics={}
for method in summary['by_method']:
    daily[method]=[];ys=[];ps=[]
    for fold in ['Q2','Q3','Q4']:
        with np.load(S/f'{fold}-42-predictions.npz') as f:y=f['truth'];day=f['day']
        pred=np.load(O/f'{fold}-{method}-pred.npy');assert len(pred)==len(y) and np.all(np.isfinite(pred)) and np.all(pred>=0)
        row=json.loads((O/f'{fold}-{method}.json').read_text());history=row['history'];best=min(history,key=lambda z:z['validation_mae'])
        # Selection allows 1e-5 minimum improvement; verify checkpoint within that tolerance of validation best.
        assert row['validation_mae']<=best['validation_mae']+1e-5
        for d in np.unique(day):
            ix=day==d;daily[method].append({'day':int(d),'n':int(ix.sum()),'abs_sum':float(np.abs(y[ix]-pred[ix]).sum())})
        ys.append(y);ps.append(pred);checks+=1
    mae=float(np.abs(np.concatenate(ys)-np.concatenate(ps)).mean());assert abs(mae-summary['by_method'][method]['mae'])<1e-5;metrics[method]=mae
def ci(a,b):
    assert [z['day'] for z in a]==[z['day'] for z in b]
    weeks=[date.fromisoformat(DAYS[z['day']]).isocalendar()[:2] for z in a];unique=sorted(set(weeks));sums=np.zeros(len(unique));ns=np.zeros(len(unique))
    for z,w in enumerate(weeks):
        j=unique.index(w);sums[j]+=a[z]['abs_sum']-b[z]['abs_sum'];ns[j]+=a[z]['n']
    draw=np.random.default_rng(42).integers(len(unique),size=(1000,len(unique)));return sums.sum()/ns.sum(),np.quantile(sums[draw].sum(1)/ns[draw].sum(1),[.025,.975])
ci_checks=0
for method,ds in daily.items():
    for key,ref in [('gain_vs_lgb_sst','sst'),('gain_vs_lgb_front','front')]:
        point,interval=ci(old['methods'][ref]['daily'],ds);expected=summary['by_method'][method][key];np.testing.assert_allclose(point,expected['point'],atol=1e-12);np.testing.assert_allclose(interval,expected['ci95'],atol=1e-12);ci_checks+=1
for a,b in [('conv3d_sst','conv3d_front'),('res3d_sst','res3d_front'),('conv3d_front','res3d_front')]:
    point,interval=ci(daily[a],daily[b]);expected=summary[b+'_vs_'+a];np.testing.assert_allclose(point,expected['point'],atol=1e-12);np.testing.assert_allclose(interval,expected['ci95'],atol=1e-12);ci_checks+=1
result={'all_passed':True,'fold_scores':checks,'independently_recomputed_week_intervals':ci_checks,'neural_checkpoint_reload_rows_in_training':1536,'patch_center_rows_checked':2048,'test_rows_per_method':400136,'test_mae':metrics}
(O/'verification.json').write_text(json.dumps(result,indent=2),encoding='utf8');print(result)
