"""Audit regional predictions and produce decision-focused evidence figures."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys

import joblib
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
from threadpoolctl import threadpool_limits

from run_method_improvement_experiments import DAYS,matched_shuffle,sha,week_ci,write
from run_regional_ranking_experiments import score_groups


def comparison(rows,a,b,shared=True):
    chosen=[r for r in rows if (r['paired'] if shared else
            r['n_observed']>=2 and r['methods'][a]['observed'] and r['methods'][b]['observed'])]
    if not chosen:return None
    sums=np.zeros(366);counts=np.zeros(366)
    for r in chosen:
        sums[r['day']]+=r['methods'][a]['loss']-r['methods'][b]['loss'];counts[r['day']]+=1
    d=np.flatnonzero(counts)
    control=np.mean([r['methods'][a]['loss'] for r in chosen]);candidate=np.mean([r['methods'][b]['loss'] for r in chosen])
    return {**week_ci(d,sums[d],counts[d]),'control':a,'candidate':b,'paired_circles':len(chosen),
             'total_circles':len(rows),'control_loss':float(control),'candidate_loss':float(candidate),
             'relative_gain_percent':float(100*(control-candidate)/control) if control else 0}


def summarize(root,seed):
    rows=[];fits=0;selection=[]
    for q in ['Q2','Q3','Q4']:
        p=root/f's{seed}-{q}'/'result.json'
        if not p.exists():return None
        r=json.loads(p.read_text(encoding='utf-8'));fits+=len(r['fitted']);choice=r['selection'];selection.append({'quarter':q,**choice})
        for row in r['test']:
            row['quarter']=q;row['methods']['selected_baseline']=row['methods'][choice['baseline']].copy()
            row['methods']['selected_candidate']=row['methods'][choice['candidate']].copy();rows.append(row)
    shared=[r for r in rows if r['paired']];metrics={}
    for name in rows[0]['methods']:
        metrics[name]={'loss':float(np.mean([r['methods'][name]['loss'] for r in shared])),
                       'hit_rate':float(np.mean([r['methods'][name]['hit'] for r in shared])),
                       'selected_hours':float(np.mean([r['methods'][name]['selected_hours'] for r in shared])),
                       'observed_selection_rate':float(np.mean([r['methods'][name]['observed'] for r in rows]))}
    pairs={'selected_gain':('selected_baseline','selected_candidate'),
           'ranking_over_regression':('reg_extended','rank_extended'),
           'joint_front_gain':('rank_coverage_history','rank_extended'),
           'static_front_gain':('rank_coverage','rank_static'),
           'history_front_gain':('rank_static','rank_extended'),
           'alignment_gain':('rank_extended_shuffled','rank_extended'),
           'rank_activity_over_persistence':('persistence','rank_activity'),
           'rank_extended_over_persistence':('persistence','rank_extended'),
           'reg_extended_over_persistence':('persistence','reg_extended')}
    comparisons={k:comparison(rows,a,b) for k,(a,b) in pairs.items()}
    pairwise={k:comparison(rows,a,b,False) for k,(a,b) in pairs.items()}
    subgroups={}
    for dimension in ['quarter','area']:
        subgroups[dimension]={key:comparison([r for r in rows if r[dimension]==key],'rank_coverage_history','rank_extended')
                              for key in sorted({r[dimension] for r in rows})}
    return {'seed':seed,'fits':fits,'shared_circles':len(shared),'all_circles':len(rows),
            'selection':selection,'metrics':metrics,'comparisons':comparisons,'pairwise_sensitivity':pairwise,'subgroups':subgroups}


def verify(args):
    sys.path.insert(0,str(args.deps.resolve()));import lightgbm
    x=np.load(args.features/'x.npy',mmap_mode='r');extra=np.load(args.previous/'features/dynamic.npy',mmap_mode='r')
    y=np.load(args.previous/'features/y-h3.npy',mmap_mode='r');day=np.load(args.features/'day.npy',mmap_mode='r')
    cells=np.load(args.features/'cell.npy',mmap_mode='r');inference=0;group_count=0
    with threadpool_limits(limits=4):
        for p in sorted(args.root.glob('s*-Q*/result.json')):
            r=json.loads(p.read_text(encoding='utf-8'));folder=p.parent
            with np.load(folder/'predictions.npz') as f:
                ids=f['row'];xx=np.column_stack([x[ids],extra[ids]]).astype('f4')
                xx[:,19]=np.sin(2*np.pi*f['day']/366);xx[:,20]=np.cos(2*np.pi*f['day']/366)
                if not np.array_equal(f['truth'],y[ids],equal_nan=True):raise ValueError('Target differs')
                if not np.array_equal(f['day'],day[ids]+2):raise ValueError('Day differs')
                if not np.array_equal(f['cell'],cells[ids]):raise ValueError('Cells differ')
                groups=[];offset=0
                for row in r['test']:
                    n=row['n_candidates'];groups.append({'day':row['day'],'area':list(__import__('run_regional_ranking_experiments').AREAS).index(row['area']),
                                                         'rows':ids[offset:offset+n]});offset+=n
                pred={k:f[k] for k in f.files if k not in ['row','day','cell','truth']}
                reconstructed=score_groups(groups,pred,y,cells)
                if reconstructed!=r['test']:raise ValueError('Decision records do not reproduce')
                group_count+=len(groups)
                for mpath in sorted(folder.glob('*.joblib')):
                    b=joblib.load(mpath);z=xx
                    if 'shuffled' in mpath.stem:z,_=matched_shuffle(xx,f['day'],f['cell'],r['seed']+2)
                    pred=b['model'].predict(z[:100,b['columns']])
                    if b['kind']=='reg':pred=np.maximum(0,pred)
                    if not np.allclose(pred,f[mpath.stem][:100],rtol=1e-5,atol=1e-4):raise ValueError('Saved inference differs')
                    inference+=1
            lock=json.loads((folder/'selection-frozen.json').read_text())
            if lock!=r['selection']:raise ValueError('Selection lock differs')
            if not all(v['non_front_and_support_preserved'] for v in r['shuffle'].values()):raise ValueError('Shuffle invariant failed')
    c=json.loads((args.root/'contract.json').read_text())
    if sha('tools/run_regional_ranking_experiments.py')!=c['code']:raise ValueError('Source changed')
    if sha('docs/research/regional-ranking-protocol-2026-12-05.md')!=c['protocol']:raise ValueError('Protocol changed')
    return {'status':'passed','saved_models':inference,'decision_groups_recomputed':group_count,'source_and_protocol_lock':'passed'}


def plot_ci(items,title,path):
    fig,ax=plt.subplots(figsize=(8,4))
    for i,(label,r) in enumerate(items):
        if r is None:continue
        ax.plot(r['ci95'],[i,i],color='#147d92',lw=2);ax.plot(r['point'],i,'o',color='#147d92')
    ax.axvline(0,color='gray',ls='--');ax.set_yticks(range(len(items)),[x[0] for x in items]);ax.invert_yaxis()
    ax.set_xlabel('Selection-loss improvement (vessel-hours)');ax.set_title(title)
    fig.tight_layout();fig.savefig(path,dpi=180);plt.close(fig)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('root',type=Path)
    p.add_argument('--features',type=Path,default=Path('outputs/global-forecast-20261204/run1'))
    p.add_argument('--previous',type=Path,default=Path('outputs/experiments/method-improvement-20261205/run1'))
    p.add_argument('--deps',type=Path,default=Path('outputs/experiments/method-improvement-20261205/deps'))
    args=p.parse_args();runs=[r for seed in [42,2026,7] if (r:=summarize(args.root,seed))]
    if len(runs)!=3:raise ValueError('Three complete seeds required')
    verification=verify(args);dest=args.root/'report';dest.mkdir(exist_ok=True)
    result={'runs':runs,'fits':sum(r['fits'] for r in runs),'verification':verification}
    write(dest/'analysis.json',result)
    for key,title,num in [('ranking_over_regression','Does regional ranking beat hours regression?','01'),
                           ('joint_front_gain','Do fronts add value to regional ranking?','02'),
                           ('alignment_gain','Does ranking use correctly aligned fronts?','03'),
                           ('selected_gain','Does the validation-selected method improve selection?','04'),
                           ('rank_activity_over_persistence','Does activity ranking improve on persistence?','05')]:
        plot_ci([(f'seed={r["seed"]}',r['comparisons'][key]) for r in runs],title,dest/(num+'_'+key+'.png'))
    plot_ci([(q,g) for q,g in runs[0]['subgroups']['quarter'].items()],
             'Does the front increment vary by quarter?',dest/'06_quarter_front_gain.png')
    # Explicit method/evaluation coverage, alongside accuracy on shared support.
    names=['persistence','mean30','reg_activity','rank_activity','reg_extended','rank_extended','selected_candidate']
    fig,ax=plt.subplots(figsize=(8,4));ax.barh(names,[runs[0]['metrics'][m]['loss'] for m in names],color='#147d92');ax.invert_yaxis()
    ax.set_xlabel('Mean selection loss (vessel-hours)');ax.set_title('Regional decision comparison; h=3, seed=42')
    fig.tight_layout();fig.savefig(dest/'07_decision_loss.png',dpi=180);plt.close(fig)
    print(json.dumps({'fits':result['fits'],'verification':verification,
                     'front_gains':[r['comparisons']['joint_front_gain'] for r in runs],
                     'ranking_gains':[r['comparisons']['ranking_over_regression'] for r in runs]},ensure_ascii=False))


if __name__=='__main__':main()
