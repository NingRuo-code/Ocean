"""Exploratory 3D convolution comparison on frozen future-effort targets."""
import os,sys,json,time,random,hashlib
from pathlib import Path
from collections import OrderedDict
import numpy as np
import torch
from torch import nn
from torch.utils.data import DataLoader,TensorDataset
from run_native_front_prediction import DAYS,FOLDS,summarize,gain_ci
ROOT=Path(__file__).resolve().parent.parent;SRC=ROOT/'outputs/front-relations-20261205/prediction';NATIVE=ROOT/'outputs/front-relations-20261205/native/daily';OUT=ROOT/'outputs/cnn-comparison-20261206';OUT.mkdir(exist_ok=True)
torch.set_num_threads(4)
with np.load(SRC/'prediction-data.npz') as f:x=f['x'];y=f['y'];day=f['day'];cell=f['cell'];event=f['event']
CHANNELS=['log_effort','log_presence','sst','log_distance','log_strength','cold','warm','line']
shape=(len(y),8,3,3,3);patchpath=OUT/'patches.npy'
if not patchpath.exists():
    patch=np.lib.format.open_memmap(patchpath,mode='w+',dtype='float32',shape=shape);cache=OrderedDict()
    def get(d):
        if d not in cache:
            with np.load(NATIVE/f'{DAYS[d]}.npz') as f:cache[d]={k:f[k] for k in ['id','effort','hours','sst','distance','strength','side']}
            if len(cache)>4:cache.popitem(last=False)
        return cache[d]
    for d in np.unique(day):
        rows=np.flatnonzero(day==d);ids=cell[rows];lon=ids%7200;lat=ids//7200
        for lag in range(3):
            a=get(int(d)-5-lag)
            for yi,dy in enumerate([-1,0,1]):
                for xi,dx in enumerate([-1,0,1]):
                    q=(lat+dy)*7200+(lon+dx)%7200;ix=np.searchsorted(a['id'],q);ok=(ix<len(a['id']))&(lat+dy>=0)&(lat+dy<3600);ok[ok]&=a['id'][ix[ok]]==q[ok]
                    vals=np.full((len(rows),8),np.nan,dtype='f4');z=ix[ok];side=a['side'][z]
                    vals[ok]=np.column_stack([np.log1p(a['effort'][z]),np.log1p(a['hours'][z]),a['sst'][z],np.log1p(a['distance'][z]),np.log1p(a['strength'][z]),side==1,side==2,side==3])
                    patch[rows,:,lag,yi,xi]=vals
        if int(d)%30==0:print('patch day',int(d),flush=True)
    patch.flush();(OUT/'patch-ready.json').write_text(json.dumps({'shape':shape,'channels':CHANNELS,'cutoff':'target day minus5','longitude_wrap':True}),encoding='utf8')
if not (OUT/'patch-ready.json').exists():raise RuntimeError('Incomplete patch cache')
patch=np.load(patchpath,mmap_mode='r');known=np.isfinite(y)
# Verify central cells against existing frozen input columns at all three times.
check=np.linspace(0,len(y)-1,2048,dtype=int)
for lag in range(3):
    np.testing.assert_allclose(patch[check,0,lag,1,1],x[check,lag*2],equal_nan=True,rtol=1e-6)
    np.testing.assert_allclose(patch[check,1,lag,1,1],x[check,lag*2+1],equal_nan=True,rtol=1e-6)
np.testing.assert_allclose(patch[check,2,0,1,1],x[check,16],equal_nan=True)

class Net(nn.Module):
    def __init__(self,channels,tab,residual,bias):
        super().__init__();self.residual=residual;self.stem=nn.Conv3d(channels,12,1);self.conv=nn.Sequential(nn.Conv3d(12,12,3,padding=1),nn.ReLU(),nn.Conv3d(12,12,3,padding=1));self.pool=nn.AdaptiveAvgPool3d(1)
        self.head=nn.Sequential(nn.Linear(12+tab,48),nn.ReLU(),nn.Linear(48,1));nn.init.constant_(self.head[-1].bias,bias)
    def forward(self,p,t):
        h=torch.relu(self.stem(p));v=self.conv(h);h=torch.relu(v+h if self.residual else v);return torch.nn.functional.softplus(self.head(torch.cat([self.pool(h).flatten(1),t],1))).squeeze(1)

def prepare(rows,pcs,cols,stats=None):
    a=np.asarray(patch[rows][:,pcs],dtype='f4');b=x[rows][:,cols].copy()
    if stats is None:
        am=np.nanmean(a,axis=(0,2,3,4));ast=np.nanstd(a,axis=(0,2,3,4));bm=np.nanmean(b,axis=0);bst=np.nanstd(b,axis=0);stats=[np.nan_to_num(am),np.maximum(np.nan_to_num(ast,nan=1),.01),np.nan_to_num(bm),np.maximum(np.nan_to_num(bst,nan=1),.01)]
    am,ast,bm,bst=stats;mask=np.isfinite(a).astype('f4');bmask=np.isfinite(b).astype('f4');a=np.nan_to_num((a-am[None,:,None,None,None])/ast[None,:,None,None,None],nan=0,posinf=0,neginf=0);b=np.nan_to_num((b-bm)/bst,nan=0,posinf=0,neginf=0)
    return torch.from_numpy(np.concatenate([np.clip(a,-15,15),mask],axis=1)),torch.from_numpy(np.concatenate([np.clip(b,-15,15),bmask],axis=1)),stats

