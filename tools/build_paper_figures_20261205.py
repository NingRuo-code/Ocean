"""Publication-sized vector figures and numeric evidence for the revised paper."""
import argparse
import hashlib
import json
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle,FancyArrowPatch
import numpy as np

ROOT=Path(__file__).resolve().parents[1]


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    out=a.output;out.mkdir(parents=True,exist_ok=True)
    paths={
      'global':ROOT/'outputs/experiments/method-improvement-20261205/run1/report/analysis.json',
      'regional':ROOT/'outputs/experiments/regional-ranking-20261205/run3/report/analysis.json',
      'utility':ROOT/'outputs/experiments/utility-ranking-20261205/run1/report/analysis.json',
      'fixed':ROOT/'outputs/experiments/fixed-history-front-20261205/run1/report/analysis.json'}
    data={k:json.loads(v.read_text(encoding='utf-8')) for k,v in paths.items()}
    evidence={'data':data,'sha256':{k:hashlib.sha256(v.read_bytes()).hexdigest() for k,v in paths.items()}}
    (out/'paper-evidence.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding='utf-8')
    plt.rcParams.update({'font.family':['Times New Roman','SimSun'],'font.size':8.2,'axes.labelsize':8.2,
      'xtick.labelsize':7.5,'ytick.labelsize':8,'axes.linewidth':.65,'axes.spines.top':False,
      'axes.spines.right':False,'axes.unicode_minus':False,'pdf.fonttype':42,'ps.fonttype':42,
      'svg.fonttype':'none','savefig.pad_inches':.025})
    blue='#246889';orange='#CB824E';ink='#243744';gray='#8A99A2'
    def save(fig,name):
        for suffix in ['png','pdf','svg']:fig.savefig(out/(name+'.'+suffix),dpi=450,bbox_inches='tight',facecolor='white')
        plt.close(fig)
    # A compact method schematic at two-column width.
    fig,ax=plt.subplots(figsize=(7.0,1.58));ax.set_xlim(0,10);ax.set_ylim(0,2);ax.axis('off')
    def box(x,y,w,h,title,sub,face='#F2F6F7'):
        ax.add_patch(Rectangle((x,y),w,h,facecolor=face,edgecolor='#B6C6CE',linewidth=.7))
        ax.text(x+w/2,y+h*.67,title,ha='center',va='center',fontsize=9,fontweight='bold',color=ink)
        ax.text(x+w/2,y+h*.28,sub,ha='center',va='center',fontsize=7.5,color='#536B79')
    box(.02,.52,1.58,.96,'多源逐日产品','SST · 锋面 · AIS')
    box(2.02,.52,1.6,.96,'共同时间与空间','1°格网 · 过去输入')
    box(4.04,.52,1.77,.96,'受控特征组','活动 → 覆盖 → 锋面')
    box(6.23,.52,1.7,.96,'预测与区域筛选','回归 · 残差 · 排序')
    box(8.35,.52,1.63,.96,'配对评价与复核','误差 · 选格损失')
    for x,y in [(1.62,2),(3.64,4.02),(5.83,6.21),(7.95,8.33)]:
        ax.add_patch(FancyArrowPatch((x,1),(y,1),arrowstyle='-|>',mutation_scale=9,color=blue,linewidth=.8))
    ax.text(5,.12,'季度前推  /  输入时效约束  /  覆盖控制  /  错位对照  /  周块置信区间',ha='center',fontsize=8,color=blue)
    save(fig,'fig1_framework')
    # Accuracy, full physical zero for bars; numeric labels retain small differences.
    g=data['global']['runs'][0];m=g['metrics']
    keys=['persistence','mean30','lgb_activity_raw','lgb_coverage_raw','lgb_static_raw','lgb_dynamic_raw','residual_dynamic']
    labels=['持续性','30日均值','活动历史','SST及覆盖','静态锋面','扩展锋面','残差修正']
    fig,ax=plt.subplots(figsize=(3.35,2.15));v=[m[k]['mae'] for k in keys]
    ax.barh(labels,v,color=[gray,gray,blue,blue,blue,orange,gray],height=.58)
    for i,z in enumerate(v):ax.text(z+.45,i,f'{z:.2f}',va='center',fontsize=7.5)
    ax.set_xlim(0,69);ax.invert_yaxis();ax.set_xlabel('MAE / 船·小时');ax.set_axisbelow(True);ax.xaxis.grid(alpha=.12)
    save(fig,'fig2_prediction')
    def forest(items,name,xlabel,figsize=(3.35,2.0),colors=None):
        fig,ax=plt.subplots(figsize=figsize)
        for i,(label,r) in enumerate(items):
            c=(colors[i] if colors else blue)
            ax.plot(r['ci95'],[i,i],lw=1.5,color=c,solid_capstyle='round');ax.scatter([r['point']],[i],s=23,color=c,zorder=4)
        ax.axvline(0,color=gray,ls=(0,(3,3)),lw=.7);ax.set_yticks(range(len(items)),[v[0] for v in items]);ax.invert_yaxis()
        ax.set_xlabel(xlabel);ax.set_axisbelow(True);ax.xaxis.grid(alpha=.12)
        save(fig,name)
    forest([(f'{r["horizon"]}天 / 种子{r["seed"]}',r['gains']['joint_dynamic_gain_raw']) for r in data['global']['runs']],
           'fig3_front_robustness','MAE改善 / 船·小时',figsize=(3.35,2.05))
    items=[]
    for stage,key,label in [('regional','ranking_over_regression','名次'),('utility','utility_vs_regression','效用')]:
        items.extend((f'{label} / {r["seed"]}',r['comparisons'][key]) for r in data[stage]['runs'])
    forest(items,'fig4_objective','相对小时回归的选格损失改善 / 船·小时',(3.35,2.3),[blue]*3+[orange]*3)
    forest([(f'种子{r["seed"]}',r['quarters']['Q2']['gain']) for r in data['fixed']['runs']],
           'fig5_q2_control','选格损失改善 / 船·小时',(3.35,1.85))
    # System architecture: a numerical workflow, with no invented interface screenshot.
    fig,ax=plt.subplots(figsize=(7.0,1.55));ax.set_xlim(0,10);ax.set_ylim(0,2);ax.axis('off')
    for x,title,sub in [(0,'数据与来源','原档版本 · 日期 · 有效支持'),(2.55,'浏览与历史','海温 / 锋面 / 活动叠加'),(5.1,'区域查询与比较','同格历史 · 模型输出'),(7.65,'证据复核','来源日期 · 覆盖 · 方法依据')]:
        box(x,.64,2.32,.96,title,sub)
    for x in [2.34,4.89,7.44]:ax.add_patch(FancyArrowPatch((x,1.12),(x+.18,1.12),arrowstyle='-|>',mutation_scale=9,color=blue,lw=.8))
    ax.plot([.12,9.87],[.38,.38],color=gray,lw=.7);ax.text(5,.12,'确定性数值计算与缓存  /  来源及状态随结果传递  /  历史研究产品与近期候选分版',ha='center',fontsize=8,color=blue)
    save(fig,'fig6_system')
    forest([(f'{q} / {r["seed"]}',r['quarters'][q]['gain']) for q in ['Q2','Q3','Q4'] for r in data['fixed']['runs']],
           'figA1_fixed_history','选格损失改善 / 船·小时',(3.35,2.7),[blue]*3+[orange]*3+[gray]*3)
    # Fixed centers over the valid-SST mask; no fishing observations exposed.
    from run_regional_ranking_experiments import AREAS
    with np.load(ROOT/'outputs/global-ocean-20261204/daily/2024-02-29.npz') as z:valid=np.isfinite(z['sst'].reshape(180,360))
    fig,ax=plt.subplots(figsize=(7,2.4));ax.imshow(np.where(valid,1,np.nan),origin='lower',extent=(-180,180,-90,90),cmap='Blues',vmin=0,vmax=3,aspect='auto')
    for n,(name,(lon,lat)) in enumerate(AREAS.items(),1):
        ax.scatter([lon],[lat],s=14,c=orange,zorder=3);ax.annotate(str(n),(lon,lat),xytext=(3,4),textcoords='offset points',fontsize=7)
    ax.set_xticks([-180,-90,0,90,180]);ax.set_yticks([-60,0,60]);ax.set_xlabel('经度');ax.set_ylabel('纬度');ax.grid(alpha=.14,lw=.5)
    save(fig,'figA2_regions')
    print(json.dumps({'figures':8,'output':str(out)},ensure_ascii=False))


if __name__=='__main__':main()
