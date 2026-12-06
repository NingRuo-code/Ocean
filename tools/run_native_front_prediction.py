"""Fixed 24-fit temporal benchmark of native front representations."""
import argparse
from collections import OrderedDict
from datetime import date
import json
from pathlib import Path
import time
import joblib
import lightgbm as lgb
import numpy as np
from sklearn.metrics import average_precision_score
from analyze_front_relationships import weeks
from build_front_relationship_data import DAYS

FEATURES=['lag_effort','lag_presence','lag2_effort','lag2_presence','lag3_effort','lag3_presence',
          'history7_effort','history7_presence','history7_support','history30_effort','history30_presence','history30_support',
          'lon','lat','sin_day','cos_day','sst','log_distance','cold','warm','line','log_strength']
KINDS={'activity':16,'sst':17,'front':22,'front_shuffled':22}
FOLDS=[('Q2','2024-02-29','2024-03-31','2024-06-30'),('Q3','2024-05-31','2024-06-30','2024-09-30'),('Q4','2024-08-31','2024-09-30','2024-12-31')]


def make_data(native,out):
    cache=OrderedDict()
    def get(day):
        if day not in cache:
            with np.load(native/'daily'/f'{DAYS[day]}.npz') as f:cache[day]={k:f[k] for k in ['id','effort','hours','sst','distance','side','strength']}
            if len(cache)>38:cache.popitem(last=False)
        else:cache.move_to_end(day)
        return cache[day]
    def align(a,ids):
        idx=np.searchsorted(a['id'],ids);ok=idx<len(a['id']);ok[ok]&=a['id'][idx[ok]]==ids[ok]
        return idx,ok
    all_x=[];all_y=[];all_day=[];all_cell=[];all_event=[];support=[]
    for d in range(35,366):
        cutoff=d-5;a=get(cutoff);rng=np.random.default_rng(2042+d);take=rng.choice(len(a['id']),min(5000,len(a['id'])),replace=False)
        ids=a['id'][take];features=[]
        for lag in range(3):
            b=get(cutoff-lag);where,ok=align(b,ids)
            for k in ['effort','hours']:
                v=np.full(len(ids),np.nan);v[ok]=np.log1p(b[k][where[ok]]);features.append(v)
        means={}
        for window in [7,30]:
            sums=np.zeros((2,len(ids)));count=np.zeros(len(ids))
            for t in range(cutoff-window+1,cutoff+1):
                b=get(t);where,ok=align(b,ids);count[ok]+=1
                for j,k in enumerate(['effort','hours']):sums[j,ok]+=b[k][where[ok]]
            mean=sums/np.maximum(1,count);means[window]=mean[0]
            features.extend([np.log1p(mean[0]),np.log1p(mean[1]),count/window])
        lon=-179.975+(ids%7200)*.05;lat=-89.975+(ids//7200)*.05
        features.extend([lon,lat,np.full(len(ids),np.sin(2*np.pi*d/366)),np.full(len(ids),np.cos(2*np.pi*d/366)),a['sst'][take],
                         np.log1p(a['distance'][take]),(a['side'][take]==1).astype(float),(a['side'][take]==2).astype(float),
                         (a['side'][take]==3).astype(float),np.log1p(a['strength'][take])])
        b=get(d);where,ok=align(b,ids);y=np.full(len(ids),np.nan);y[ok]=b['effort'][where[ok]]
        event=ok&(y>=means[7]+1)&(y>=means[7]*1.25)
        all_x.append(np.column_stack(features).astype('f4'));all_y.append(y.astype('f4'));all_day.append(np.full(len(ids),d,dtype='i2'));all_cell.append(ids);all_event.append(event)
        support.append({'day':DAYS[d],'candidates':len(ids),'known_future':int(ok.sum()),'increased':int(event.sum())})
        if d%60==0:print('native features',d,flush=True)
    np.savez_compressed(out/'prediction-data.npz',x=np.concatenate(all_x),y=np.concatenate(all_y),day=np.concatenate(all_day),cell=np.concatenate(all_cell),event=np.concatenate(all_event))
    (out/'prediction-support.json').write_text(json.dumps({'features':FEATURES,'input_lag_days':5,'rows':support},indent=2),encoding='utf8')


def shuffled(x,day,cell,seed):
    out=x.copy();group=(cell//7200//40)*180+(cell%7200//40);keys=day.astype('i8')*16200+group
    order=np.argsort(keys,kind='stable');bounds=np.r_[0,np.flatnonzero(np.diff(keys[order]))+1,len(order)]
    rng=np.random.default_rng(seed);changed=0
    for first,last in zip(bounds[:-1],bounds[1:]):
        ids=order[first:last]
        if len(ids)<2:continue
        dest=rng.permutation(ids);out[ids,17:22]=x[dest,17:22];changed+=int(np.any(out[ids,17:22]!=x[ids,17:22],axis=1).sum())
    if not np.array_equal(out[:,:17],x[:,:17],equal_nan=True):raise ValueError('Control altered baseline')
    return out,changed


def summarize(y,p,day,event,event_threshold):
    unique=np.unique(day);daily=[]
    for d in unique:
        use=day==d;daily.append({'day':int(d),'n':int(use.sum()),'abs_sum':float(np.abs(y[use]-p[use]).sum()),
                               'log_sq_sum':float(((np.log1p(y[use])-np.log1p(p[use]))**2).sum())})
    return {'n':len(y),'mae':float(np.abs(y-p).mean()),'log_rmse':float(np.sqrt(((np.log1p(y)-np.log1p(p))**2).mean())),
            'increase_pr_auc':float(average_precision_score(event,p-event_threshold)) if event.any() else None,'event_prevalence':float(event.mean()),'daily':daily}


def gain_ci(baseline,front):
    assert [r['day'] for r in baseline]==[r['day'] for r in front]
    days=np.array([r['day'] for r in front]);w=weeks(days);delta=np.array([b['abs_sum']-f['abs_sum'] for b,f in zip(baseline,front)]);n=np.array([r['n'] for r in front])
    sums=np.bincount(w,weights=delta);counts=np.bincount(w,weights=n);nw=len(sums);draw=np.random.default_rng(42).integers(nw,size=(1000,nw));boot=sums[draw].sum(1)/counts[draw].sum(1)
    return {'point':float(delta.sum()/n.sum()),'ci95':np.quantile(boot,[.025,.975]).tolist(),'weeks':nw,'n':int(n.sum())}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('native',type=Path);p.add_argument('output',type=Path);a=p.parse_args();a.output.mkdir(parents=True,exist_ok=True)
    if not (a.output/'prediction-data.npz').exists():make_data(a.native,a.output)
    with np.load(a.output/'prediction-data.npz') as f:x=f['x'];y=f['y'];day=f['day'];cell=f['cell'];event=f['event']
    results=[];known=np.isfinite(y)
    for fold,train_end,validation_end,test_end in FOLDS:
        ti=DAYS.index(train_end);vi=DAYS.index(validation_end);end=DAYS.index(test_end)
        train=np.flatnonzero(known&(day<=ti-5));validation=np.flatnonzero(known&(day>ti)&(day<=vi-5));test=np.flatnonzero(known&(day>vi)&(day<=end))
        for seed in [42,2026]:
            marker=a.output/f'{fold}-{seed}-scores.json'
            if marker.exists():results.append(json.loads(marker.read_text()));continue
            rng=np.random.default_rng(seed);selected=rng.choice(train,min(len(train),200000),replace=False)
            train_x,changed_train=shuffled(x[selected],day[selected],cell[selected],seed)
            test_x,changed_test=shuffled(x[test],day[test],cell[test],seed)
            result={'fold':fold,'seed':seed,'train_rows':len(selected),'validation_rows':len(validation),'test_rows':len(test),
                    'train_label_end':DAYS[ti-5],'validation_label_end':DAYS[vi-5],'test_start':DAYS[vi+1],
                    'front_shuffled_changed_train':changed_train,'front_shuffled_changed_test':changed_test,'methods':{},'validation':{}}
            predictions={}
            for name,v in [('persistence',np.expm1(x[test,0])),('mean7',np.expm1(x[test,6])),('mean30',np.expm1(x[test,9]))]:predictions[name]=v
            for kind,k in KINDS.items():
                start=time.monotonic();model=lgb.LGBMRegressor(n_estimators=200,num_leaves=31,learning_rate=.05,min_child_samples=50,
                    objective='regression_l1',reg_lambda=1,n_jobs=4,random_state=seed,verbosity=-1,deterministic=True,force_col_wise=True)
                xx=train_x[:,:k] if kind=='front_shuffled' else x[selected,:k]
                model.fit(xx,y[selected]);predictions[kind]=np.maximum(0,model.predict(test_x[:,:k] if kind=='front_shuffled' else x[test,:k])).astype('f4')
                # Validation is recorded, never used to select a model using test outcomes.
                if kind!='front_shuffled':
                    vp=np.maximum(0,model.predict(x[validation,:k]));result['validation'][kind]={'mae':float(np.abs(y[validation]-vp).mean())}
                joblib.dump(model,a.output/f'{fold}-{seed}-{kind}.joblib',compress=3)
                check=np.maximum(0,joblib.load(a.output/f'{fold}-{seed}-{kind}.joblib').predict((test_x if kind=='front_shuffled' else x[test])[:64,:k]))
                np.testing.assert_allclose(check,predictions[kind][:64],rtol=1e-6,atol=1e-6)
                print('fit',fold,seed,kind,round(time.monotonic()-start,2),flush=True)
            event_threshold=np.maximum(np.expm1(x[test,6])+1,np.expm1(x[test,6])*1.25)
            for kind,v in predictions.items():result['methods'][kind]=summarize(y[test],v,day[test],event[test],event_threshold)
            np.savez_compressed(a.output/f'{fold}-{seed}-predictions.npz',truth=y[test],day=day[test],cell=cell[test],event=event[test],**predictions)
            marker.write_text(json.dumps(result,indent=2),encoding='utf8');results.append(result)
    summary={'fits':24,'input_lag_days':5,'features':FEATURES,'fixed_config_no_test_selection':True,
             'lightgbm_version':lgb.__version__,'target':'future apparent fishing hours within a native cell, conditional on observed presence',
             'selection':'all fixed methods reported; no selection based on test scores','by_seed':{}}
    for seed in [42,2026]:
        rows=[r for r in results if r['seed']==seed];methods={}
        for kind in rows[0]['methods']:
            daily=[d for r in rows for d in r['methods'][kind]['daily']];n=sum(d['n'] for d in daily)
            methods[kind]={'n':n,'mae':sum(d['abs_sum'] for d in daily)/n,'log_rmse':float(np.sqrt(sum(d['log_sq_sum'] for d in daily)/n)),'daily':daily}
        predictions=[]
        for r in rows:
            with np.load(a.output/f"{r['fold']}-{seed}-predictions.npz") as f:predictions.append({k:f[k] for k in f.files})
        events=np.concatenate([r['event'] for r in predictions]);threshold=np.concatenate([np.maximum(r['mean7']+1,r['mean7']*1.25) for r in predictions])
        for kind in methods:
            values=np.concatenate([r[kind] for r in predictions]);methods[kind]['increase_pr_auc']=float(average_precision_score(events,values-threshold))
        summary['by_seed'][str(seed)]={'methods':methods,'increase_prevalence':float(events.mean()),'front_gain':gain_ci(methods['sst']['daily'],methods['front']['daily']),
                                    'real_vs_shuffled':gain_ci(methods['front_shuffled']['daily'],methods['front']['daily'])}
    (a.output/'prediction-summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8');print('prediction done',flush=True)


if __name__=='__main__':main()
