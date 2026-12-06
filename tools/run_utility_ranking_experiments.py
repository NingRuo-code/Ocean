"""Absolute activity-utility encoding and query weighting for regional ranking."""
import argparse
import json
from pathlib import Path
import sys

import joblib
import numpy as np
from threadpoolctl import threadpool_limits

from run_method_improvement_experiments import DAYS,FOLDS,matched_shuffle,sha,write
from run_regional_ranking_experiments import group_rows,score_groups


def utility_encoding(y,counts):
    cap=max(1.,float(np.quantile(y,.999)));step=np.log1p(cap)/31
    labels=np.minimum(31,np.floor(np.log1p(y)/step)).astype('i4')
    labels=np.where(y>0,np.maximum(1,labels),0)
    gains=np.expm1(np.arange(32)*step)
    sizes=[];offset=0
    for n in counts:
        sizes.append(min(cap,float(y[offset:offset+n].max())));offset+=n
    weights=np.repeat(np.array(sizes)/np.mean(sizes),counts)
    return labels,gains,weights,cap


def run(args,seed,fold,lgb):
    q,train_end,valid_end,test_end=fold;out=args.output/f's{seed}-{q}';out.mkdir(exist_ok=True)
    if (out/'result.json').exists():return
    prior=args.regional/f's{seed}-{q}';old=json.loads((prior/'result.json').read_text(encoding='utf-8'))
    x=np.load(args.features/'x.npy',mmap_mode='r');extra=np.load(args.previous/'features/dynamic.npy',mmap_mode='r')
    y=np.load(args.previous/'features/y-h3.npy',mmap_mode='r');day0=np.load(args.features/'day.npy',mmap_mode='r')
    day=day0.astype('i4')+2;cells=np.load(args.features/'cell.npy',mmap_mode='r');dates=DAYS[np.minimum(day,365)]
    tr=np.flatnonzero((dates<=old['train_label_end'])&(day<366)&np.isfinite(y))
    va=np.flatnonzero((dates>train_end)&(dates<=old['validation_label_end'])&(day<366))
    tg,ti,counts=group_rows(tr,day,cells,y,True,150000,seed);vg,vi,_=group_rows(va,day,cells,y)
    with np.load(prior/'predictions.npz') as f:
        ei=f['row'].copy();pt={k:f[k].copy() for k in f.files if k not in ['row','day','cell','truth']}
    def inp(ids):
        z=np.column_stack([x[ids],extra[ids]]).astype('f4');z[:,19]=np.sin(2*np.pi*day[ids]/366);z[:,20]=np.cos(2*np.pi*day[ids]/366);return z
    X,V,T=inp(ti),inp(vi),inp(ei);labels,gains,weights,cap=utility_encoding(y[ti],counts)
    # Recover all old validation scores from saved models and baseline rules.
    from run_method_improvement_experiments import baseline
    pv=baseline(V)
    for path in sorted(prior.glob('*.joblib')):
        b=joblib.load(path);z=V
        if 'shuffled' in path.stem:z,_=matched_shuffle(V,day[vi],cells[vi],seed+1)
        v=b['model'].predict(z[:,b['columns']]);pv[path.stem]=np.maximum(0,v) if b['kind']=='reg' else v
    eg=[];offset=0
    for row in old['test']:
        n=row['n_candidates'];eg.append({'day':row['day'],'area':list(__import__('run_regional_ranking_experiments').AREAS).index(row['area']),'rows':ei[offset:offset+n]});offset+=n
    specs=[('utility_unweighted_extended',list(range(36)),False,False),
           ('utility_weighted_extended',list(range(36)),True,False),
           ('utility_weighted_activity',list(range(21)),True,False),
           ('utility_weighted_coverage_history',list(range(25))+[35],True,False),
           ('utility_weighted_static_history',list(range(28))+[35],True,False),
           ('utility_weighted_shuffled',list(range(36)),True,True)]
    checked=[]
    for name,cols,weighted,shuffle in specs:
        print(seed,q,name,len(ti),flush=True);XX,VV,TT=X,V,T
        if shuffle:
            XX,_=matched_shuffle(X,day[ti],cells[ti],seed);VV,_=matched_shuffle(V,day[vi],cells[vi],seed+1);TT,_=matched_shuffle(T,day[ei],cells[ei],seed+2)
        m=lgb.LGBMRanker(objective='lambdarank',n_estimators=200,num_leaves=31,learning_rate=.05,
            min_child_samples=50,reg_lambda=1,n_jobs=4,random_state=seed,verbosity=-1,deterministic=True,
            force_col_wise=True,label_gain=gains.tolist(),lambdarank_truncation_level=10,lambdarank_norm=not weighted)
        m.fit(XX[:,cols],labels,group=counts,sample_weight=weights if weighted else None)
        pv[name]=m.predict(VV[:,cols]);pt[name]=m.predict(TT[:,cols])
        joblib.dump({'model':m,'columns':cols,'weighted':weighted,'cap':cap,'shuffle':shuffle},out/(name+'.joblib'))
        if not np.allclose(joblib.load(out/(name+'.joblib'))['model'].predict(TT[:100,cols]),pt[name][:100]):raise ValueError('Inference mismatch')
        checked.append(name)
    valid=score_groups(vg,pv,y,cells);shared=[r for r in valid if r['paired']]
    if not shared:raise ValueError('No common validation')
    losses={m:float(np.mean([r['methods'][m]['loss'] for r in shared])) for m in pv}
    bases=['persistence','mean3','mean30','reg_activity','reg_coverage','rank_activity','rank_coverage',
           'rank_coverage_history','utility_weighted_activity','utility_weighted_coverage_history']
    candidates=['utility_unweighted_extended','utility_weighted_extended','utility_weighted_static_history']
    selection={'baseline':min(bases,key=lambda m:(losses[m],m)),
               'candidate':min(candidates,key=lambda m:(losses[m],m)),'validation_loss':losses,'paired':len(shared)}
    lock=out/'selection-frozen.json'
    if lock.exists() and json.loads(lock.read_text())!=selection:raise ValueError('Selection changed')
    write(lock,selection);test=score_groups(eg,pt,y,cells)
    np.savez_compressed(out/'predictions.npz',row=ei,day=day[ei],cell=cells[ei],truth=y[ei],**pt)
    write(out/'result.json',{'seed':seed,'quarter':q,'train_rows':len(ti),'train_groups':len(tg),
           'train_reproduced':len(ti)==old['train_rows'],'training_utility_cap':cap,'selection':selection,
           'validation':valid,'test':test,'fitted':[s[0] for s in specs],'saved_inference_checked':checked})


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--features',type=Path,default=Path('outputs/global-forecast-20261204/run1'))
    p.add_argument('--previous',type=Path,default=Path('outputs/experiments/method-improvement-20261205/run1'))
    p.add_argument('--regional',type=Path,default=Path('outputs/experiments/regional-ranking-20261205/run3'))
    p.add_argument('--output',type=Path,default=Path('outputs/experiments/utility-ranking-20261205/run1'))
    p.add_argument('--deps',type=Path,default=Path('outputs/experiments/method-improvement-20261205/deps'))
    args=p.parse_args();args.output.mkdir(parents=True,exist_ok=True);sys.path.insert(0,str(args.deps.resolve()));import lightgbm as lgb
    contract={'code':sha(__file__),'regional_contract':sha(args.regional/'contract.json'),
              'protocol':sha('docs/research/utility-ranking-protocol-2026-12-05.md'),'lightgbm':lgb.__version__}
    lock=args.output/'contract.json'
    if lock.exists() and json.loads(lock.read_text())!=contract:raise ValueError('Contract changed')
    write(lock,contract)
    with threadpool_limits(limits=4):
        for seed in [42,2026,7]:
            for fold in FOLDS:run(args,seed,fold,lgb)
    write(args.output/'status.json',{'stage':'complete','fits':54})


if __name__=='__main__':main()
