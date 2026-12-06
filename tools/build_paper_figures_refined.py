"""Redesign the paper figures with a shared publication visual system."""
import argparse
import json
from pathlib import Path
import shutil

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle,FancyArrowPatch,Ellipse,Polygon
from matplotlib.colors import LogNorm
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
INK='#203743';BLUE='#176A82';ORANGE='#C87842';GRAY='#85969D';PALE='#EAF1F3';LINE='#CAD7DC'


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    out=a.output;out.mkdir(parents=True,exist_ok=True)
    original=ROOT/'outputs/paper-conference-20261205/figures/paper-evidence.json'
    shutil.copy2(original,out/'paper-evidence.json');data=json.loads(original.read_text(encoding='utf-8'))['data']
    plt.rcParams.update({'font.family':['Arial','Microsoft YaHei'],'font.size':8,
        'axes.labelsize':8,'xtick.labelsize':7,'ytick.labelsize':8,'axes.linewidth':.55,
        'axes.spines.top':False,'axes.spines.right':False,'axes.spines.left':False,
        'axes.unicode_minus':False,'pdf.fonttype':42,'ps.fonttype':42,'svg.fonttype':'none',
        'text.color':INK,'axes.labelcolor':INK,'xtick.color':'#566C77','ytick.color':INK})
    def save(fig,name):
        for ext in ['png','pdf','svg']:fig.savefig(out/(name+'.'+ext),dpi=500,bbox_inches='tight',pad_inches=.035,facecolor='white')
        plt.close(fig)
    world=ROOT/'frontend/prototype/data/base/world.js';s=world.read_text(encoding='utf-8')
    land=json.loads(s[s.index('=')+1:].strip().rstrip(';'))['layers']['land']['chains']
    with np.load(ROOT/'outputs/global-ocean-20261204/daily/2024-02-29.npz') as z:
        fields={k:z[k].reshape(180,360) for k in z.files}
    # Research overview: real aligned field thumbnails, feature ladder, model paths, evaluation.
    fig=plt.figure(figsize=(7.0,2.30));base=fig.add_axes([0,0,1,1]);base.set_xlim(0,1);base.set_ylim(0,1);base.axis('off')
    for x,label in [(.012,'A  多源观测'),(.43,'B  受控表示'),(.635,'C  学习目标'),(.825,'D  配对证据')]:
        base.text(x,.965,label,fontsize=9,fontweight='bold',va='top')
    thumbnail=[('SST','sst','RdYlBu_r',-2,32,'°C'),('锋面','front_line','YlGnBu',0,.3,'比例'),('活动','effort','YlOrBr',None,None,'船·小时')]
    for n,(label,key,cmap,vmin,vmax,unit) in enumerate(thumbnail):
        ax=fig.add_axes([.015+n*.13,.43,.117,.41]);ax.set_facecolor('#F0F3F3')
        arr=fields[key]
        if key=='effort':
            ax.imshow(np.where(arr>0,arr,np.nan),origin='lower',extent=(-180,180,-90,90),cmap=cmap,norm=LogNorm(.1,max(1,float(np.nanmax(arr)))),aspect='auto')
        else:ax.imshow(arr,origin='lower',extent=(-180,180,-90,90),cmap=cmap,vmin=vmin,vmax=vmax,aspect='auto')
        for chain in land:ax.add_patch(Polygon(chain,closed=True,facecolor='#EEF0EE',edgecolor='#B4C1C4',lw=.22))
        ax.set_xlim(110,155);ax.set_ylim(5,47);ax.set_xticks([]);ax.set_yticks([])
        for sp in ax.spines.values():sp.set_visible(True);sp.set_color(LINE);sp.set_linewidth(.5)
        ax.set_title(label,fontsize=8,pad=4,color=INK)
        ax.text(.5,-.17,unit,transform=ax.transAxes,ha='center',fontsize=6.6,color=GRAY)
    base.text(.2,.26,'同日示例 · 2024-02-29 · 1°',ha='center',fontsize=7,color='#58717E')
    base.text(.2,.16,'空间聚合与有效支持标记',ha='center',fontsize=7.8,color=BLUE)
    for i,(label,n) in enumerate([('活动历史',21),('＋SST与覆盖',25),('＋静态锋面',28),('＋历史扩展',36)]):
        y=.79-i*.14
        base.add_patch(Rectangle((.43,y-.055),.16,.105,facecolor=PALE if i<3 else '#DDECEF',edgecolor='none'))
        base.add_patch(Rectangle((.43,y-.055),.004,.105,facecolor=BLUE if i<3 else ORANGE,edgecolor='none'))
        base.text(.445,y,label,va='center',fontsize=7.5);base.text(.58,y,str(n),ha='right',va='center',fontsize=7,color=BLUE)
    for y,text in [(.76,'小时回归'),(.56,'残差修正'),(.36,'区域排序')]:
        base.text(.71,y,text,ha='center',va='center',fontsize=8.4)
        base.plot([.65,.77],[y-.065,y-.065],color=LINE,lw=.7)
    base.text(.91,.76,'逐格误差',ha='center',fontsize=8.4)
    base.text(.91,.68,'MAE / RMSE',ha='center',fontsize=7,color='#58717E')
    base.text(.91,.48,'选格损失',ha='center',fontsize=8.4)
    base.text(.91,.40,'共同观测支持',ha='center',fontsize=7,color='#58717E')
    base.text(.91,.23,'周块区间',ha='center',fontsize=8.4,color=BLUE)
    for start,end in [(.397,.422),(.597,.628),(.785,.817)]:
        base.add_patch(FancyArrowPatch((start,.57),(end,.57),arrowstyle='-|>',mutation_scale=8,color=BLUE,lw=.8))
    base.plot([.012,.995],[.07,.07],color=LINE,lw=.6)
    base.text(.012,.013,'季度前推',fontsize=7.2,color=BLUE)
    base.text(.19,.013,'训练 / 验证选择 / 测试',fontsize=7.2,color='#58717E')
    base.text(.55,.013,'覆盖控制 · 错位对照 · 固定历史',fontsize=7.2,color='#58717E')
    save(fig,'fig1_framework')
    # Prediction dot plot with precise reference lines, no truncated bars.
    m=data['global']['runs'][0]['metrics'];keys=['persistence','mean30','lgb_activity_raw','lgb_coverage_raw','lgb_static_raw','lgb_dynamic_raw','residual_dynamic']
    labels=['持续性','30日均值','活动历史','SST及覆盖','静态锋面','扩展锋面','残差修正'];v=np.array([m[k]['mae'] for k in keys])
    y=np.array([0,1,2.35,3.35,4.35,5.35,6.7]);fig=plt.figure(figsize=(3.35,2.35));ax=fig.add_axes([.29,.19,.59,.74])
    ax.set_ylim(7.35,-.75);ax.set_xlim(52,61.8)
    for i,z in enumerate(v):
        c=ORANGE if i==5 else BLUE if i in [2,3,4] else GRAY
        ax.plot([52,z],[y[i],y[i]],color='#DCE5E9',lw=.7,zorder=1)
        ax.scatter([z],[y[i]],s=24,color=c,zorder=3)
        ax.text(1.015,y[i],f'{z:.2f}',transform=ax.get_yaxis_transform(),va='center',fontsize=7.7,fontweight='bold' if i in [2,5] else 'normal',color=c)
    ax.axvline(v[2],color=BLUE,ls=(0,(2,3)),lw=.65,alpha=.55)
    ax.set_yticks(y,labels);ax.tick_params(axis='y',length=0,pad=8)
    ax.set_xticks([52,54,56,58,60]);ax.set_xlabel('MAE / 船·小时',labelpad=5)
    ax.xaxis.grid(color=PALE,lw=.55);ax.set_axisbelow(True)
    fig.text(.29,.98,'活动历史提供主要预测力',fontsize=8.6,fontweight='bold',va='top')
    save(fig,'fig2_prediction')
    def forest(items,name,xlabel,colors=None,height=2.05,labels=None):
        fig=plt.figure(figsize=(3.35,height));ax=fig.add_axes([.27,.21,.55,.67])
        lo=min(r['ci95'][0] for _,r in items);hi=max(r['ci95'][1] for _,r in items);span=max(hi-lo,1e-9)
        ax.set_xlim(lo-.07*span,hi+.08*span);ax.set_ylim(len(items)-.45,-.8)
        for i,(label,r) in enumerate(items):
            c=colors[i] if colors else BLUE
            if i%2==0:ax.axhspan(i-.42,i+.42,color='#F6F8F9',zorder=-2)
            ax.plot(r['ci95'],[i,i],color=c,lw=1.45,solid_capstyle='round')
            ax.plot([r['point']],[i],marker='D',markersize=4.5,color=c,zorder=3)
            ax.text(1.045,i,f'{r["point"]:+.2f}',transform=ax.get_yaxis_transform(),va='center',fontsize=7.6,color=c)
        ax.axvline(0,color='#6D828C',ls=(0,(2,3)),lw=.7,zorder=-1)
        ax.set_yticks(range(len(items)),[x[0] for x in items]);ax.tick_params(axis='y',length=0,pad=6)
        ax.set_xlabel(xlabel,labelpad=5,fontsize=7.3);ax.spines['bottom'].set_color(LINE);ax.xaxis.grid(color='#ECF1F3',lw=.5);ax.set_axisbelow(True)
        fig.text(.027,.96,'条件 / 种子',fontsize=7,color=GRAY,va='top');fig.text(.84,.96,'改善量',fontsize=7,color=GRAY,va='top')
        if labels:
            for i,(text,color) in enumerate(labels):fig.text(.27+i*.29,.96,text,color=color,fontsize=7.2,va='top')
        save(fig,name)
    forest([(f'{r["horizon"]}天 / {r["seed"]}',r['gains']['joint_dynamic_gain_raw']) for r in data['global']['runs']],
           'fig3_front_robustness','MAE改善 / 船·小时',height=2.2)
    items=[]
    for stage,key,label in [('regional','ranking_over_regression','名次'),('utility','utility_vs_regression','效用')]:
        items.extend((f'{label} / {r["seed"]}',r['comparisons'][key]) for r in data[stage]['runs'])
    forest(items,'fig4_objective','相对回归的选格损失改善 / 船·小时',[BLUE]*3+[ORANGE]*3,height=2.6)
    forest([(f'3天 / {r["seed"]}',r['quarters']['Q2']['gain']) for r in data['fixed']['runs']],
           'fig5_q2_control','选格损失改善 / 船·小时',height=1.95)
    # Faceted quarterly controls on a shared scale.
    fig,axs=plt.subplots(1,3,figsize=(3.35,2.0),sharex=True,sharey=True)
    for j,q in enumerate(['Q2','Q3','Q4']):
        ax=axs[j];c=[BLUE,ORANGE,GRAY][j]
        for i,r in enumerate(data['fixed']['runs']):
            v=r['quarters'][q]['gain'];ax.plot(v['ci95'],[i,i],color=c,lw=1.2);ax.scatter(v['point'],i,s=18,c=c)
        ax.axvline(0,c='#A6B7BF',ls='--',lw=.6);ax.set_title(q,fontsize=8.5,fontweight='bold',color=c)
        ax.set_yticks([0,1,2],['42','2026','7']);ax.set_xlim(-205,150);ax.set_xticks([-150,0,150]);ax.tick_params(axis='y',length=0)
        ax.grid(axis='x',color=PALE,lw=.5);ax.set_axisbelow(True);ax.invert_yaxis()
    axs[0].set_ylabel('训练种子',fontsize=7.5);fig.supxlabel('选格损失改善 / 船·小时',fontsize=7.5,y=.03)
    fig.subplots_adjust(wspace=.12,bottom=.25,left=.18,right=.99,top=.8)
    save(fig,'figA1_fixed_history')
    # Coastline study map, query-circle footprints, index markers.
    from run_regional_ranking_experiments import AREAS
    fig=plt.figure(figsize=(7,2.65));ax=fig.add_axes([.03,.15,.94,.78]);ax.set_facecolor('#F1F6F7')
    for chain in land:ax.add_patch(Polygon(chain,closed=True,facecolor='#D9E1E3',edgecolor='white',lw=.3,zorder=2))
    for n,(name,(lon,lat)) in enumerate(AREAS.items(),1):
        bearing=np.linspace(0,2*np.pi,100);dist=500/6371;phi=np.deg2rad(lat);lam=np.deg2rad(lon)
        pp=np.arcsin(np.sin(phi)*np.cos(dist)+np.cos(phi)*np.sin(dist)*np.cos(bearing))
        ll=lam+np.arctan2(np.sin(bearing)*np.sin(dist)*np.cos(phi),np.cos(dist)-np.sin(phi)*np.sin(pp))
        xy=np.column_stack([np.rad2deg(ll),np.rad2deg(pp)])
        ax.add_patch(Polygon(xy,facecolor=BLUE,alpha=.13,edgecolor=BLUE,lw=.6,zorder=3))
        if xy[:,0].max()>180:ax.add_patch(Polygon(xy-[360,0],facecolor=BLUE,alpha=.13,edgecolor=BLUE,lw=.6,zorder=3))
        if xy[:,0].min()<-180:ax.add_patch(Polygon(xy+[360,0],facecolor=BLUE,alpha=.13,edgecolor=BLUE,lw=.6,zorder=3))
        ax.scatter(lon,lat,s=11,color=ORANGE,zorder=4)
        dx,dy=(8,9) if n not in [1,6,10] else (-9,-12)
        ax.annotate(str(n),(lon,lat),xytext=(dx,dy),textcoords='offset points',fontsize=7.5,color=INK,
                    arrowprops={'arrowstyle':'-','lw':.4,'color':GRAY},ha='center',va='center',zorder=5)
    ax.set_xlim(-180,180);ax.set_ylim(-65,80);ax.set_aspect('equal');ax.set_xticks([-180,-90,0,90,180]);ax.set_yticks([-60,0,60])
    ax.set_xticklabels(['180°','90°W','0°','90°E','180°']);ax.set_yticklabels(['60°S','0°','60°N'])
    ax.grid(color='white',lw=.55,zorder=0);ax.spines['bottom'].set_color(LINE)
    fig.text(.035,.025,'●  固定区域中心',color=ORANGE,fontsize=8);fig.text(.26,.025,'浅蓝范围：500 km 查询圈',color=BLUE,fontsize=8)
    fig.text(.965,.025,'Natural Earth 1:110m',ha='right',fontsize=6.7,color=GRAY)
    save(fig,'figA2_regions')
    # Evidence architecture as linked artifacts and actions, not a row of identical cards.
    fig=plt.figure(figsize=(7,2.1));ax=fig.add_axes([0,0,1,1]);ax.set_xlim(0,10);ax.set_ylim(0,3);ax.axis('off')
    for x,label in [(.02,'01  数据产品'),(2.55,'02  数值服务'),(5.05,'03  交互分析'),(7.65,'04  证据对象')]:ax.text(x,2.84,label,fontsize=9,fontweight='bold')
    for i,(title,sub) in enumerate([('海温与锋面','原始日期 / 版本'),('活动与在场','目标值 / 支持状态')]):
        y=2.05-i*.85;ax.add_patch(Ellipse((1.12,y),2.1,.26,facecolor=PALE,edgecolor=LINE,lw=.7))
        ax.plot([.07,.07],[y-.45,y],c=LINE,lw=.7);ax.plot([2.17,2.17],[y-.45,y],c=LINE,lw=.7)
        ax.add_patch(Ellipse((1.12,y-.45),2.1,.26,facecolor='white',edgecolor=LINE,lw=.7))
        ax.text(1.12,y-.16,title,ha='center',fontsize=8);ax.text(1.12,y-.42,sub,ha='center',fontsize=6.5,color=GRAY)
    for y,text in [(2.0,'视域查询与聚合'),(1.42,'同格历史比较'),(.84,'模型推理与缓存')]:
        ax.add_patch(Rectangle((2.57,y-.2),2.0,.43,facecolor=PALE,edgecolor='none'));ax.text(3.57,y,text,ha='center',va='center',fontsize=8)
    for y,text in [(2.0,'日期与海域选择'),(1.42,'图层叠加 / 回放'),(.84,'候选与方法比较')]:
        ax.text(6.1,y,text,ha='center',va='center',fontsize=8);ax.plot([5.2,7.05],[y-.25,y-.25],c=LINE,lw=.55)
    ax.add_patch(Rectangle((7.7,.55),2.22,1.75,facecolor='#F7F9F9',edgecolor=LINE,lw=.65))
    for i,text in enumerate(['资料日期','来源与版本','有效支持','结果与方法依据']):
        y=2.05-i*.38;ax.scatter(7.9,y,s=8,color=BLUE);ax.text(8.08,y,text,va='center',fontsize=7.7)
    for st,en in [(2.2,2.5),(4.62,5.07),(7.1,7.62)]:ax.add_patch(FancyArrowPatch((st,1.45),(en,1.45),arrowstyle='-|>',mutation_scale=8,color=BLUE,lw=.8))
    ax.plot([.02,9.95],[.23,.23],color=LINE,lw=.6);ax.text(.02,.015,'历史研究产品与近期候选分版',color=BLUE,fontsize=7.6)
    ax.text(9.95,.015,'数值计算与证据呈现分离',ha='right',color=GRAY,fontsize=7.6)
    save(fig,'fig6_system')
    print(json.dumps({'output':str(out),'figures':8,'coastline_source':'Natural Earth 5.1.2 via repository basemap'},ensure_ascii=False))


if __name__=='__main__':main()
