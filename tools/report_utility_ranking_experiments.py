"""Report utility-aligned ranking, preserving fixed baselines and all seeds."""
import argparse
import json
from pathlib import Path
import sys
import joblib
import numpy as np
from threadpoolctl import threadpool_limits

from run_method_improvement_experiments import DAYS,matched_shuffle,sha,write
from run_regional_ranking_experiments import AREAS,score_groups
from report_regional_ranking_experiments import comparison,plot_ci,summarize

PAIRS={'utility_vs_ordinal':('rank_extended','utility_weighted_extended'),
       'weighting_gain':('utility_unweighted_extended','utility_weighted_extended'),
       'front_gain':('utility_weighted_coverage_history','utility_weighted_extended'),
       'static_front_gain':('utility_weighted_coverage_history','utility_weighted_static_history'),
       'history_gain':('utility_weighted_static_history','utility_weighted_extended'),
       'alignment_gain':('utility_weighted_shuffled','utility_weighted_extended'),
       'utility_vs_regression':('reg_extended','utility_weighted_extended'),
       'utility_vs_persistence':('persistence','utility_weighted_extended'),
       'selected_gain':('selected_baseline','selected_candidate')}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('root',type=Path)
    p.add_argument('--features',type=Path,default=Path('outputs/global-forecast-20261204/run1'))
    p.add_argument('--previous',type=Path,default=Path('outputs/experiments/method-improvement-20261205/run1'))
    p.add_argument('--deps',type=Path,default=Path('outputs/experiments/method-improvement-20261205/deps'))
    args=p.parse_args();sys.path.insert(0,str(args.deps.resolve()));import lightgbm
    runs=[];x=np.load(args.features/'x.npy',mmap_mode='r');extra=np.load(args.previous/'features/dynamic.npy',mmap_mode='r')
    y=np.load(args.previous/'features/y-h3.npy',mmap_mode='r');day=np.load(args.features/'day.npy',mmap_mode='r')
    cells=np.load(args.features/'cell.npy',mmap_mode='r')
    verified=0;decision_checks=0
    with threadpool_limits(limits=4):
        for seed in [42,2026,7]:
            summary=summarize(args.root,seed)
            if summary is None:raise ValueError('Incomplete seed')
            rows=[]
            for q in ['Q2','Q3','Q4']:
                folder=args.root/f's{seed}-{q}';r=json.loads((folder/'result.json').read_text(encoding='utf-8'))
                if not r['train_reproduced']:raise ValueError('Training rows differ')
                choice=r['selection']
                if choice!=json.loads((folder/'selection-frozen.json').read_text()):raise ValueError('Selection lock differs')
                with np.load(folder/'predictions.npz') as f:
                    ids=f['row'];xx=np.column_stack([x[ids],extra[ids]]).astype('f4')
                    xx[:,19]=np.sin(2*np.pi*f['day']/366);xx[:,20]=np.cos(2*np.pi*f['day']/366)
                    if not np.array_equal(f['truth'],y[ids],equal_nan=True) or not np.array_equal(f['day'],day[ids]+2):raise ValueError('Label/day differs')
                    groups=[];offset=0
                    for row in r['test']:
                        n=row['n_candidates'];groups.append({'day':row['day'],'area':list(AREAS).index(row['area']),'rows':ids[offset:offset+n]});offset+=n
                    predictions={k:f[k] for k in f.files if k not in ['row','day','cell','truth']}
                    if score_groups(groups,predictions,y,cells)!=r['test']:
                        raise ValueError('Decision reconstruction differs')
                    decision_checks+=len(groups)
                    for path in folder.glob('*.joblib'):
                        b=joblib.load(path);z=xx
                        if b['shuffle']:z,_=matched_shuffle(xx,f['day'],f['cell'],seed+2)
                        expected=b['model'].predict(z[:100,b['columns']])
                        if not np.allclose(expected,f[path.stem][:100],rtol=1e-5,atol=1e-4):raise ValueError('Inference differs')
                        verified+=1
                for row in r['test']:
                    row['quarter']=q;row['methods']['selected_baseline']=row['methods'][choice['baseline']]
                    row['methods']['selected_candidate']=row['methods'][choice['candidate']];rows.append(row)
            summary['comparisons']={k:comparison(rows,a,b) for k,(a,b) in PAIRS.items()}
            summary['pairwise_sensitivity']={k:comparison(rows,a,b,False) for k,(a,b) in PAIRS.items()}
            summary['subgroups']={dimension:{key:comparison([r for r in rows if r[dimension]==key],*PAIRS['front_gain'])
                           for key in sorted({r[dimension] for r in rows})} for dimension in ['quarter','area']}
            runs.append(summary)
    contract=json.loads((args.root/'contract.json').read_text())
    if sha('tools/run_utility_ranking_experiments.py')!=contract['code'] or sha('docs/research/utility-ranking-protocol-2026-12-05.md')!=contract['protocol']:
        raise ValueError('Frozen sources changed')
    verification={'status':'passed','saved_inference':verified,'decision_groups_recomputed':decision_checks,
                  'training_rows_reproduced':True,'selection_and_source_locks':'passed'}
    dest=args.root/'report';dest.mkdir(exist_ok=True)
    result={'fits':54,'runs':runs,'verification':verification};write(dest/'analysis.json',result)
    titles={'utility_vs_ordinal':'Does activity-utility alignment improve ordinal ranking?',
       'weighting_gain':'Does query activity weighting improve utility ranking?',
       'front_gain':'Do fronts add value after utility alignment?',
       'history_gain':'Does front history improve static-front utility ranking?',
       'alignment_gain':'Does aligned utility ranking beat shuffled fronts?',
       'utility_vs_regression':'Does utility ranking beat hours regression?',
       'utility_vs_persistence':'Does utility ranking improve on persistence?',
       'selected_gain':'Does the validation-selected utility method beat the baseline?'}
    for i,(k,title) in enumerate(titles.items(),1):
        plot_ci([(f'seed={r["seed"]}',r['comparisons'][k]) for r in runs],title,dest/f'{i:02d}_{k}.png')
    print(json.dumps({'verification':verification,'comparisons':{k:[r['comparisons'][k] for r in runs] for k in ['utility_vs_ordinal','front_gain','utility_vs_regression','selected_gain']}},ensure_ascii=False))


if __name__=='__main__':main()
