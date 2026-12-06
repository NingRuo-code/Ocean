"""Additional method and measured system figures for the single-column paper."""
from pathlib import Path
import json
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch,FancyArrowPatch
from PIL import Image
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'outputs/paper-polished-20261205/figures'

def main():
    plt.rcParams.update({'font.family':['Microsoft YaHei','Arial'],'font.size':10,
        'axes.unicode_minus':False,'pdf.fonttype':42,'svg.fonttype':'none'})
    ink='#193C47';teal='#087F83';gray='#61757D';orange='#BA754B'
    def save(fig,name):
        for ext in ['png','svg','pdf']:fig.savefig(OUT/f'{name}.{ext}',dpi=330,bbox_inches='tight',facecolor='white',pad_inches=.06)
        plt.close(fig)
    fig,ax=plt.subplots(figsize=(7,3.0));ax.set_xlim(0,10);ax.set_ylim(0,4.1);ax.axis('off')
    def box(x,y,w,h,t,c=teal,fill='#EEF6F2'):
        ax.add_patch(FancyBboxPatch((x,y),w,h,boxstyle='round,pad=0.025,rounding_size=.05',facecolor=fill,edgecolor=c,lw=.9))
        ax.text(x+w/2,y+h/2,t,ha='center',va='center',color=c,fontsize=10.5,fontweight='bold')
    def arrow(a,b,c=gray):ax.add_patch(FancyArrowPatch(a,b,arrowstyle='-|>',mutation_scale=11,color=c,lw=1.1,connectionstyle='angle3'))
    box(.1,1.7,1.8,.8,'逐日锋面序列',ink)
    for y,t in [(3.1,'侧别差'),(1.7,'持续与变化'),(.3,'有效历史支持')]:
        box(3.0,y,2.3,.8,t,teal if y>.4 else gray)
        arrow((1.9,2.1),(3,y+.4))
    ax.text(4.15,2.87,'暖侧比例 − 冷侧比例',ha='center',color=gray,fontsize=8.7)
    ax.text(4.15,1.46,'7/14日统计与1/7日变化',ha='center',color=gray,fontsize=8.7)
    box(7.0,1.7,2.7,.8,'动态锋面表示',teal,'#DDEFE7')
    for y in [3.5,2.1,.7]:arrow((5.3,y),(7,2.1))
    ax.text(8.35,1.12,'7项内容 + 1项支持率',ha='center',color=gray,fontsize=9)
    save(fig,'fig7_dynamic_design')
    fig,ax=plt.subplots(figsize=(7,2.5));ax.set_xlim(0,10);ax.set_ylim(0,3.4);ax.axis('off')
    box(.1,2.3,2.5,.7,'活动记忆',ink);box(.1,1.25,2.5,.7,'动态锋面表示');box(.1,.2,2.5,.7,'SST与有效支持',gray)
    box(3.7,1.25,2.0,.8,'联合特征 36维');box(6.6,1.25,1.4,.8,'提升树',ink);box(8.7,1.25,1.2,.8,'未来活动',teal)
    for y in [2.65,1.6,.55]:arrow((2.6,y),(3.7,1.65))
    arrow((5.7,1.65),(6.6,1.65));arrow((8,1.65),(8.7,1.65))
    ax.text(6.7,.4,'统一海格与截止时间 → 预测后在圈内选格',ha='center',color=gray,fontsize=9.5)
    save(fig,'fig8_joint_model')
    samples=json.loads((ROOT/'outputs/map-performance-20261205/browser-samples.json').read_text())
    fig,ax=plt.subplots(figsize=(6.5,2.45));colors=[gray,teal]
    for i,v in enumerate(['original','optimized']):
        vals=[r['ms'] for r in samples if r['variant']==v and r['scene']=='globe']
        ax.scatter(vals,[1-i+(j-2.5)*.032 for j in range(6)],s=32,color=colors[i],edgecolor='white',lw=.5,zorder=3)
    ax.set_yticks([1,0],['优化前','优化后']);ax.set_xlabel('SVG重绘耗时（ms）');ax.set_xlim(0,125);ax.set_ylim(-.35,1.35)
    ax.spines[['top','right','left']].set_visible(False);ax.grid(axis='x',color='#DDE4E4',lw=.7);ax.set_axisbelow(True)
    ax.text(86,.48,'中位数 73.50 → 7.45 ms\n重绘约加速 9.9 倍',ha='center',va='center',color=teal,fontsize=11,fontweight='bold')
    save(fig,'fig9_render_performance')
    # Real screenshots, combined without inventing UI or model output.
    fig,axes=plt.subplots(1,2,figsize=(7,3.25),gridspec_kw={'width_ratios':[1.55,1]})
    for ax,name,title in zip(axes,['region-focus.png','history-focus.png'],['区域预测与事后观测','同海域锋面变化']):
        ax.imshow(Image.open(ROOT/'outputs/ppt-elegant-20261205/assets'/name));ax.axis('off');ax.set_title(title,color=ink,fontsize=10,pad=9)
    fig.tight_layout(pad=.4);save(fig,'fig10_live_system')
    print('Added four figures with PNG/SVG/PDF sources')

if __name__=='__main__':main()
