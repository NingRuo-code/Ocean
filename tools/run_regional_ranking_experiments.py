"""Matched regional regression/ranking experiment with validation-only selection."""
import argparse
from collections import defaultdict
from pathlib import Path
import json
import sys
import time

import joblib
import numpy as np
from scipy.stats import rankdata
from threadpoolctl import threadpool_limits

from run_method_improvement_experiments import DAYS,FOLDS,baseline,matched_shuffle,model,sha,week_ci,write

AREAS={'east_china':(124,30),'japan':(145,38),'north_sea':(3,56),'california':(-125,35),
       'nw_atlantic':(-65,43),'peru':(-80,-10),'chile':(-75,-35),'patagonia':(-58,-45),
       'benguela':(12,-28),'arabian':(65,18),'west_australia':(113,-28),'new_zealand':(175,-42)}
GROUPS={'activity':list(range(21)),'coverage':list(range(25)),
        'static':list(range(28)),'extended':list(range(36)),
        'coverage_history':list(range(25))+[35]}


def circle_members(cells):
    lon=-179.5+cells%360;lat=-89.5+cells//360;areas=[]
    for cx,cy in AREAS.values():
        z=np.sin(np.deg2rad(lat-cy)/2)**2+np.cos(np.deg2rad(lat))*np.cos(np.deg2rad(cy))*np.sin(np.deg2rad(lon-cx)/2)**2
        areas.append(12742*np.arcsin(np.sqrt(np.clip(z,0,1)))<=500)
    return np.stack(areas)


def relevance(y):
    out=np.zeros(len(y),dtype='i4');positive=y>0
    if positive.any():
        r=rankdata(y[positive],method='average');n=positive.sum()
        out[positive]=1+np.minimum(3,np.floor(3*(r-1)/max(1,n-1))).astype('i4')
    return out


def group_rows(indices,days,cells,truth,training=False,cap=None,seed=42):
    membership=circle_members(cells[indices]);groups=[]
    for d in np.unique(days[indices]):
        date_mask=days[indices]==d
        for a in range(len(AREAS)):
            ids=indices[date_mask&membership[a]]
            if training:
                ids=ids[np.isfinite(truth[ids])]
                if len(ids)<2 or np.ptp(truth[ids])==0:continue
            if len(ids)<2:continue
            ids=ids[np.argsort(cells[ids],kind='stable')]
            groups.append({'day':int(d),'area':a,'rows':ids})
    if cap:
        selected=np.random.default_rng(seed).choice(len(groups),max(1,int(.8*len(groups))),replace=False)
        groups=[groups[i] for i in sorted(selected)]
    if cap and sum(len(g['rows']) for g in groups)>cap:
        chosen=[];n=0
        for i in np.random.default_rng(seed).permutation(len(groups)):
            g=groups[i]
            if n+len(g['rows'])>cap:continue
            chosen.append(g);n+=len(g['rows'])
        groups=sorted(chosen,key=lambda g:(g['day'],g['area']))
    flat=np.concatenate([g['rows'] for g in groups])
    return groups,flat,np.array([len(g['rows']) for g in groups])


def score_groups(groups,predictions,truth,cells):
    records=[];offset=0
    for group in groups:
        ids=group['rows'];n=len(ids);sl=slice(offset,offset+n);offset+=n;y=truth[ids]
        known=np.isfinite(y);best=float(np.nanmax(y)) if known.any() else None
        record={'day':group['day'],'area':list(AREAS)[group['area']],'n_candidates':n,
                'n_observed':int(known.sum()),'best_observed_hours':best,'methods':{}}
        for name,scores in predictions.items():
            order=np.lexsort((cells[ids],-scores[sl]));pick=int(order[0]);top=order[:min(3,n)]
            observed=bool(known[pick]);all_top=bool(known[top].all())
            record['methods'][name]={'selected_cell':int(cells[ids[pick]]),'observed':observed,
              'loss':best-float(y[pick]) if observed and best is not None else None,
              'hit':int(y[pick]==best) if observed and best is not None else None,
              'selected_hours':float(y[pick]) if observed else None,
              'top3_observed':all_top,'top3_mean_hours':float(y[top].mean()) if all_top else None}
        record['paired']=bool(known.sum()>=2 and all(m['observed'] for m in record['methods'].values()))
        records.append(record)
    return records


def select(validation):
    baseline_pool=['persistence','mean3','mean30',*[f'{kind}_{g}' for kind in ['reg','rank'] for g in ['activity','coverage']], 'rank_coverage_history']
    candidates=[f'{kind}_{g}' for kind in ['reg','rank'] for g in ['static','extended']]
    shared=[r for r in validation if r['paired']]
    if not shared:raise ValueError('No paired validation circles')
    loss={m:float(np.mean([r['methods'][m]['loss'] for r in shared])) for m in shared[0]['methods']}
    return {'baseline':min(baseline_pool,key=lambda m:(loss[m],m)),
            'candidate':min(candidates,key=lambda m:(loss[m],m)),'validation_loss':loss,'paired':len(shared),'total':len(validation)}