results=[]
for fold,tr,va,te in FOLDS:
    ti=DAYS.index(tr);vi=DAYS.index(va);end=DAYS.index(te);train=np.flatnonzero(known&(day<=ti-5));valid=np.flatnonzero(known&(day>ti)&(day<=vi-5));test=np.flatnonzero(known&(day>vi)&(day<=end))
    seed=42;selected=np.random.default_rng(seed).choice(train,min(len(train),200000),replace=False)
    with np.load(SRC/f'{fold}-42-predictions.npz') as f:
        np.testing.assert_array_equal(f['truth'],y[test]);np.testing.assert_array_equal(f['cell'],cell[test])
    for front in [False,True]:
        pcs=list(range(8)) if front else [0,1,2];cols=list(range(22 if front else 17))
        ap,bp,stats=prepare(selected,pcs,cols);av,bv,_=prepare(valid,pcs,cols,stats);at,bt,_=prepare(test,pcs,cols,stats)
        for residual in [False,True]:
            name=('res3d' if residual else 'conv3d')+('_front' if front else '_sst');marker=OUT/f'{fold}-{name}.json'
            if marker.exists():results.append(json.loads(marker.read_text()));continue
            torch.manual_seed(seed);np.random.seed(seed);random.seed(seed)
            median=float(np.median(y[selected]));bias=float(np.log(np.expm1(max(median,.1))));model=Net(ap.shape[1],bp.shape[1],residual,bias);opt=torch.optim.Adam(model.parameters(),lr=.001)
            loader=DataLoader(TensorDataset(ap,bp,torch.from_numpy(y[selected])),batch_size=1024,shuffle=True,generator=torch.Generator().manual_seed(seed));best=float('inf');wait=0;history=[];start=time.monotonic()
            def predict(a,b,net=model):
                net.eval();out=[]
                with torch.no_grad():
                    for k in range(0,len(a),4096):out.append(net(a[k:k+4096],b[k:k+4096]).numpy())
                return np.concatenate(out)
            for epoch in range(1,17):
                model.train()
                for aa,bb,yy in loader:opt.zero_grad();loss=torch.abs(model(aa,bb)-yy).mean();loss.backward();torch.nn.utils.clip_grad_norm_(model.parameters(),10);opt.step()
                vp=predict(av,bv);mae=float(np.abs(y[valid]-vp).mean());history.append({'epoch':epoch,'validation_mae':mae});print(f'{fold} {name} epoch{epoch} valMAE={mae:.5f} sec={time.monotonic()-start:.1f}',flush=True)
                if mae<best-1e-5:best=mae;wait=0;torch.save({'state':model.state_dict(),'stats':stats,'epoch':epoch,'channels':pcs,'columns':cols},OUT/f'{fold}-{name}.pt')
                else:wait+=1
                if wait>=4:break
            ck=torch.load(OUT/f'{fold}-{name}.pt',weights_only=False);model.load_state_dict(ck['state']);pred=predict(at,bt).astype('f4');clone=Net(ap.shape[1],bp.shape[1],residual,bias);clone.load_state_dict(ck['state']);clone.eval()
            with torch.no_grad():np.testing.assert_allclose(clone(at[:128],bt[:128]).numpy(),pred[:128],rtol=1e-6,atol=1e-6)
            score=summarize(y[test],pred,day[test],event[test],np.maximum(np.expm1(x[test,6])+1,np.expm1(x[test,6])*1.25));row={'fold':fold,'seed':42,'method':name,'train_rows':len(selected),'validation_rows':len(valid),'selected_epoch':ck['epoch'],'validation_mae':best,'history':history,'seconds':time.monotonic()-start,'score':score}
            np.save(OUT/f'{fold}-{name}-pred.npy',pred);marker.write_text(json.dumps(row,indent=2),encoding='utf8');results.append(row)
        del ap,bp,av,bv,at,bt
old=json.loads((SRC/'prediction-summary.json').read_text(encoding='utf8'))['by_seed']['42'];summary={'kind':'exploratory paper-inspired 3D CNN, not reproduction','seed':42,'fits':12,'channels':CHANNELS,'epochs_max':16,'selection':'validation only, patience4; all four methods reported','input_delay_days':5,'patch':'3x3 native cells over last3 available days; environmental values restricted to AIS-presence cells with missing masks','by_method':{}}
for method in ['conv3d_sst','conv3d_front','res3d_sst','res3d_front']:
    rr=[r for r in results if r['method']==method];daily=[z for r in rr for z in r['score']['daily']];n=sum(z['n'] for z in daily);assert n==400136
    summary['by_method'][method]={'mae':sum(z['abs_sum'] for z in daily)/n,'gain_vs_lgb_sst':gain_ci(old['methods']['sst']['daily'],daily),'gain_vs_lgb_front':gain_ci(old['methods']['front']['daily'],daily),'daily':daily,'folds':[{k:v for k,v in r.items() if k not in ['score','history']} for r in rr]}
for base,full in [('conv3d_sst','conv3d_front'),('res3d_sst','res3d_front'),('conv3d_front','res3d_front')]:summary[full+'_vs_'+base]=gain_ci(summary['by_method'][base]['daily'],summary['by_method'][full]['daily'])
(OUT/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf8');print('DONE 12 neural fits',flush=True)
