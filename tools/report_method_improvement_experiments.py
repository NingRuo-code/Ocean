"""Recompute saved predictions, paired week uncertainty and single-question figures."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

from run_method_improvement_experiments import DAYS, evaluate, regions, week_ci, write


def analysis(root, h, seed):
    folders=[root/f'h{h}-s{seed}-{q}' for q in ['Q2','Q3','Q4']]
    if not all((f/'results.json').exists() for f in folders): return None
    records=[]; sums=defaultdict(lambda:np.zeros(366));counts=np.zeros(366)
    squares=defaultdict(float);log_squares=defaultdict(float)
    circles=defaultdict(lambda:np.zeros(366));circle_counts=np.zeros(366)
    sectors=defaultdict(lambda:defaultdict(lambda:[0.,0.]));checks=[];quarter=[];fit_count=0
    for folder in folders:
        r=json.loads((folder/'results.json').read_text(encoding='utf-8'));records.append(r)
        with np.load(folder/'predictions.npz') as f: data={k:f[k] for k in f.files}
        pred={k:v for k,v in data.items() if k not in ['day','cell','row','truth']}
        metrics,daily=evaluate(pred,data['truth'],data['day'],data['cell'])
        for name in metrics:
            for key in ['mae','rmse','log_rmse']:
                if not np.isclose(metrics[name][key],r['metrics'][name][key],rtol=1e-7,atol=1e-6):
                    raise ValueError('Metric recomputation differs')
        choice=r['selection'];val=choice['validation_mae']
        if not all(np.isclose(val[k],v) for k,v in json.loads((folder/'selection-frozen.json').read_text(encoding='utf-8'))['validation_mae'].items()):
            raise ValueError('Selection lock changed')
        pred['validation_baseline']=pred[choice['baseline']]
        pred['validation_candidate']=pred[choice['candidate']]
        metrics,daily=evaluate(pred,data['truth'],data['day'],data['cell'])
        known=np.isfinite(data['truth']);groups=regions(data['cell'])
        for d in np.unique(data['day']): counts[d]+=int(((data['day']==d)&known).sum())
        for name,p in pred.items():
            for row in daily[name]: sums[name][row['day']]+=row['abs_sum']
            err=p[known].astype('f8')-data['truth'][known]
            squares[name]+=float((err**2).sum())
            log_squares[name]+=float(((np.log1p(p[known])-np.log1p(data['truth'][known]))**2).sum())
            for z in np.unique(groups):
                mask=known&(groups==z);sectors[str(int(z))][name][0]+=float(np.abs(p[mask]-data['truth'][mask]).sum())
                sectors[str(int(z))][name][1]+=int(mask.sum())
        paired=[row for row in r['circles'] if row['status']=='paired']
        for row in paired:
            circle_counts[row['day']]+=1
            for name,value in row['loss'].items(): circles[name][row['day']]+=value
            circles['validation_baseline'][row['day']]+=row['loss'][choice['baseline']]
            circles['validation_candidate'][row['day']]+=row['loss'][choice['candidate']]
        quarter.append({'quarter':r['quarter'],'n':r['test_n'],'candidates':r['test_candidates'],
            'baseline':choice['baseline'],'candidate':choice['candidate'],
            'baseline_mae':metrics['validation_baseline']['mae'],'candidate_mae':metrics['validation_candidate']['mae'],
            'residual_alphas':choice['residual_alphas'],'circles':len(r['circles']),'paired_circles':len(paired)})
        for c in r['oof_checks']:
            if c['train_max_target_day']>c['first_predicted_target_day']-h-4:raise ValueError('OOF leakage')
        checks.append({'quarter':r['quarter'],'metric_recomputation':'passed','oof_temporal_checks':len(r['oof_checks']),
                       'shuffle_preserves_support':all(part['non_front_and_support_preserved'] for part in r['shuffle'][0].values())})
        fit_count+=len(r['fitting'])
    days=np.flatnonzero(counts);total=int(counts.sum())
    metrics={name:{'mae':float(a.sum()/total),'rmse':float(np.sqrt(squares[name]/total)),
                   'log_rmse':float(np.sqrt(log_squares[name]/total))} for name,a in sums.items()}
    comparisons={
        'selected_candidate_gain':('validation_baseline','validation_candidate'),
        'static_front_gain_raw':('lgb_coverage_raw','lgb_static_raw'),
        'dynamic_gain_raw':('lgb_static_raw','lgb_dynamic_raw'),
        'joint_dynamic_gain_raw':('lgb_coverage_raw','lgb_dynamic_raw'),
        'static_front_gain_spline':('spline_coverage_raw','spline_static_raw'),
        'dynamic_gain_spline':('spline_static_raw','spline_dynamic_raw'),
        'residual_front_gain':('residual_coverage','residual_dynamic'),
        'residual_vs_activity':('lgb_activity_raw','residual_dynamic'),
        'residual_vs_full_direct':('lgb_dynamic_raw','residual_dynamic'),
        'residual_vs_oof_direct':('direct_oof_dynamic','residual_dynamic'),
        'correct_alignment_gain_direct':('lgb_dynamic_shuffled_raw','lgb_dynamic_raw'),
        'correct_alignment_gain_residual':('residual_dynamic_shuffled','residual_dynamic'),
    }
    gains={k:{**week_ci(days,(sums[a]-sums[b])[days],counts[days]),'control':a,'candidate':b} for k,(a,b) in comparisons.items()}
    cd=np.flatnonzero(circle_counts)
    circle_gains={k:week_ci(cd,(circles[a]-circles[b])[cd],circle_counts[cd]) for k,(a,b) in comparisons.items()} if len(cd) else {}
    return {'horizon':h,'seed':seed,'n_observed':total,'n_candidates':sum(q['candidates'] for q in quarter),
       'fitted_models':fit_count,'metrics':metrics,'gains':gains,'quarters':quarter,'checks':checks,
       'paired_circle_days':int(circle_counts.sum()),'all_circle_days':sum(q['circles'] for q in quarter),
       'circle_gains':circle_gains,'sector_mae':{z:{m:s/n for m,(s,n) in methods.items() if n} for z,methods in sectors.items()}}


def figure_gain(items, title, dest):
    fig,ax=plt.subplots(figsize=(8, max(3, .6*len(items)+1.5)))
    for i,(label,r) in enumerate(items):
        ax.plot(r['ci95'],[i,i],color='#227b85',lw=2);ax.plot(r['point'],i,'o',color='#227b85')
    ax.axvline(0,color='gray',ls='--');ax.set_yticks(range(len(items)),[a for a,b in items]);ax.invert_yaxis()
    ax.set_xlabel('MAE improvement (vessel-hours); positive favors candidate');ax.set_title(title)
    fig.tight_layout();fig.savefig(dest,dpi=180);plt.close(fig)


def support_analysis(root):
    sums=defaultdict(lambda:np.zeros(366));counts=np.zeros(366)
    if not all((root/'support-controls'/f'{q}.json').exists() for q in ['Q2','Q3','Q4']):return None
    for q in ['Q2','Q3','Q4']:
        with np.load(root/'support-controls'/f'{q}-predictions.npz') as f:
            day=f['day'];truth=f['truth'];control=f['coverage_history'];static=f['static_history']
        with np.load(root/f'h1-s42-{q}'/'predictions.npz') as f:dynamic=f['lgb_dynamic_raw']
        known=np.isfinite(truth)
        for d in np.unique(day):
            mask=(day==d)&known;counts[d]+=int(mask.sum())
            for name,pred in [('coverage_history',control),('static_history',static),('dynamic',dynamic)]:
                sums[name][d]+=float(np.abs(pred[mask]-truth[mask]).sum())
    days=np.flatnonzero(counts)
    return {'fit_count':6,'mae':{k:float(v.sum()/counts.sum()) for k,v in sums.items()},
            'dynamic_over_coverage_history':week_ci(days,(sums['coverage_history']-sums['dynamic'])[days],counts[days]),
            'dynamic_over_static_history':week_ci(days,(sums['static_history']-sums['dynamic'])[days],counts[days])}


def spline_analysis(root):
    if not all((root/'spline-controls'/f'{q}.json').exists() for q in ['Q2','Q3','Q4']):return None
    sums=defaultdict(lambda:np.zeros(366));counts=np.zeros(366);selection={}
    for q in ['Q2','Q3','Q4']:
        selection[q]=json.loads((root/'spline-controls'/f'{q}.json').read_text())['validation_selection']
        with np.load(root/'spline-controls'/f'{q}-predictions.npz') as f:
            day=f['day'];truth=f['truth'];known=np.isfinite(truth)
            for d in np.unique(day):
                mask=(day==d)&known;counts[d]+=int(mask.sum())
                for k in f.files:
                    if k in ['day','truth']:continue
                    sums[k][d]+=float(np.abs(f[k][mask]-truth[mask]).sum())
    days=np.flatnonzero(counts)
    return {'fit_count':12,'validation_selection':selection,'mae':{k:float(v.sum()/counts.sum()) for k,v in sums.items()},
            'log_static_front_gain':week_ci(days,(sums['spline_coverage_log']-sums['spline_static_log'])[days],counts[days]),
            'log_dynamic_front_gain':week_ci(days,(sums['spline_static_log']-sums['spline_dynamic_log'])[days],counts[days])}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('root',type=Path);a=p.parse_args();root=a.root
    runs=[r for h,s in [(1,42),(1,2026),(2,42),(3,42)] if (r:=analysis(root,h,s))]
    if not runs:raise ValueError('No complete three-quarter run')
    primary=next((r for r in runs if r['horizon']==1 and r['seed']==42),None)
    if not primary:raise ValueError('Primary missing')
    support=support_analysis(root);spline=spline_analysis(root)
    total_fits=sum(r['fitted_models'] for r in runs)+(support['fit_count'] if support else 0)+(spline['fit_count'] if spline else 0)
    dest=root/'report';dest.mkdir(exist_ok=True);write(dest/'analysis.json',{'runs':runs,'support_controls':support,'spline_controls':spline,'total_fitted_models':total_fits})
    metrics=primary['metrics'];names=['persistence','mean30','environment_bins','rf_static_log','spline_static_raw',
             'lgb_static_raw','lgb_dynamic_raw','residual_dynamic','validation_baseline','validation_candidate']
    if spline:
        names.remove('environment_bins');names.remove('spline_static_raw')
        names.insert(4,'selected_spline_static')
    values=[spline['mae'][k] if k.startswith('selected_spline') else metrics[k]['mae'] for k in names]
    fig,ax=plt.subplots(figsize=(9,5));ax.barh(names,values,color='#227b85');ax.invert_yaxis()
    ax.set_xlabel('Observed-target MAE (vessel-hours)');ax.set_title('Global retrospective prediction comparison; h=1, seed=42')
    fig.tight_layout();fig.savefig(dest/'01_algorithm_mae.png',dpi=180);plt.close(fig)
    g=primary['gains']
    figure_gain([('Tree static vs coverage',g['static_front_gain_raw']),('Spline static vs coverage',g['static_front_gain_spline']),
                 ('Residual dynamic vs coverage',g['residual_front_gain'])],'Does front content add information?',dest/'02_joint_front_ablation.png')
    figure_gain([('Tree',g['dynamic_gain_raw']),('Additive spline',g['dynamic_gain_spline'])],
                'Do historical front features improve static front inputs?',dest/'03_dynamic_ablation.png')
    figure_gain([('Direct tree',g['correct_alignment_gain_direct']),('Residual correction',g['correct_alignment_gain_residual'])],
                'Does correct alignment beat matched shuffled fronts?',dest/'04_alignment_control.png')
    figure_gain([(f'h={r["horizon"]}, seed={r["seed"]}',r['gains']['selected_candidate_gain']) for r in runs],
                'Does validation-selected candidate beat validation-selected baseline?',dest/'05_selection_robustness.png')
    if support:
        figure_gain([('vs coverage + historical support',support['dynamic_over_coverage_history']),
                     ('vs static + historical support',support['dynamic_over_static_history'])],
                    'Does dynamic content add value after historical-support control?',dest/'06_history_support_control.png')
    if spline:
        figure_gain([('Add static fronts',spline['log_static_front_gain']),('Add front history',spline['log_dynamic_front_gain'])],
                    'Do front increments persist in log-target additive splines?',dest/'07_log_spline_ablation.png')
    figure_gain([('vs activity baseline',g['residual_vs_activity']),('vs full-training direct tree',g['residual_vs_full_direct'])],
                'Does residual correction improve the forecast?',dest/'08_residual_structure.png')
    figure_gain([(f'h={r["horizon"]}, seed={r["seed"]}',r['gains']['joint_dynamic_gain_raw']) for r in runs],
                'Does the controlled front increment survive seed and horizon changes?',dest/'09_front_robustness.png')
    quarter_effects=[]
    for q in ['Q2','Q3','Q4']:
        result=json.loads((root/f'h1-s42-{q}'/'results.json').read_text(encoding='utf-8'))
        control=result['daily']['lgb_coverage_raw'];candidate=result['daily']['lgb_dynamic_raw']
        dd=np.array([r['day'] for r in control]);n=np.array([r['n'] for r in control])
        delta=np.array([a['abs_sum']-b['abs_sum'] for a,b in zip(control,candidate)])
        quarter_effects.append((q,week_ci(dd,delta,n)))
    figure_gain(quarter_effects,'Does dynamic-front value vary by quarter?',dest/'12_quarter_increment.png')
    circle_items=[(f'h={r["horizon"]}, seed={r["seed"]}',r['circle_gains']['joint_dynamic_gain_raw']) for r in runs if r['circle_gains']]
    if circle_items:
        fig,ax=plt.subplots(figsize=(8,4))
        for i,(label,r) in enumerate(circle_items):
            ax.plot(r['ci95'],[i,i],color='#227b85',lw=2);ax.plot(r['point'],i,'o',color='#227b85')
        ax.axvline(0,color='gray',ls='--');ax.set_yticks(range(len(circle_items)),[a for a,b in circle_items]);ax.invert_yaxis()
        ax.set_xlabel('Selection-loss improvement (vessel-hours)');ax.set_title('Do dynamic fronts improve selection within 500 km?')
        fig.tight_layout();fig.savefig(dest/'10_selection_loss.png',dpi=180);plt.close(fig)
    sector=primary['sector_mae'];fig,ax=plt.subplots(figsize=(8,4))
    labels=['N polar','S polar','N Pacific band','S Pacific band','N Atlantic band','S Atlantic band','N Indian band','S Indian band']
    zz=sorted(sector,key=int);ax.barh([labels[int(z)] for z in zz],[sector[z]['lgb_coverage_raw']-sector[z]['lgb_dynamic_raw'] for z in zz],color='#227b85')
    ax.axvline(0,color='gray',ls='--');ax.invert_yaxis();ax.set_xlabel('MAE improvement (vessel-hours)')
    ax.set_title('Where does the controlled dynamic-front increment occur?');fig.tight_layout();fig.savefig(dest/'11_geographic_increment.png',dpi=180);plt.close(fig)
    lines=['# 方法改进实验自动核对结果','', '所有结果为2024回溯开发，不是独立跨年确认。', '',
      f'完成拟合 {total_fits} 次；主任务共同实测格日 {primary["n_observed"]:,}，候选 {primary["n_candidates"]:,}。', '',
      '| 方法 | MAE | RMSE |','| --- | --- | --- |']
    for k,v in metrics.items():lines.append(f'| {k} | {v["mae"]:.4f} | {v["rmse"]:.4f} |')
    lines+=['','| 问题 | MAE改善 | 95%周块CI |','| --- | --- | --- |']
    for k,v in g.items():lines.append(f'| {k} | {v["point"]:.4f} | [{v["ci95"][0]:.4f}, {v["ci95"][1]:.4f}] |')
    if support:
        lines+=['','历史覆盖补充控制：'+json.dumps(support,ensure_ascii=False)]
    if spline:
        lines+=['','加性样条目标变换补测：'+json.dumps(spline,ensure_ascii=False)]
    lines+=['','正改善表示候选优于控制。每季度用验证期选模型，汇总测试不能重新选冠军。', '',
       f'主任务选格共同支持：{primary["paired_circle_days"]}/{primary["all_circle_days"]}圈日。仅评估各方法所选格均有目标观测的圈日；最佳参照是最佳已观测格，不是真实全域最优。', '',
       '残差与direct_oof的比较不是完全等信息量比较：残差的活动基线还使用全部训练期；必须同时面对全训练direct模型。', '',
       '折间训练期存在重叠，季度是时间前推回放，不是三个独立重复。1°比例不是原生强度、精确侧别或跨锋距离。']
    (dest/'results.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps({'complete_runs':len(runs),'fits':total_fits,'primary_gain':g['selected_candidate_gain'],
                       'joint_dynamic_gain_raw':g['joint_dynamic_gain_raw'],'report':str(dest/'results.md')},ensure_ascii=False))


if __name__=='__main__':main()
