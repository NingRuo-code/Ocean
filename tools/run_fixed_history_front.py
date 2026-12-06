"""Control training-window length in the observed quarter-dependent front increment."""
import argparse
import json
from pathlib import Path
import sys
import joblib
import numpy as np
from threadpoolctl import threadpool_limits
from run_method_improvement_experiments import DAYS,FOLDS,sha,week_ci,write
from run_regional_ranking_experiments import AREAS,group_rows,relevance,score_groups
from report_regional_ranking_experiments import comparison,plot_ci


def bootstrap_draws(rows):
    sums=np.zeros(366);count=np.zeros(366)
    for r in rows:
        if not r['paired']:continue
        sums[r['day']]+=r['methods']['rank_coverage_history']['loss']-r['methods']['rank_extended']['loss'];count[r['day']]+=1
    from datetime import date
    dd=np.flatnonzero(count);_,idx=np.unique([date.fromisoformat(str(DAYS[d])).isocalendar()[:2] for d in dd],axis=0,return_inverse=True)
    s=np.bincount(idx,weights=sums[dd]);n=np.bincount(idx,weights=count[dd]);draw=np.random.default_rng(42).integers(0,len(s),size=(1000,len(s)))
    return s[draw].sum(1)/n[draw].sum(1)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,default=Path('outputs/experiments/fixed-history-front-20261205/run1'))
    p.add_argument('--regional',type=Path,default=Path('outputs/experiments/regional-ranking-20261205/run3'))
    p.add_argument('--features',type=Path,default=Path('outputs/global-forecast-20261204/run1'))
    p.add_argument('--previous',type=Path,default=Path('outputs/experiments/method-improvement-20261205/run1'))
    p.add_argument('--deps',type=Path,default=Path('outputs/experiments/method-improvement-20261205/deps'))
    a=p.parse_args();a.output.mkdir(parents=True,exist_ok=True);sys.path.insert(0,str(a.deps.resolve()));import lightgbm as lgb
    contract={'code':sha(__file__),'protocol':sha('docs/research/fixed-history-front-protocol-2026-12-05.md'),
              'regional_contract':sha(a.regional/'contract.json')}
    lock=a.output/'contract.json'
    if lock.exists() and json.loads(lock.read_text())!=contract:raise ValueError('Contract changed')
    write(lock,contract)
    x=np.load(a.features/'x.npy',mmap_mode='r');extra=np.load(a.previous/'features/dynamic.npy',mmap_mode='r')
    y=np.load(a.previous/'features/y-h3.npy',mmap_mode='r');day0=np.load(a.features/'day.npy',mmap_mode='r')
    day=day0.astype('i4')+2;dates=DAYS[np.minimum(day,365)];cells=np.load(a.features/'cell.npy',mmap_mode='r')
    with threadpool_limits(limits=4):
        for seed in [42,2026,7]:
            for q,_,_,_ in FOLDS:
                out=a.output/f's{seed}-{q}';out.mkdir(exist_ok=True)
                if (out/'result.json').exists():continue
                old=json.loads((a.regional/f's{seed}-{q}'/'result.json').read_text(encoding='utf-8'))
                cutoff=old['train_label_end'];start=str(np.datetime64(cutoff)-np.timedelta64(39,'D'))
                tr=np.flatnonzero((dates>=start)&(dates<=cutoff)&np.isfinite(y)&(day<366))
                tg,ti,counts=group_rows(tr,day,cells,y,True,150000,seed)
                with np.load(a.regional/f's{seed}-{q}'/'predictions.npz') as f:ei=f['row'].copy()
                def inp(ids):
                    z=np.column_stack([x[ids],extra[ids]]).astype('f4');z[:,19]=np.sin(2*np.pi*day[ids]/366);z[:,20]=np.cos(2*np.pi*day[ids]/366);return z
                X,T=inp(ti),inp(ei);labels=np.concatenate([relevance(y[g['rows']]) for g in tg]);pred={};checks=[]
                for name,cols in [('rank_coverage_history',list(range(25))+[35]),('rank_extended',list(range(36)))]:
                    print(seed,q,name,len(ti),start,cutoff,flush=True)
                    m=lgb.LGBMRanker(objective='lambdarank',n_estimators=200,num_leaves=31,learning_rate=.05,
                      min_child_samples=50,reg_lambda=1,n_jobs=4,random_state=seed,verbosity=-1,deterministic=True,
                      force_col_wise=True,label_gain=[0,1,3,7,15],lambdarank_truncation_level=10)
                    m.fit(X[:,cols],labels,group=counts);pred[name]=m.predict(T[:,cols]);joblib.dump({'model':m,'cols':cols},out/(name+'.joblib'))
                    if not np.allclose(joblib.load(out/(name+'.joblib'))['model'].predict(T[:100,cols]),pred[name][:100]):raise ValueError('Inference differs')
                    checks.append(name)
                eg=[];offset=0
                for row in old['test']:
                    n=row['n_candidates'];eg.append({'day':row['day'],'area':list(AREAS).index(row['area']),'rows':ei[offset:offset+n]});offset+=n
                rows=score_groups(eg,pred,y,cells)
                shared_old={(r['day'],r['area']) for r in old['test'] if r['paired']}
                sensitivity=[r for r in rows if (r['day'],r['area']) in shared_old]
                np.savez_compressed(out/'predictions.npz',row=ei,truth=y[ei],day=day[ei],cell=cells[ei],**pred)
                write(out/'result.json',{'seed':seed,'quarter':q,'start':start,'end':cutoff,'train_rows':len(ti),
                      'train_groups':len(tg),'test':rows,'gain':comparison(rows,'rank_coverage_history','rank_extended'),
                      'old_common_sensitivity':comparison(sensitivity,'rank_coverage_history','rank_extended'),
                      'saved_inference':checks})
    results=[]
    for seed in [42,2026,7]:
        records={q:json.loads((a.output/f's{seed}-{q}'/'result.json').read_text()) for q,_,_,_ in FOLDS}
        draws={q:bootstrap_draws(r['test']) for q,r in records.items()};diff=draws['Q2']-draws['Q4']
        contrast={'point':records['Q2']['gain']['point']-records['Q4']['gain']['point'],
                  'ci95':np.quantile(diff,[.025,.975]).tolist(),'method':'independent ISO-week resampling within each quarter'}
        results.append({'seed':seed,'quarters':{q:{k:v for k,v in r.items() if k!='test'} for q,r in records.items()},'Q2_minus_Q4':contrast})
    dest=a.output/'report';dest.mkdir(exist_ok=True)
    write(dest/'analysis.json',{'fits':18,'runs':results,'saved_inference_checks':18})
    for q,_,_,_ in FOLDS:plot_ci([(f'seed={r["seed"]}',r['quarters'][q]['gain']) for r in results],
                               q+': front increment with 40-day training history',dest/(q+'_front_gain.png'))
    plot_ci([(f'seed={r["seed"]}',r['Q2_minus_Q4']) for r in results],
            'Q2 vs Q4: difference in front benefit; fixed 40-day history',dest/'quarter_interaction.png')
    print(json.dumps({'fits':18,'results':results},ensure_ascii=False))


if __name__=='__main__':main()
