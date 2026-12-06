"""Build honest comparison report and one-question-per-figure artifacts."""
from pathlib import Path
import json,shutil
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
ROOT=Path(__file__).resolve().parent.parent;REP=ROOT/'outputs/front-representation-baselines-20261206';CNN=ROOT/'outputs/cnn-comparison-20261206';OUT=ROOT/'outputs/front-method-comparison-20261206';OUT.mkdir(exist_ok=True)
R=json.loads((REP/'summary.json').read_text());N=json.loads((CNN/'summary.json').read_text());O=json.loads((ROOT/'outputs/front-relations-20261205/prediction/prediction-summary.json').read_text())['by_seed']['42'];m=R['by_seed']['42']['methods']
plt.rcParams.update({'font.family':'Microsoft YaHei','font.size':12,'axes.spines.top':False,'axes.spines.right':False,'savefig.bbox':'tight','figure.facecolor':'#FAF8F2','axes.facecolor':'#FAF8F2'})
labels=['锋线标记','锋区标记','近锋≤10 km','连续距离','距离＋侧别＋强度'];rows=[m[k]['gain_vs_sst'] for k in ['line_marker','front_zone','near10km','distance']]+[O['front_gain']]
fig,ax=plt.subplots(figsize=(8.5,4.3));yy=np.arange(5)[::-1]
for j,(y,r) in enumerate(zip(yy,rows)):
 ax.plot(r['ci95'],[y,y],color='#087F83',lw=3);ax.scatter([r['point']],[y],s=65,color='#087F83',zorder=3);ax.text(.0107,y,f'{r["point"]:+.4f}',va='center',color='#102E3A')
ax.axvline(0,color='#61747B',ls='--',lw=1);ax.set(yticks=yy,yticklabels=labels,xlim=(-.0017,.0122),xlabel='相对历史＋SST 的 MAE 改善 / 船·小时');ax.set_title('完整锋面表示的增量高于简化标记',loc='left',pad=20,fontweight='bold');ax.grid(axis='x',alpha=.2);fig.subplots_adjust(bottom=.25);fig.text(.01,.025,'共同400136格日；ISO周块95%区间；事后探索性比较',fontsize=10,color='#61747B')
for ext in ['png','svg','pdf']:fig.savefig(OUT/f'01-representation-gain.{ext}',dpi=200)
plt.close(fig)
nn=N['by_method'];names=['LightGBM：历史＋SST','LightGBM：完整锋面','3D卷积：无锋面','3D卷积：含锋面','残差3D：无锋面','残差3D：含锋面'];values=[O['methods']['sst']['mae'],O['methods']['front']['mae']]+[nn[k]['mae'] for k in ['conv3d_sst','conv3d_front','res3d_sst','res3d_front']]
fig,ax=plt.subplots(figsize=(8.5,4.5));y=np.arange(6)[::-1];ax.scatter(values,y,s=85,c=['#8A9D9A','#087F83','#A6C4BE','#087F83','#A6C4BE','#087F83']);
for a,b in zip(values,y):ax.text(a+.025,b,f'{a:.4f}',va='center')
ax.set(yticks=y,yticklabels=names,xlabel='共同测试集 MAE / 船·小时（越低越好）');ax.set_xlim(min(values)-.12,max(values)+.09);ax.set_title('相同目标与时间边界下的模型比较',loc='left',pad=20,fontweight='bold');ax.grid(axis='x',alpha=.2);fig.subplots_adjust(bottom=.25);fig.text(.01,.025,'卷积为邻域＋历史融合改编，seed42；同样本，非同输入维度；非原论文复现',fontsize=10,color='#61747B')
for ext in ['png','svg','pdf']:fig.savefig(OUT/f'02-model-mae.{ext}',dpi=200)
plt.close(fig)
text=['# 锋面表示与卷积对照实验','', '2026-12-06；新增24次提升树拟合与12次卷积拟合。旧实验数据、指标与PPT均未覆盖。','','## 1. 锋面表示是否只是补几列数据','','所有组固定历史＋SST、200树31叶L1、3时间折和原训练抽样；新增标记均由原产品字段派生。','', '| 表示 | MAE | 相对历史＋SST改善 | 95%周块区间 |','|---|---:|---:|---|']
for label,k in zip(labels[:-1],['line_marker','front_zone','near10km','distance']):
 a=m[k];g=a['gain_vs_sst'];text.append(f'| {label} | {a["mae"]:.6f} | {g["point"]:+.6f} | [{g["ci95"][0]:.6f}, {g["ci95"][1]:.6f}] |')