def run(args,seed,fold,lgb):
    q,train_end,valid_end,test_end=fold;dest=args.output/f's{seed}-{q}';dest.mkdir(exist_ok=True)
    if (dest/'result.json').exists():return
    x=np.load(args.features/'x.npy',mmap_mode='r');extra=np.load(args.previous/'features/dynamic.npy',mmap_mode='r')
    y=np.load(args.previous/'features/y-h3.npy',mmap_mode='r');days0=np.load(args.features/'day.npy',mmap_mode='r')
    days=days0.astype('i4')+2;cells=np.load(args.features/'cell.npy',mmap_mode='r');dates=DAYS[np.minimum(days,365)]
    tcut=str(np.datetime64(train_end)-np.timedelta64(6,'D'));vcut=str(np.datetime64(valid_end)-np.timedelta64(6,'D'))
    tr=np.flatnonzero((dates<=tcut)&(days<366)&np.isfinite(y))
    va=np.flatnonzero((dates>train_end)&(dates<=vcut)&(days<366))
    te=np.flatnonzero((dates>valid_end)&(dates<=test_end)&(days<366))
    tg,ti,counts=group_rows(tr,days,cells,y,True,150000,seed)
    vg,vi,_=group_rows(va,days,cells,y);eg,ei,_=group_rows(te,days,cells,y)
    def inputs(ids):
        z=np.column_stack([x[ids],extra[ids]]).astype('f4')
        z[:,19]=np.sin(2*np.pi*days[ids]/366);z[:,20]=np.cos(2*np.pi*days[ids]/366);return z
    X,V,T=inputs(ti),inputs(vi),inputs(ei);target=y[ti];labels=np.concatenate([relevance(y[g['rows']]) for g in tg])
    pv,pt=baseline(V),baseline(T);fit_names=[];verification=[]
    for group,cols in GROUPS.items():
        for kind in (['rank'] if group=='coverage_history' else ['reg','rank']):
            name=kind+'_'+group;print(seed,q,name,len(ti),'groups',len(tg),flush=True)
            if kind=='reg':m=model('lgb',False,seed,lgb);m.fit(X[:,cols],target)
            else:
                m=lgb.LGBMRanker(objective='lambdarank',n_estimators=200,num_leaves=31,
                    learning_rate=.05,min_child_samples=50,reg_lambda=1,n_jobs=4,random_state=seed,
                    verbosity=-1,deterministic=True,force_col_wise=True,label_gain=[0,1,3,7,15],lambdarank_truncation_level=10)
                m.fit(X[:,cols],labels,group=counts)
            for out,z in [(pv,V),(pt,T)]:
                value=m.predict(z[:,cols]);out[name]=np.maximum(0,value) if kind=='reg' else value
            joblib.dump({'model':m,'columns':cols,'kind':kind},dest/(name+'.joblib'));fit_names.append(name)
            loaded=joblib.load(dest/(name+'.joblib'))['model'];expected=loaded.predict(T[:100,cols])
            if kind=='reg':expected=np.maximum(0,expected)
            if not np.allclose(expected,pt[name][:100]):raise ValueError('Inference mismatch')
            verification.append(name)
    SX,sx=matched_shuffle(X,days[ti],cells[ti],seed);SV,sv=matched_shuffle(V,days[vi],cells[vi],seed+1);ST,st=matched_shuffle(T,days[ei],cells[ei],seed+2)
    name='rank_extended_shuffled';m=lgb.LGBMRanker(objective='lambdarank',n_estimators=200,num_leaves=31,
        learning_rate=.05,min_child_samples=50,reg_lambda=1,n_jobs=4,random_state=seed,verbosity=-1,
        deterministic=True,force_col_wise=True,label_gain=[0,1,3,7,15],lambdarank_truncation_level=10)
    m.fit(SX,labels,group=counts);pv[name]=m.predict(SV);pt[name]=m.predict(ST)
    joblib.dump({'model':m,'columns':list(range(36)),'kind':'rank'},dest/(name+'.joblib'));fit_names.append(name)
    if not np.allclose(joblib.load(dest/(name+'.joblib'))['model'].predict(ST[:100]),pt[name][:100]):raise ValueError('Shuffle inference mismatch')
    verification.append(name)
    validation=score_groups(vg,pv,y,cells);selection=select(validation);lock=dest/'selection-frozen.json'
    if lock.exists() and json.loads(lock.read_text())!=selection:raise ValueError('Selection changed')
    write(lock,selection)
    test=score_groups(eg,pt,y,cells)
    np.savez_compressed(dest/'predictions.npz',row=ei,day=days[ei],cell=cells[ei],truth=y[ei],**pt)
    write(dest/'result.json',{'seed':seed,'quarter':q,'horizon':3,'train_rows':len(ti),'train_groups':len(tg),
       'train_label_end':tcut,'validation_label_end':vcut,'selection':selection,'validation':validation,'test':test,
       'fitted':fit_names,'saved_inference_checked':verification,'shuffle':{'train':sx,'valid':sv,'test':st}})
    print('COMPLETE',seed,q,selection['candidate'],selection['baseline'],flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--features',type=Path,default=Path('outputs/global-forecast-20261204/run1'))
    p.add_argument('--previous',type=Path,default=Path('outputs/experiments/method-improvement-20261205/run1'))
    p.add_argument('--output',type=Path,default=Path('outputs/experiments/regional-ranking-20261205/run3'))
    p.add_argument('--deps',type=Path,default=Path('outputs/experiments/method-improvement-20261205/deps'))
    args=p.parse_args();args.output.mkdir(parents=True,exist_ok=True);sys.path.insert(0,str(args.deps.resolve()));import lightgbm as lgb
    contract={'code':sha(__file__),'protocol':sha('docs/research/regional-ranking-protocol-2026-12-05.md'),
              'previous_contract':sha(args.previous/'contract.json'),'lightgbm':lgb.__version__}
    lock=args.output/'contract.json'
    if lock.exists() and json.loads(lock.read_text())!=contract:raise ValueError('Contract changed')
    write(lock,contract)
    with threadpool_limits(limits=4):
        for seed in [42,2026,7]:
            for fold in FOLDS:
                write(args.output/'status.json',{'stage':'running','seed':seed,'quarter':fold[0]})
                run(args,seed,fold,lgb)
    write(args.output/'status.json',{'stage':'complete','fitted_models':90})


if __name__=='__main__':main()
