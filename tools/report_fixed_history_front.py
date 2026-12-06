"""Independent-quarter bootstrap and archived-inference audit for fixed-window controls."""
import argparse
from datetime import date
import json
from pathlib import Path
import sys
import joblib
import numpy as np
from threadpoolctl import threadpool_limits
from run_method_improvement_experiments import DAYS,sha,write
from run_regional_ranking_experiments import AREAS,score_groups
from report_regional_ranking_experiments import plot_ci


def draws(rows,rng):
    sums=np.zeros(366);counts=np.zeros(366)
    for r in rows:
        if r['paired']:
            sums[r['day']]+=r['methods']['rank_coverage_history']['loss']-r['methods']['rank_extended']['loss'];counts[r['day']]+=1
    d=np.flatnonzero(counts);_,idx=np.unique([date.fromisoformat(str(DAYS[i])).isocalendar()[:2] for i in d],axis=0,return_inverse=True)
    s=np.bincount(idx,weights=sums[d]);n=np.bincount(idx,weights=counts[d])
    indices=rng.integers(0,len(s),size=(1000,len(s)))
    return s[indices].sum(1)/n[indices].sum(1)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('root',type=Path)
    p.add_argument('--features',type=Path,default=Path('outputs/global-forecast-20261204/run1'))
    p.add_argument('--previous',type=Path,default=Path('outputs/experiments/method-improvement-20261205/run1'))
    p.add_argument('--deps',type=Path,default=Path('outputs/experiments/method-improvement-20261205/deps'))
    a=p.parse_args();sys.path.insert(0,str(a.deps.resolve()));import lightgbm
    x=np.load(a.features/'x.npy',mmap_mode='r');extra=np.load(a.previous/'features/dynamic.npy',mmap_mode='r')
    y=np.load(a.previous/'features/y-h3.npy',mmap_mode='r');day=np.load(a.features/'day.npy',mmap_mode='r');cells=np.load(a.features/'cell.npy',mmap_mode='r')
    runs=[];checked=0;groups_checked=0
    with threadpool_limits(limits=4):
        for seed in [42,2026,7]:
            records={q:json.loads((a.root/f's{seed}-{q}'/'result.json').read_text()) for q in ['Q2','Q3','Q4']}
            for q,r in records.items():
                folder=a.root/f's{seed}-{q}'
                with np.load(folder/'predictions.npz') as f:
                    ids=f['row'];z=np.column_stack([x[ids],extra[ids]]).astype('f4')
                    z[:,19]=np.sin(2*np.pi*f['day']/366);z[:,20]=np.cos(2*np.pi*f['day']/366)
                    if not np.array_equal(f['truth'],y[ids],equal_nan=True) or not np.array_equal(f['day'],day[ids]+2):raise ValueError('Target/day differs')
                    groups=[];offset=0
                    for row in r['test']:
                        n=row['n_candidates'];groups.append({'day':row['day'],'area':list(AREAS).index(row['area']),'rows':ids[offset:offset+n]});offset+=n
                    pred={name:f[name] for name in ['rank_coverage_history','rank_extended']}
                    if score_groups(groups,pred,y,cells)!=r['test']:raise ValueError('Decisions differ')
                    groups_checked+=len(groups)
                    for name in pred:
                        b=joblib.load(folder/(name+'.joblib'))
                        if not np.allclose(b['model'].predict(z[:100,b['cols']]),f[name][:100]):raise ValueError('Inference differs')
                        checked+=1
            rng=np.random.default_rng(42)
            first=draws(records['Q2']['test'],rng);last=draws(records['Q4']['test'],rng)
            contrast={'point':records['Q2']['gain']['point']-records['Q4']['gain']['point'],
                      'ci95':np.quantile(first-last,[.025,.975]).tolist(),
                      'method':'sequential independent draws within Q2 and Q4; ISO-week blocks; 1000; seed42'}
            runs.append({'seed':seed,'quarters':{q:{k:v for k,v in r.items() if k!='test'} for q,r in records.items()},'Q2_minus_Q4':contrast})
    c=json.loads((a.root/'contract.json').read_text())
    if c['code']!=sha('tools/run_fixed_history_front.py') or c['protocol']!=sha('docs/research/fixed-history-front-protocol-2026-12-05.md'):raise ValueError('Frozen source changed')
    result={'fits':18,'runs':runs,'verification':{'status':'passed','saved_inference':checked,'decision_groups_recomputed':groups_checked},
            'analysis_correction':'Replaces runner diagnostic contrast CI with independent-quarter draws; point estimates and single-quarter CIs unchanged.'}
    write(a.root/'report/analysis.json',result)
    plot_ci([(f'seed={r["seed"]}',r['Q2_minus_Q4']) for r in runs],
            'Q2 vs Q4: front benefit contrast with independent quarter draws',a.root/'report/quarter_interaction.png')
    print(json.dumps({'verification':result['verification'],'contrasts':[r['Q2_minus_Q4'] for r in runs]}))


if __name__=='__main__':main()