g=O['front_gain'];text.append(f'| 完整锋面 | {O["methods"]["front"]["mae"]:.6f} | {g["point"]:+.6f} | [{g["ci95"][0]:.6f}, {g["ci95"][1]:.6f}] |')
text+=['','完整表示优于四种简化表示，相对于连续距离额外改善.003032[.000912,.005497]。该结果支持原生结构表示的实用增量，不把成熟特征编码或LightGBM说成新算法。两个训练seed收益相同、主要来自Q2，不能算独立复制。','','![表示对照](01-representation-gain.png)','','## 2. 卷积模型如何比较','','按原文思路改编3D卷积与残差块：过去3个可用日期×3×3原生邻域，活动/在场/SST及可选锋面通道，附加相同历史统计/时空特征；加入缺失掩码。回归未来活动小时，L1损失。原论文是环境驱动二分类、随机切分，本实验改为原冻结时间前推及延迟5日，不能称复现。','', '| 方法 | 测试MAE | 相对完整LightGBM改善 | 95%周块区间 |','|---|---:|---:|---|']
for label,key in zip(names[2:],['conv3d_sst','conv3d_front','res3d_sst','res3d_front']):
 a=nn[key];g=a['gain_vs_lgb_front'];text.append(f'| {label} | {a["mae"]:.6f} | {g["point"]:+.6f} | [{g["ci95"][0]:.6f}, {g["ci95"][1]:.6f}] |')
text+=['','![模型对照](02-model-mae.png)','','本轮固定预算下完整锋面LightGBM的MAE最低；含锋面残差卷积比其高.037431，约1.03%。这支持当前管线选择，但不是神经网络充分调参后的普遍优劣结论。','','## 3. 各机制带来的变化','','正数表示后一模型MAE更低。','', '| 对照 | MAE改善 | 95%周块区间 |','|---|---:|---|']
for label,key in [('普通卷积加入锋面','conv3d_front_vs_conv3d_sst'),('残差卷积加入锋面','res3d_front_vs_res3d_sst'),('含锋面模型加入残差','res3d_front_vs_conv3d_front')]:
 a=N[key];text.append(f'| {label} | {a["point"]:+.6f} | [{a["ci95"][0]:.6f}, {a["ci95"][1]:.6f}] |')
text+=['','## 口径与局限','','共同400136有效目标；每折训练样本与seed42旧树模型一致，24/158/200k左右；验证集只选epoch，最多16epoch、patience4，不用测试选模型。每组分别以训练集统计标准化，缺失单独掩码。邻域环境仅从已有AIS在场格日取值，未观测邻域保留缺失，不当零活动；卷积获得更多邻域信息，因此是同目标/同时间边界的管线比较，不是严格同信息的纯算法归因。邻域3×3的物理尺度为0.15°，不同于论文约1°格网，也未提供原文深层环境；只测单seed、小网络和固定预算，不推断卷积普遍优劣。2024已经开发，属于事后回溯对照；CI为1000次ISO周块seed42未多重校正。表观活动标签不等于资源量，目标可评分覆盖率仍29.10%。','','## 来源','','原预测缓存SHA256：'+R['source_sha256'],'','representation-summary.json、cnn-summary.json含逐折与逐日统计、CI与训练记录，verification.json记录独立重算和重载核验。']
(OUT/'实验报告.md').write_text('\n'.join(text),encoding='utf8')
shutil.copy2(REP/'summary.json',OUT/'representation-summary.json');shutil.copy2(CNN/'summary.json',OUT/'cnn-summary.json')
print('report built',values)
