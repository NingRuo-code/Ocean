"""Global retrospective method comparison; temporal OOF residuals and matched controls."""
import argparse
from collections import OrderedDict
from datetime import date, timedelta
import hashlib
import json
import os
from pathlib import Path
import sys
import time

import joblib
import numpy as np
from numpy.lib.format import open_memmap
from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import SplineTransformer, StandardScaler
from threadpoolctl import threadpool_limits

DAYS = np.array([str(date(2024, 1, 1) + timedelta(days=i)) for i in range(366)])
FOLDS = [('Q2', '2024-02-29', '2024-03-31', '2024-06-30'),
         ('Q3', '2024-05-31', '2024-06-30', '2024-09-30'),
         ('Q4', '2024-08-31', '2024-09-30', '2024-12-31')]
EXTRA_NAMES = ['side_contrast', 'line_mean7', 'line_mean14', 'line_std7',
               'line_change1', 'line_change7', 'side_mean7', 'front_support7']


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda: f.read(4 * 1024**2), b''): h.update(b)
    return h.hexdigest()


def write(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    temp.replace(path)


class Daily:
    def __init__(self, root): self.root = root; self.cache = OrderedDict()
    def get(self, i):
        if i not in self.cache:
            with np.load(self.root / 'daily' / f'{DAYS[i]}.npz') as z:
                self.cache[i] = {k: z[k] for k in z.files}
            if len(self.cache) > 20: self.cache.popitem(last=False)
        return self.cache[i]


def dynamics(loader, i, ids):
    """i is the last available input day; no future environmental values."""
    history = [loader.get(j) for j in range(max(0, i-13), i+1)]
    line = np.stack([d['front_line'][ids] for d in history])
    supported = np.stack([(d['front_valid'][ids] >= .8) for d in history])
    line = np.where(supported, line, np.nan)
    side = np.stack([d['front_warm'][ids] - d['front_cold'][ids] for d in history])
    side = np.where(supported, side, np.nan)
    def mean(a):
        n = np.isfinite(a).sum(0)
        return np.divide(np.nansum(a, axis=0), n, out=np.full(a.shape[1], np.nan), where=n > 0)
    m7 = mean(line[-7:]); m14 = mean(line)
    std = np.sqrt(np.maximum(0, mean(line[-7:]**2)-m7**2))
    change1 = line[-1]-line[-2] if len(line)>1 else np.full(len(ids), np.nan)
    change7 = line[-1]-line[-8] if len(line)>7 else np.full(len(ids), np.nan)
    return np.column_stack([side[-1], m7, m14, std, change1, change7,
                            mean(side[-7:]), supported[-7:].mean(0)]).astype('f4')


def prepare(args):
    folder = args.output / 'features'; folder.mkdir(parents=True, exist_ok=True)
    marker = folder / 'ready.json'
    if marker.exists(): return
    base_day = np.load(args.features/'day.npy', mmap_mode='r')
    cells = np.load(args.features/'cell.npy', mmap_mode='r')
    loader = Daily(args.daily)
    extra = open_memmap(folder/'dynamic.npy', mode='w+', dtype='f4', shape=(len(base_day),8))
    targets = [open_memmap(folder/f'y-h{h}.npy', mode='w+', dtype='f4', shape=(len(base_day),)) for h in [1,2,3]]
    for i in np.unique(base_day):
        idx = np.flatnonzero(base_day==i); ids = cells[idx]
        extra[idx] = dynamics(loader, int(i)-5, ids)
        for h, target in enumerate(targets, 1):
            j = int(i)+h-1
            if j >= len(DAYS): target[idx] = np.nan; continue
            d = loader.get(j); target[idx] = np.where(d['presence'][ids]>0, d['effort'][ids], np.nan)
        if i % 30 == 0: print('features', DAYS[i], flush=True)
    extra.flush()
    for a in targets: a.flush()
    original = np.load(args.features/'y.npy', mmap_mode='r')
    if not np.array_equal(targets[0], original, equal_nan=True): raise ValueError('h1 target does not reproduce original')
    write(marker, {'rows':len(base_day), 'extra_names':EXTRA_NAMES, 'h1_original_reproduced':True,
                   'max_input_day_rule':'base_day-5', 'target_day_rule':'base_day+h-1'})


def regions(cell):
    lon = -179.5+cell%360; lat = -89.5+cell//360
    z = np.where((lon>=120)|(lon < -70),2,np.where(lon<20,4,6))+(lat<0)
    return np.where(lat>=60,0,np.where(lat<=-60,1,z))


def matched_shuffle(x, day, cell, seed):
    out = x.copy(); cols = [25,26,27,*range(28,35)]  # support fraction stays in place
    mask = np.isfinite(x[:,cols]); pattern = (mask * (1 << np.arange(len(cols)))).sum(1)
    coverage = np.minimum(9, (np.nan_to_num(x[:,24])*10).astype(int))
    keys = (((day.astype('i8')*8+regions(cell))*10+coverage)*1024+pattern)
    order = np.argsort(keys, kind='stable'); bounds = np.r_[0,np.flatnonzero(np.diff(keys[order]))+1,len(order)]
    rng = np.random.default_rng(seed); changed = 0
    for a,b in zip(bounds[:-1],bounds[1:]):
        ids = order[a:b]; donor = rng.permutation(ids)
        out[np.ix_(ids,cols)] = x[np.ix_(donor,cols)]
        changed += int(np.any(np.nan_to_num(x[np.ix_(ids,cols)]) != np.nan_to_num(out[np.ix_(ids,cols)]),axis=1).sum())
    fixed = [*range(25),35]
    if not np.array_equal(x[:,fixed],out[:,fixed],equal_nan=True): raise ValueError('Control changed non-front data')
    if not np.array_equal(np.isfinite(x[:,cols]),np.isfinite(out[:,cols])): raise ValueError('Control changed missingness')
    return out, {'rows':len(x), 'changed_rows':changed, 'strata':len(bounds)-1,
                 'non_front_and_support_preserved':True}


def baseline(x):
    weights = x[:,[2,5,8]]; val = np.expm1(x[:,[0,3,6]])
    return {'persistence':np.expm1(x[:,0]), 'mean30':np.expm1(x[:,13]),
            'mean3':np.divide((weights*val).sum(1),weights.sum(1),out=np.zeros(len(x)),where=weights.sum(1)>0)}


def model(kind, logged, seed, lgb):
    if kind=='spline':
        return make_pipeline(SimpleImputer(strategy='median',keep_empty_features=True),
            SplineTransformer(n_knots=5,degree=3,extrapolation='constant',include_bias=False),
            StandardScaler(),Ridge(alpha=10,solver='lsqr',tol=1e-5))
    if kind=='rf':
        return make_pipeline(SimpleImputer(strategy='median',keep_empty_features=True),
            RandomForestRegressor(n_estimators=60,min_samples_leaf=20,max_depth=18,
                                  max_features=.8,n_jobs=4,random_state=seed))
    return lgb.LGBMRegressor(n_estimators=200,num_leaves=31,learning_rate=.05,min_child_samples=50,
        objective='regression' if logged else 'regression_l1',reg_lambda=1,n_jobs=4,
        random_state=seed,verbosity=-1,deterministic=True,force_col_wise=True)


def predict(m, x, logged=False):
    p = m.predict(x)
    return np.maximum(0, np.expm1(np.minimum(p,20)) if logged else p).astype('f4')


def week_ci(days, sums, counts):
    weeks = [date.fromisoformat(str(DAYS[d])).isocalendar()[:2] for d in days]
    _, idx = np.unique(weeks, axis=0, return_inverse=True)
    s = np.bincount(idx,weights=sums); n = np.bincount(idx,weights=counts)
    draw = np.random.default_rng(42).integers(0,len(s),size=(1000,len(s)))
    boot = s[draw].sum(1)/n[draw].sum(1)
    return {'point':float(np.sum(sums)/np.sum(counts)), 'ci95':np.quantile(boot,[.025,.975]).tolist(),
            'n_iso_weeks':len(s), 'bootstrap_replicates':1000, 'seed':42}


def evaluate(pred, truth, days, cell):
    metrics = {}; daily = {}; unique = np.unique(days); known=np.isfinite(truth)
    for name,p in pred.items():
        if not np.isfinite(p).all(): raise ValueError('Nonfinite predictions '+name)
        err = p[known].astype('f8')-truth[known]
        metrics[name] = {'mae':float(np.abs(err).mean()), 'rmse':float(np.sqrt(np.mean(err**2))),
                         'log_rmse':float(np.sqrt(np.mean((np.log1p(p[known])-np.log1p(truth[known]))**2))), 'n':int(known.sum())}
        full_err=np.abs(p.astype('f8')-truth)
        daily[name] = [{'day':int(d), 'n':int(((days==d)&known).sum()),
                        'abs_sum':float(np.nansum(full_err[days==d]))} for d in unique]
    return metrics,daily


def run_fold(args, h, seed, fold, lgb):
    q, train_end, valid_end, test_end = fold
    dest = args.output/f'h{h}-s{seed}-{q}';dest.mkdir(exist_ok=True)
    if (dest/'results.json').exists(): print('reuse',dest.name,flush=True);return
    rng = np.random.default_rng(seed)
    x = np.load(args.features/'x.npy',mmap_mode='r'); extra = np.load(args.output/'features/dynamic.npy',mmap_mode='r')
    y = np.load(args.output/f'features/y-h{h}.npy',mmap_mode='r')
    day0 = np.load(args.features/'day.npy',mmap_mode='r');cell = np.load(args.features/'cell.npy',mmap_mode='r')
    day = np.array(day0,dtype='i4')+h-1; dates = DAYS[np.minimum(day,365)]
    cutoff = str(np.datetime64(train_end)-np.timedelta64(h+3,'D'))
    vcut = str(np.datetime64(valid_end)-np.timedelta64(h+3,'D'))
    tr_all = np.flatnonzero((dates<=cutoff)&np.isfinite(y)&(day<366))
    tr = np.sort(rng.choice(tr_all,min(args.train_cap,len(tr_all)),replace=False))
    va = np.flatnonzero((dates>train_end)&(dates<=vcut)&np.isfinite(y)&(day<366))
    te = np.flatnonzero((dates>valid_end)&(dates<=test_end)&(day<366))
    def inputs(ids):
        a = np.column_stack([x[ids],extra[ids]]).astype('f4')
        a[:,19]=np.sin(2*np.pi*day[ids]/366);a[:,20]=np.cos(2*np.pi*day[ids]/366)
        return a
    X,V,T = inputs(tr),inputs(va),inputs(te); target=np.array(y[tr]);vy=np.array(y[va]);truth=np.array(y[te])
    pv,pt=baseline(V),baseline(T); validation={}; fitting=[]; shuffled=[]
    def fit_store(name,m,xx,yy,n,logged=False,vs=None,ts=None):
        print(dest.name,name,'train',len(xx),flush=True)
        m.fit(xx[:,:n],np.log1p(yy) if logged else yy)
        pv[name]=predict(m,(V if vs is None else vs)[:,:n],logged)
        pt[name]=predict(m,(T if ts is None else ts)[:,:n],logged)
        joblib.dump({'model':m,'logged':logged,'features':n},dest/(name+'.joblib'))
        fitting.append({'name':name,'rows':len(xx),'features':n});return m
    for kind in ['lgb','spline']:
        for group,n in [('activity',21),('coverage',25),('static',28),('dynamic',36)]:
            for logged in ([False,True] if kind=='lgb' else [False]):
                name=f'{kind}_{group}'+('_log' if logged else '_raw')
                fit_store(name,model(kind,logged,seed,lgb),X,target,n,logged)
    fit_store('rf_static_log',model('rf',True,seed,lgb),X,target,28,True)
    # Train-only environmental response bins: 2C SST bins x line fraction bins.
    def bins(a):
        temp=np.clip(np.nan_to_num(a[:,21],nan=-10)//2+5,0,30).astype(int)
        front=np.digitize(np.nan_to_num(a[:,25],nan=-1),[-.5,.001,.01,.05,.1])
        return temp*6+front
    keys=bins(X);cnt=np.bincount(keys,minlength=186);sums=np.bincount(keys,weights=target,minlength=186)
    table=np.divide(sums,cnt,out=np.full(186,float(target.mean())),where=cnt>=30)
    pv['environment_bins']=table[bins(V)].astype('f4');pt['environment_bins']=table[bins(T)].astype('f4')
    sums=np.bincount(cell[tr],weights=target,minlength=64800);cnt=np.bincount(cell[tr],minlength=64800)
    climate=np.divide(sums,cnt,out=np.full(64800,float(target.mean())),where=cnt>0)
    pv['cell_mean']=climate[cell[va]].astype('f4');pt['cell_mean']=climate[cell[te]].astype('f4')
    # Matched negative control; masks and support history stay fixed.
    SX,rx=matched_shuffle(X,day[tr],cell[tr],seed)
    SV,rv=matched_shuffle(V,day[va],cell[va],seed+1)
    ST,rt=matched_shuffle(T,day[te],cell[te],seed+2)
    fit_store('lgb_dynamic_shuffled_raw',model('lgb',False,seed,lgb),SX,target,36,vs=SV,ts=ST)
    shuffled.append({'train':rx,'validation':rv,'test':rt});del SX
    # OOF activity predictions: base learners never fit a residual row's label.
    days_tr=day[tr]; start=int(days_tr.min()); end=int(days_tr.max())
    edges=np.unique(np.linspace(start+14,end+1,4,dtype=int)); oof=np.full(len(tr),np.nan,dtype='f4');oof_checks=[]
    for a,b in zip(edges[:-1],edges[1:]):
        past=np.flatnonzero(days_tr<=a-h-4);future=np.flatnonzero((days_tr>=a)&(days_tr<b))
        if not len(past) or not len(future):continue
        base=model('lgb',False,seed,lgb);base.fit(X[past,:21],target[past]);oof[future]=predict(base,X[future,:21])
        check={'train_max_target_day':int(days_tr[past].max()),'first_predicted_target_day':int(days_tr[future].min()),'rows':len(future)}
        if check['train_max_target_day']>check['first_predicted_target_day']-h-4:raise ValueError('OOF temporal leakage')
        oof_checks.append(check);fitting.append({'name':'oof_activity','rows':len(past),'features':21})
    ids=np.flatnonzero(np.isfinite(oof));resid=target[ids]-oof[ids];R=X[ids];residual_alphas={}
    for group,n in [('coverage',25),('static',28),('dynamic',36)]:
        fit_store('direct_oof_'+group,model('lgb',False,seed,lgb),R,target[ids],n)
        m=model('lgb',False,seed,lgb);m.fit(R[:,:n],resid)
        rv0=m.predict(V[:,:n]);rt0=m.predict(T[:,:n]);basev=pv['lgb_activity_raw'];baset=pt['lgb_activity_raw']
        alpha=min([0,.25,.5,1],key=lambda z:np.abs(np.maximum(0,basev+z*rv0)-vy).mean())
        name='residual_'+group;pv[name]=np.maximum(0,basev+alpha*rv0).astype('f4');pt[name]=np.maximum(0,baset+alpha*rt0).astype('f4')
        residual_alphas[name]=alpha;fitting.append({'name':name,'rows':len(ids),'features':n})
        joblib.dump({'model':m,'alpha':alpha,'features':n,'baseline':'lgb_activity_raw'},dest/(name+'.joblib'))
    SR,sr=matched_shuffle(R,day[tr[ids]],cell[tr[ids]],seed)
    m=model('lgb',False,seed,lgb);m.fit(SR,resid);vv=m.predict(SV);tt=m.predict(ST)
    alpha=min([0,.25,.5,1],key=lambda z:np.abs(np.maximum(0,pv['lgb_activity_raw']+z*vv)-vy).mean())
    pv['residual_dynamic_shuffled']=np.maximum(0,pv['lgb_activity_raw']+alpha*vv).astype('f4')
    pt['residual_dynamic_shuffled']=np.maximum(0,pt['lgb_activity_raw']+alpha*tt).astype('f4')
    residual_alphas['residual_dynamic_shuffled']=alpha
    fitting.append({'name':'residual_dynamic_shuffled','rows':len(ids),'features':36});del SR,R,SV,ST
    validation={name:float(np.abs(p-vy).mean()) for name,p in pv.items()}
    baseline_pool=['persistence','mean3','mean30','cell_mean','lgb_activity_raw','lgb_activity_log',
                   'lgb_coverage_raw','lgb_coverage_log','spline_activity_raw','spline_coverage_raw']
    candidate_pool=['lgb_dynamic_raw','lgb_dynamic_log','spline_dynamic_raw','residual_dynamic']
    selection={'baseline':min(baseline_pool,key=lambda k:(validation[k],k)),
               'candidate':min(candidate_pool,key=lambda k:(validation[k],k)),
               'validation_mae':validation,'residual_alphas':residual_alphas}
    lock=dest/'selection-frozen.json'
    if lock.exists() and json.loads(lock.read_text(encoding='utf-8'))!=selection:raise ValueError('Frozen selection changed')
    write(lock,selection)
    metrics,daily=evaluate(pt,truth,day[te],cell[te])
    np.savez_compressed(dest/'predictions.npz',day=day[te],cell=cell[te],row=te,truth=truth,**pt)
    # Common candidate sets for every method, using the pre-existing 12 reference circles.
    areas={'east_china':(124,30),'japan':(145,38),'north_sea':(3,56),'california':(-125,35),
           'nw_atlantic':(-65,43),'peru':(-80,-10),'chile':(-75,-35),'patagonia':(-58,-45),
           'benguela':(12,-28),'arabian':(65,18),'west_australia':(113,-28),'new_zealand':(175,-42)}
    lon=-179.5+cell[te]%360;lat=-89.5+cell[te]//360;circles=[]
    for area,(cx,cy) in areas.items():
        z=np.sin(np.deg2rad(lat-cy)/2)**2+np.cos(np.deg2rad(lat))*np.cos(np.deg2rad(cy))*np.sin(np.deg2rad(lon-cx)/2)**2
        distance=12742*np.arcsin(np.sqrt(np.clip(z,0,1)))
        for d in np.unique(day[te]):
            local=np.flatnonzero((day[te]==d)&(distance<=500))
            if len(local)<2:continue
            observed=local[np.isfinite(truth[local])]
            row={'day':int(d),'area':area,'n_candidates':len(local),'n_observed_candidates':len(observed),'loss':{}}
            if len(observed)<2:
                row['status']='fewer_than_two_observed';circles.append(row);continue
            picks={name:local[np.lexsort((cell[te][local],-p[local]))[0]] for name,p in pt.items()}
            if any(not np.isfinite(truth[pick]) for pick in picks.values()):
                row['status']='unobserved_selection';circles.append(row);continue
            best=float(truth[observed].max());row['status']='paired'
            for name,p in pt.items():
                pick=picks[name];row['loss'][name]=best-float(truth[pick])
            circles.append(row)
    write(dest/'results.json',{'horizon':h,'seed':seed,'quarter':q,'train_available':len(tr_all),'train_used':len(tr),
        'validation_n':len(va),'test_candidates':len(te),'test_n':int(np.isfinite(truth).sum()),'train_label_end':cutoff,'validation_label_end':vcut,
        'test_start':str(DAYS[day[te].min()]),'selection':selection,'metrics':metrics,'daily':daily,
        'fitting':fitting,'oof_checks':oof_checks,'shuffle':shuffled,'circles':circles,
        'circle_scope':'all prior-supported candidates; shared evaluation only if every method selects an observed target; best is best observed only'})
    print('COMPLETE',dest.name,'selected',selection['candidate'],selection['baseline'],flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--features',type=Path,default=Path('outputs/global-forecast-20261204/run1'))
    p.add_argument('--daily',type=Path,default=Path('outputs/global-ocean-20261204'))
    p.add_argument('--output',type=Path,default=Path('outputs/experiments/method-improvement-20261205/run1'))
    p.add_argument('--deps',type=Path,default=Path('outputs/experiments/method-improvement-20261205/deps'))
    p.add_argument('--train-cap',type=int,default=150000)
    p.add_argument('--secondary',action='store_true');args=p.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    sys.path.insert(0,str(args.deps.resolve()));import lightgbm as lgb
    protocol=Path('docs/research/method-improvement-experiment-protocol-2026-12-05.md')
    contract={'code':sha(__file__),'protocol':sha(protocol),'train_cap':args.train_cap,
              'input':{name:sha(args.features/name) for name in ['x.npy','y.npy','day.npy','cell.npy']},
              'numpy':np.__version__,'lightgbm':lgb.__version__}
    lock=args.output/'contract.json'
    if lock.exists() and json.loads(lock.read_text())!=contract:raise ValueError('Contract changed; use a new output directory')
    write(lock,contract);prepare(args)
    tasks=[(1,42)] if not args.secondary else [(1,2026),(2,42),(3,42)]
    with threadpool_limits(limits=4):
        for h,seed in tasks:
            for fold in FOLDS:
                write(args.output/'status.json',{'stage':'running','horizon':h,'seed':seed,'quarter':fold[0],
                     'updated_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())})
                run_fold(args,h,seed,fold,lgb)
    write(args.output/'status.json',{'stage':'secondary_complete' if args.secondary else 'primary_complete',
          'updated_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())})


if __name__=='__main__': main()
