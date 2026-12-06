"""One-question summaries and controlled associations for native global front data."""
import argparse
from datetime import date
import json
from pathlib import Path
import time

import numpy as np
from scipy.stats import f as f_dist,t as t_dist
from build_front_relationship_data import DAYS,DISTANCE,STRENGTH

NAMES=['global','north_polar','south_polar','north_pacific_band','south_pacific_band','north_atlantic_band','south_atlantic_band','north_indian_band','south_indian_band']


def bin_ids(x,edges):return np.minimum(len(edges)-2,np.searchsorted(edges,x,side='right')-1)


def matched(ids,which,effort,hours,areas,zone):
    """Equal-weight local pairs; absent groups remain absent."""
    selected=which>=0;ids=ids[selected];which=which[selected]
    e,h,a,z=effort[selected],hours[selected],areas[selected],zone[selected]
    if not len(ids):return np.zeros((9,4))
    u,inv=np.unique(ids,return_inverse=True);m=len(u);key=inv*2+which
    n=np.bincount(key,minlength=m*2).reshape(m,2)
    es=np.bincount(key,weights=e,minlength=m*2).reshape(m,2)
    hs=np.bincount(key,weights=h,minlength=m*2).reshape(m,2)
    ar=np.bincount(key,weights=a,minlength=m*2).reshape(m,2)
    zs=np.bincount(inv,weights=z,minlength=m)/np.maximum(1,n.sum(1))
    ok=(n>=3).all(1)&(hs>0).all(1)&(ar>0).all(1)
    with np.errstate(divide='ignore',invalid='ignore'):
        share=(es[:,1]/hs[:,1]-es[:,0]/hs[:,0])*100
        density=np.log1p(es[:,1]*100/ar[:,1])-np.log1p(es[:,0]*100/ar[:,0])
    result=np.zeros((9,4))
    for j in range(9):
        use=ok if j==0 else ok&(np.rint(zs).astype(int)==j-1)
        result[j]=[use.sum(),share[use].sum(),density[use].sum(),n[use].sum()]
    return result


def reduce_data(root,out):
    stats={k:np.zeros((366,9,n,6)) for k,n in [('distance',6),('side',4),('strength',6)]}
    pairs={k:np.zeros((366,9,4)) for k in ['warm_minus_cold','near_minus_far','strong_minus_weak']}
    samples={k:[] for k in ['day','id','zone','effort','hours','area','sst','distance','side','strength','history','history_support']}
    hist_sum=np.zeros(25920000,dtype='f4');hist_count=np.zeros(25920000,dtype='u1');history=[]
    totals=[]
    for d,day in enumerate(DAYS):
        for _ in range(240):
            if (root/'daily'/f'{day}.json').exists():break
            time.sleep(2)
        with np.load(root/'daily'/f'{day}.npz') as f:a={k:f[k] for k in f.files}
        n=len(a['id']);rng=np.random.default_rng(9042+d);take=rng.choice(n,min(n,5000),replace=False);ids=a['id'][take]
        for k in samples:
            if k=='day':v=np.full(len(take),d,dtype='i2')
            elif k=='history':v=np.divide(np.maximum(0,hist_sum[ids]),hist_count[ids],out=np.zeros(len(ids),dtype='f4'),where=hist_count[ids]>0)
            elif k=='history_support':v=hist_count[ids].astype('f4')/7
            else:v=a[k][take]
            samples[k].append(v)
        if len(history)==7:
            old_ids,old_e=history.pop(0);hist_sum[old_ids]-=old_e;hist_count[old_ids]-=1
            hist_sum[hist_count==0]=0
        hist_sum[a['id']]+=a['effort'];hist_count[a['id']]+=1;history.append((a['id'],a['effort']))
        distance=bin_ids(a['distance'],DISTANCE);bg_distance=bin_ids(a['bg_distance'],DISTANCE)
        strength=bin_ids(a['strength'],STRENGTH);bg_strength=bin_ids(a['bg_strength'],STRENGTH)
        for kind,bins,bg_bins,size in [('distance',distance,bg_distance,6),('side',a['side'],a['bg_side'],4),('strength',strength,bg_strength,6)]:
            valid=np.isfinite(a['distance']);bvalid=np.isfinite(a['bg_distance'])
            if kind=='strength':valid&=(a['distance']<=50)&np.isfinite(a['strength']);bvalid&=(a['bg_distance']<=50)&np.isfinite(a['bg_strength'])
            for j in range(9):
                use=valid if j==0 else valid&(a['zone']==j-1);bg=bvalid if j==0 else bvalid&(a['bg_zone']==j-1)
                for col,weights in [(0,a['effort']),(1,a['hours']),(2,a['area']),(3,np.ones(n))]:stats[kind][d,j,:,col]=np.bincount(bins[use],weights=weights[use],minlength=size)
                stats[kind][d,j,:,4]=np.bincount(bg_bins[bg],weights=a['bg_area'][bg],minlength=size)
                stats[kind][d,j,:,5]=np.bincount(bg_bins[bg],minlength=size)
        ids=a['id'];cell=(ids//7200//20)*360+(ids%7200//20)
        which=np.where(a['side']==1,0,np.where(a['side']==2,1,-1))
        pairs['warm_minus_cold'][d]=matched(cell,which,a['effort'],a['hours'],a['area'],a['zone'])
        cell2=(ids//7200//40)*180+(ids%7200//40)
        which=np.where((a['distance']>=50)&(a['distance']<100),0,np.where(a['distance']<25,1,-1))
        pairs['near_minus_far'][d]=matched(cell2,which,a['effort'],a['hours'],a['area'],a['zone'])
        which=np.where((a['distance']<=50)&np.isfinite(a['strength']),np.where(a['strength']<1,0,np.where(a['strength']>=2,1,-1)),-1)
        pairs['strong_minus_weak'][d]=matched(cell*6+distance,which,a['effort'],a['hours'],a['area'],a['zone'])
        totals.append({'day':day,'cells':n,'fishing_hours':float(a['effort'].astype('f8').sum()),'presence_hours':float(a['hours'].astype('f8').sum())})
        if (d+1)%30==0:print('reduced',d+1,flush=True)
    np.savez_compressed(out/'sufficient-statistics.npz',**{**stats,**pairs})
    np.savez_compressed(out/'regression-sample.npz',**{k:np.concatenate(v) for k,v in samples.items()})
    (out/'native-totals.json').write_text(json.dumps(totals,indent=2),encoding='utf8')


def weeks(days):
    values=[date.fromisoformat(DAYS[int(d)]).isocalendar()[:2] for d in days]
    return np.unique(values,axis=0,return_inverse=True)[1]


def interval(values):
    x=np.asarray(values);x=x[np.isfinite(x)]
    return [float(v) for v in np.quantile(x,[.025,.975])] if len(x) else [None,None]


def number(value):return float(value) if np.isfinite(value) else None


def aggregate_ci(rows,days,kind):
    w=weeks(days);nw=w.max()+1
    grouped=np.stack([rows[w==i].sum(0) for i in range(nw)])
    counts=np.random.default_rng(42).multinomial(nw,np.full(nw,1/nw),size=1000)
    boot=np.einsum('rw,wbc->rbc',counts,grouped);total=rows.sum(0)
    def metrics(v):
        with np.errstate(divide='ignore',invalid='ignore'):
            concentration=(v[...,0]/v[...,0].sum(axis=-1,keepdims=True))/(v[...,4]/v[...,4].sum(axis=-1,keepdims=True))
            presence=(v[...,1]/v[...,1].sum(axis=-1,keepdims=True))/(v[...,4]/v[...,4].sum(axis=-1,keepdims=True))
            share=v[...,0]/v[...,1]*100
            density=v[...,0]/v[...,2]*100
        return {'area_concentration':concentration,'presence_concentration':presence,'activity_share_pp':share,'observed_density_h_per_100km2':density}
    point=metrics(total);b=metrics(boot)
    return {'weeks':int(nw),'bins':[{'index':i,'native_observed_cells':int(total[i,3]),'background_samples':int(total[i,5]),
        'fishing_hours':float(total[i,0]),'presence_hours':float(total[i,1]),'observed_area_km2_days':float(total[i,2]),'estimated_environment_area_km2_days':float(total[i,4]),
        **{k:{'point':number(v[i]),'ci95':interval(b[k][:,i]),'valid_bootstrap_replicates':int(np.isfinite(b[k][:,i]).sum())} for k,v in point.items()}} for i in range(total.shape[0])]}


def pair_ci(rows,days):
    w=weeks(days);nw=w.max()+1;g=np.stack([rows[w==i].sum(0) for i in range(nw)])
    counts=np.random.default_rng(42).multinomial(nw,np.full(nw,1/nw),size=1000);boot=counts@g;total=rows.sum(0)
    if not total[0]:return {'pairs':0,'status':'insufficient_support'}
    with np.errstate(divide='ignore',invalid='ignore'):
        return {'pairs':int(total[0]),'native_observations':int(total[3]),'weeks':int(nw),
                'activity_share_difference_pp':{'point':float(total[1]/total[0]),'ci95':interval(boot[:,1]/boot[:,0])},
                'log1p_density_difference':{'point':float(total[2]/total[0]),'ci95':interval(boot[:,2]/boot[:,0])}}


def demean(matrix,groups,tolerance=1e-7):
    out=np.asarray(matrix,dtype='f8').copy();enc=[]
    for group in groups:
        _,inv=np.unique(group,return_inverse=True);count=np.bincount(inv);enc.append((inv,count))
    for it in range(160):
        largest=0.
        for inv,count in enc:
            for col in range(out.shape[1]):
                mean=np.bincount(inv,weights=out[:,col],minlength=len(count))/count
                largest=max(largest,float(np.max(np.abs(mean))));out[:,col]-=mean[inv]
        if largest<tolerance:return out,it+1,largest
    raise ValueError(f'Fixed effects did not converge: {largest}')


def cluster_meat(scores,group):
    _,inv=np.unique(group,return_inverse=True);g=int(inv.max())+1
    sums=np.column_stack([np.bincount(inv,weights=scores[:,j],minlength=g) for j in range(scores.shape[1])])
    return sums.T@sums*g/max(1,g-1),g


def fit_adjusted(a,kind,mask,position_pixels=20):
    d=a['distance'];s=a['strength'];side=a['side'];valid=mask&np.isfinite(d)
    if kind=='side':valid&=np.isin(side,[1,2])&np.isfinite(s)
    if kind=='strength':valid&=(d<=50)&np.isfinite(s)
    if valid.sum()<500:return {'status':'insufficient_support','n':int(valid.sum())}
    dist=bin_ids(d[valid],DISTANCE);strength=bin_ids(s[valid],STRENGTH);terms=[];names=[]
    if kind=='distance':
        for v in [0,1,2,4,5]:terms.append((dist==v).astype(float));names.append(f'distance_bin_{v}_vs_3')
    elif kind=='side':terms.append((side[valid]==2).astype(float));names.append('warm_minus_cold')
    else:
        for v in [0,1,3,4,5]:terms.append((strength==v).astype(float));names.append(f'strength_bin_{v}_vs_2')
    primary=len(terms)
    if kind!='distance':
        for v in [0,1,2,4,5]:terms.append((dist==v).astype(float));names.append(f'control_distance_{v}')
    if kind=='side':terms.append(np.log1p(s[valid]));names.append('control_log_strength')
    area=a['area'][valid];temp=a['sst'][valid]/10
    controls=[temp,temp**2,np.log1p(a['hours'][valid]),np.log(area),
              np.log1p(a['history'][valid]*100/area),a['history_support'][valid]]
    terms.extend(controls);names.extend(['sst','sst_squared','log_presence','log_area','log_history_density','history_support'])
    x=np.column_stack(terms);y=np.column_stack([np.log1p(a['effort'][valid]*100/area),a['effort'][valid]/a['hours'][valid]*100])
    day=a['day'][valid];ids=a['id'][valid];month=np.array([int(s[5:7])-1 for s in DAYS])[day]
    cell=(ids//7200//position_pixels)*(7200//position_pixels)+(ids%7200//position_pixels);cellmonth=cell*12+month
    transformed,iterations,convergence=demean(np.column_stack([y,x]),[cellmonth,day])
    y=transformed[:,:2];x=transformed[:,2:];keep=np.std(x,axis=0)>1e-9
    if not keep[:primary].any():return {'status':'no_within_group_variation','n':len(day)}
    kept=np.flatnonzero(keep);x=x[:,keep];inverse=np.linalg.pinv(x.T@x);beta=inverse@x.T@y
    spatial=(ids//7200//100)*72+(ids%7200//100);week=weeks(day)
    both=spatial.astype('i8')*100+week;df=min(len(np.unique(spatial)),len(np.unique(week)))-1
    if df<5:return {'status':'insufficient_clusters','n':len(day),'df':df}
    critical=t_dist.ppf(.975,df);out={}
    primary_positions=np.flatnonzero(kept<primary)
    for outcome in range(2):
        residual=y[:,outcome]-x@beta[:,outcome];scores=x*residual[:,None]
        m1,g1=cluster_meat(scores,spatial);m2,g2=cluster_meat(scores,week);m12,g12=cluster_meat(scores,both)
        cov=inverse@(m1+m2-m12)@inverse
        cov=(cov+cov.T)/2;ev,vec=np.linalg.eigh(cov);negative=int((ev<0).sum())
        if negative:cov=(vec*np.maximum(ev,0))@vec.T
        subset=cov[np.ix_(primary_positions,primary_positions)];b=beta[primary_positions,outcome]
        rank=int(np.linalg.matrix_rank(subset));wald=float(b@np.linalg.pinv(subset)@b/max(rank,1));p=float(f_dist.sf(wald,rank,df)) if rank else 1.
        coefficients={}
        for j,k in enumerate(kept):
            if k>=primary:continue
            point=float(beta[j,outcome]);se=float(np.sqrt(max(0,cov[j,j])));pv=float(2*t_dist.sf(abs(point/se),df)) if se else 1.
            coefficients[names[k]]={'point':point,'ci95':[point-critical*se,point+critical*se],'p':pv}
        out[['log1p_density','activity_share_pp'][outcome]]={'coefficients':coefficients,'omnibus_F':wald,'omnibus_df':[rank,df],'omnibus_p':p,'negative_covariance_eigenvalues_clipped':negative}
    return {'status':'estimated','n':len(day),'days':int(len(np.unique(day))),'position_month_groups':int(len(np.unique(cellmonth))),'position_fixed_effect_deg':position_pixels*.05,
            'spatial_clusters_5deg':int(g1),'iso_week_clusters':int(g2),'iterations':iterations,'demeaning_max_correction':convergence,
            'controls':names[primary:],'outcomes':out}


def bh(values):
    v=np.array(values,dtype=float);order=np.argsort(v);adjust=np.minimum.accumulate((v[order]*len(v)/np.arange(1,len(v)+1))[::-1])[::-1]
    out=np.empty(len(v));out[order]=np.minimum(1,adjust);return out.tolist()


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('native',type=Path);p.add_argument('output',type=Path);p.add_argument('--reduce-only',action='store_true');a=p.parse_args();a.output.mkdir(parents=True,exist_ok=True)
    if not (a.output/'regression-sample.npz').exists():reduce_data(a.native,a.output)
    if a.reduce_only:return
    stats=np.load(a.output/'sufficient-statistics.npz');days=np.arange(366)
    subsets={'annual':days,'Q1':days[:91],'Q2':days[91:182],'Q3':days[182:274],'Q4':days[274:],'Apr_Dec':days[91:]}
    summaries={}
    for period,selected in subsets.items():
        summaries[period]={}
        for j,name in enumerate(NAMES):
            summaries[period][name]={k:aggregate_ci(stats[k][selected,j],selected,k) for k in ['distance','side','strength']}
            summaries[period][name]['matched']={k:pair_ci(stats[k][selected,j],selected) for k in ['warm_minus_cold','near_minus_far','strong_minus_weak']}
    (a.output/'descriptive-results.json').write_text(json.dumps(summaries,indent=2,ensure_ascii=False,allow_nan=False),encoding='utf8')
    with np.load(a.output/'regression-sample.npz') as f:sample={k:f[k] for k in f.files}
    fits={}
    for period in ['annual','Q1','Apr_Dec','Q2','Q3','Q4']:
        mask=np.isin(sample['day'],subsets[period]);fits[period]={}
        for kind in ['distance','side','strength']:
            start=time.monotonic();fits[period][kind]=fit_adjusted(sample,kind,mask)
            print('fit',period,kind,fits[period][kind]['status'],round(time.monotonic()-start,1),flush=True)
            (a.output/'adjusted-results.json').write_text(json.dumps(fits,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')
        for outcome in ['log1p_density','activity_share_pp']:
            available=[k for k,v in fits[period].items() if v['status']=='estimated']
            adjusted=bh([fits[period][k]['outcomes'][outcome]['omnibus_p'] for k in available])
            for k,q in zip(available,adjusted):fits[period][k]['outcomes'][outcome]['omnibus_BH_q']=q
    (a.output/'adjusted-results.json').write_text(json.dumps(fits,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')
    print('done',flush=True)


if __name__=='__main__':main()
