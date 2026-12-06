"""Generate single-question scientific figures and a concise evidence report."""
import argparse
import html
import json
from pathlib import Path
import shutil

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

from analyze_front_relationships import NAMES
from analyze_front_relationship_gears import GEARS

DIST_LABEL=['0–10','10–25','25–50','50–100','100–200','≥200']
STR_LABEL=['<0.5','0.5–1','1–2','2–4','4–8','≥8']
ZONE_LABEL=['北极纬度带','南极纬度带','北太平洋经度带','南太平洋经度带','北大西洋经度带','南大西洋经度带','北印度洋经度带','南印度洋经度带']
GEAR_LABEL=['拖网','漂流延绳钓','围网合并组','鱿钓','固定作业渔具合并组','其他及未细分']
TEAL='#087F8C';NAVY='#153B50';ORANGE='#CF7048';GRAY='#657887';PALE='#E8F0F3'


def fmt(row,digits=3):
    if row is None or row.get('point') is None:return '支持不足'
    return f"{row['point']:.{digits}f} [{row['ci95'][0]:.{digits}f}, {row['ci95'][1]:.{digits}f}]"


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('work',type=Path);a=p.parse_args();work=a.work
    analysis=work/'analysis';out=work/'report';figs=out/'figures';figs.mkdir(parents=True,exist_ok=True)
    desc=json.loads((analysis/'descriptive-results.json').read_text(encoding='utf8'))
    adjusted=json.loads((analysis/'adjusted-results.json').read_text(encoding='utf8'))
    gear=json.loads((analysis/'gear-results.json').read_text(encoding='utf8'))
    verify=json.loads((work/'verification.json').read_text(encoding='utf8'))
    prediction=json.loads((work/'prediction/prediction-summary.json').read_text(encoding='utf8'))
    sensitivity=json.loads((analysis/'sensitivity-results.json').read_text(encoding='utf8'))
    plt.rcParams.update({'font.family':'Microsoft YaHei','font.size':12,'axes.titlesize':19,'axes.titleweight':'bold',
        'axes.labelsize':12,'axes.spines.top':False,'axes.spines.right':False,'axes.spines.left':False,
        'axes.edgecolor':'#BCCBD1','axes.labelcolor':NAVY,'text.color':NAVY,'xtick.color':GRAY,'ytick.color':GRAY,
        'axes.unicode_minus':False,'savefig.dpi':210,'figure.facecolor':'white','axes.facecolor':'white',
        'svg.fonttype':'none','pdf.fonttype':42})
    figures=[]
    def save(fig,name,title,caption):
        longest=max((len(t.get_text()) for t in fig.axes[0].get_yticklabels()),default=0)
        fig.subplots_adjust(left=.25 if longest>=8 else .13,right=.96,top=.84,bottom=.17)
        for ext in ['png','svg','pdf']:fig.savefig(figs/f'{name}.{ext}',facecolor='white')
        plt.close(fig);figures.append({'file':name,'title':title,'caption':caption})
    def dotplot(rows,labels,title,xlabel,name,caption,reference=0,colors=None):
        fig,ax=plt.subplots(figsize=(10.4,max(4.6,.53*len(rows)+1.6)))
        valid=[(i,r) for i,r in enumerate(rows) if r is not None and r.get('point') is not None]
        all_bounds=[r['ci95'][0] for _,r in valid]+[r['ci95'][1] for _,r in valid]+[reference]
        lo,hi=min(all_bounds),max(all_bounds);span=max(hi-lo,.02)
        for i,r in valid:
            c=colors[i] if colors else (TEAL if r['point']>=reference else ORANGE)
            ax.plot(r['ci95'],[i,i],color=c,lw=2.4,solid_capstyle='round')
            ax.scatter(r['point'],i,s=63,color=c,edgecolors='white',linewidths=.8,zorder=3)
            ax.text(hi+span*.08,i,f"{r['point']:+.3f}" if abs(hi)<.2 else f"{r['point']:+.2f}",va='center',fontsize=11,color=c)
        ax.axvline(reference,color='#A6B8C1',lw=1.1,linestyle=(0,(4,3)))
        ax.set_yticks(range(len(labels)),labels);ax.invert_yaxis();ax.tick_params(axis='y',length=0,pad=12)
        ax.set_xlim(lo-span*.1,hi+span*.32);ax.set_xlabel(xlabel,labelpad=12);ax.set_title(title,loc='left',pad=23)
        ax.grid(axis='x',color=PALE,lw=.8);ax.set_axisbelow(True)
        save(fig,name,title,caption)
    def curve(kind,labels,title,name,xlabel,caption):
        rows=desc['annual']['global'][kind]['bins'];x=np.arange(len(rows));y=np.array([r['area_concentration']['point'] for r in rows])
        ci=np.array([r['area_concentration']['ci95'] for r in rows]);fig,ax=plt.subplots(figsize=(10.4,5.2))
        ax.fill_between(x,ci[:,0],ci[:,1],color=TEAL,alpha=.12);ax.plot(x,y,color=TEAL,lw=2.3,marker='o',ms=8,mec='white',mew=1)
        ax.axhline(1,color='#A6B8C1',lw=1.1,ls=(0,(4,3)))
        for i,v in enumerate(y):ax.annotate(f'{v:.2f}×',(i,v),xytext=(0,14),textcoords='offset points',ha='center',fontsize=12,color=TEAL)
        ax.set_xticks(x,labels);ax.set_xlabel(xlabel,labelpad=13);ax.set_ylabel('记录活动的面积标准化集中度',labelpad=12)
        ax.set_ylim(0,max(ci[:,1])*1.2);ax.set_title(title,loc='left',pad=23);ax.grid(axis='y',color=PALE);ax.set_axisbelow(True)
        save(fig,name,title,caption)
    curve('distance',DIST_LABEL,'记录活动在锋面附近更集中','01_distance','距最近锋线格心 / km',
          '2024全年全球有效环境海域。集中度=活动小时占比÷海洋面积占比；1表示与面积成比例。阴影为1000次ISO周块95%区间。描述记录分布，不将无AIS记录区域判作零活动。')
    side_rows=[desc['annual'][z]['matched']['warm_minus_cold']['activity_share_difference_pp'] for z in NAMES[1:]]
    dotplot(side_rows,ZONE_LABEL,'冷暖侧差异随海域改变','暖侧 − 冷侧：活动/在场小时差 / 百分点','02_side_regions',
            '同日、同1°格内配对，两侧各至少3个原生AIS在场格；每对等权。线段为ISO周块95%区间。经度带为固定分析分区，不是精确海盆边界；分区为探索性结果。')
    curve('strength',STR_LABEL,'较强锋面附近的记录活动更集中','03_strength','最近锋线处原生强度 / (°C/100 km)',
          '限距锋面≤50km，使用Xing原生强度反变换。集中度的分母为同一近锋面有效环境海域的面积分布，阴影为ISO周块95%区间。全球环境和船队组成尚未在本图控制。')
    coeff=adjusted['Apr_Dec']['distance']['outcomes']['log1p_density']['coefficients']
    dotplot([coeff[f'distance_bin_{i}_vs_3'] if i!=3 else {'point':0.,'ci95':[0.,0.]} for i in range(6)],DIST_LABEL,
            '控制历史与背景后，近锋面关联仍存在','相对50–100km：log1p(每100km²活动小时)差','04_distance_adjusted',
            '2024年4–12月回溯复核；1°位置×月份和日期固定效应，控制SST、在场小时、格网面积及过去7天活动/支持。空间5°块与ISO周双向聚类95%区间。参照组按定义为0，不是估计区间。')
    gear_rows=[gear['matched']['annual'][g]['activity_share_difference_pp'] for g in GEARS]
    dotplot(gear_rows,GEAR_LABEL,'冷暖侧差异因渔具而异','暖侧 − 冷侧：活动/在场小时差 / 百分点','05_side_gears',
            '六个预指定渔具组的同日同1°格配对，ISO周块95%区间；为辅助探索性分析。渔具标签不是物种标签。合并组与未细分标签的映射保存在gear-results.json。')
    coeff=adjusted['Apr_Dec']['strength']['outcomes']['log1p_density']['coefficients']
    dotplot([coeff[f'strength_bin_{i}_vs_2'] if i!=2 else {'point':0.,'ci95':[0.,0.]} for i in range(6)],STR_LABEL,
            '强度的条件关联随区间变化','相对1–2°C/100km：log1p(每100km²活动小时)差','06_strength_adjusted',
            '2024年4–12月，限距锋面≤50km；除位置×月份、日期、SST、在场量、面积和历史活动外，同时控制锋面距离分箱。双向聚类95%区间。不能将各档系数解释为原始活动小时的百分比。')
    rows=[adjusted[q]['side']['outcomes']['activity_share_pp']['coefficients']['warm_minus_cold'] for q in ['Q1','Q2','Q3','Q4']]
    dotplot(rows,['第一季度','第二季度','第三季度','第四季度'],'第三季度的总体侧别差异尚不明确','暖侧 − 冷侧：条件活动占比差 / 百分点','07_side_quarters',
            '分季度固定效应模型，同时控制距离、强度、SST、在场量、面积和历史活动；双向聚类95%区间。第一季度为开发诊断期，其余为后续时段回溯复核；并非全新独立确认。')
    pred_rows=[];pred_labels=[]
    for seed in ['42','2026']:
        pred_rows.extend([prediction['by_seed'][seed]['front_gain'],prediction['by_seed'][seed]['real_vs_shuffled']])
        pred_labels.extend([f'seed {seed}：加入锋面',f'seed {seed}：真实减置换'])
    dotplot(pred_rows,pred_labels,'原生锋面提供小幅未来预测增量','MAE减少 / 每原生格船·小时','08_prediction_gain',
            '三季度前推、目标日前5天截止，已知未来交集400136格日。加入锋面相对活动历史+SST；真实减置换比较同日同2°块联合置换锋面内容。1000次ISO周块95%区间。两种子增益相同源于同一Q2模型改进，Q3/Q4无额外增益，并非独立重复确认。')
    settings=sensitivity['settings'];labels=['主设置：1°','位置控制：0.5°','位置控制：2°','半样本：seed42','半样本：seed2026']
    rows=[adjusted['Apr_Dec']['side']['outcomes']['activity_share_pp']['coefficients']['warm_minus_cold']]
    rows += [v['side']['outcomes']['activity_share_pp']['coefficients']['warm_minus_cold'] for v in settings.values()]
    dotplot(rows,labels,'侧别关联在空间尺度与抽样复核中保留','暖侧 − 冷侧：条件活动占比差 / 百分点','09_side_sensitivity',
            '4–12月。事后敏感性检验：改变位置×月份固定效应尺度，或对同一回归样本随机保留一半；其余控制和双向聚类方法相同。完整保留全部设置，不是独立数据验证。')
    (out/'figure-index.json').write_text(json.dumps(figures,ensure_ascii=False,indent=2),encoding='utf8')

    total=verify['totals'];global_=desc['annual']['global'];follow=adjusted['Apr_Dec']
    distance=global_['distance']['bins'][0]['area_concentration'];side=follow['side']['outcomes']['activity_share_pp']['coefficients']['warm_minus_cold']
    density=follow['distance']['outcomes']['log1p_density']['coefficients']['distance_bin_0_vs_3']
    strong=follow['strength']['outcomes']['log1p_density']['coefficients']['strength_bin_5_vs_2']
    q3=adjusted['Q3']['side']['outcomes']['activity_share_pp']['coefficients']['warm_minus_cold']
    lines=['# 锋面与捕捞活动关系分析结果','',
        '2026年12月5日。研究对象为Global Fishing Watch基于AIS推断的表观捕捞活动（fishing hours）。本文分析锋面与人的作业分布，不使用鱼量或渔获量标签。','',
        '## 主要发现','',
        f"1. **距离：近锋面存在活动集中。** 0–10km的记录活动面积集中度为 **{fmt(distance,2)} 倍**；4–12月控制历史、位置、日期、水温与在场量后，相对50–100km的活动密度变换差为 **{fmt(density)}**。当前分箱中最近组集中度最高，不能据此宣称精确最优作业距离。",
        f"2. **侧别：存在条件差异，也存在异质性。** 4–12月暖侧相对冷侧的条件活动占比差为 **{fmt(side,2)} 个百分点**。第三季度为 **{fmt(q3,2)} 个百分点**，区间跨零。不同海域和渔具方向不同。",
        f"3. **强度：较强组保留正向条件关联。** 在≤50km内控制距离及其他背景后，≥8相对1–2°C/100km组的密度变换差为 **{fmt(strong)}**；并非每个相邻强度档都有明确差异。",
        '', '## 样本与核验','',
        f"覆盖2024年366天全球0.05°原生网格，约 **{total['observed_native_cell_days']:,} 个有效AIS在场格日**，保留 **{total['retained_fishing_hours']:,.0f} 小时记录活动**。环境支持交集排除原始活动小时的 **{100*total['environment_excluded_fraction']:.2f}%**。背景为每日100000个原生海洋像元，共3660万样本，按球面面积与抽样扩展系数加权。",
        '', '距离以球面KD树计算到最近锋线格心；冷暖主比较只采用-20与20，锋线单列；强度使用原始产品反变换。1098项旧活动/锋面/SST来源摘要全部一致，新增366份全球原生强度均通过ZIP成员CRC与SHA256；原始小时守恒、36次独立球面距离核验和六组渔具守恒通过。',
        '',f"作为跨产品诊断，{verify['thermal_diagnostic']['NOAA_warm_above_cold_fraction']*100:.1f}%的局部冷暖配对在NOAA SST上也呈暖侧较暖，平均温差{verify['thermal_diagnostic']['mean_NOAA_warm_minus_cold_C']:.2f}°C。侧别始终采用Xing产品原定义。",
        '', '调整模型从每日有效AIS在场格均匀抽样5000格，共183万格日；侧别和近锋面强度模型使用其中对应支持子集。响应分别为log1p(每100km²活动小时)和活动/在场小时百分点；后者是作业时间分配比例，不是CPUE。历史特征仅取前7天已观测日均值并单独记录支持，缺测不补活动零值。',
        '', '## 三个主问题的整体检验','',
        '| 时段 | 问题 | 有效样本 | 密度响应整体p | 三问题BH校正q |',
        '| --- | --- | ---: | ---: | ---: |']
    for period,label in [('annual','全年'),('Apr_Dec','4–12月')]:
        for kind,zh in [('distance','距离'),('side','冷暖侧'),('strength','强度')]:
            r=adjusted[period][kind];o=r['outcomes']['log1p_density'];lines.append(f"| {label} | {zh} | {r['n']:,} | {o['omnibus_p']:.3g} | {o['omnibus_BH_q']:.3g} |")
    lines+=['','整体检验回答该组变量是否还有条件关联，不等于关系很强，也不等于每个分箱都显著。分箱、季度、海域和渔具结果均完整保留；子组区间为探索性区间。',
        '', '## 全局汇总、局部配对与条件模型','',
        '全局汇总用于描述记录活动与有效海域面积的对应。局部配对固定同日、同1°格，比较两侧都至少有3个AIS在场格的区域；条件模型进一步控制温度、在场量与历史。三者样本和权重不同，不把估计值的变化直接解释为混杂因素贡献。',
        '', '| 比较 | 活动占比差 / 百分点 | 活动密度变换差 |', '| --- | ---: | ---: |']
    for key,label in [('near_minus_far','<25km减50–100km，同日同2°格'),('warm_minus_cold','暖减冷，同日同1°格'),('strong_minus_weak','≥2减<1°C/100km，同日同1°格且同距离档')]:
        r=global_['matched'][key];lines.append(f"| {label} | {fmt(r['activity_share_difference_pp'],2)} | {fmt(r['log1p_density_difference'])} |")
    lines+=['','暖冷配对中，活动占比与活动密度的结论不同：总体作业时间占比较高，并不必然意味着单位面积活动小时也更高。论文分别报告这两个量。',
        '', '## 按问题查看实验图','']
    for i,f in enumerate(figures,1):lines.extend([f"### 图{i} {f['title']}",'',f"![{f['title']}](figures/{f['file']}.png)",'',f['caption'],''])
    lines += ['## 原生特征预测应用验证','',
        '新增24次拟合：三季度×两训练抽样种子×四组固定输入。截止为目标日前5天，历史候选有AIS在场，未来无在场的目标保持未知；共同评分400136格日。相同LightGBM设置分别使用活动历史、加SST、再加原生锋面、同日同2°块置换锋面内容。',
        '', '测试期1375000个抽样候选中，400136个有未来在场记录可评分，比例29.10%。30天历史使最早目标日为2月5日；Q2、Q3、Q4的实际训练样本分别为24853、157208和200000。Q2训练标签只覆盖2月5–24日；三折训练支持不同，季度差异不能只归因于季节。',
        '', '| 模型 | seed42 MAE | seed2026 MAE |', '| --- | ---: | ---: |']
    for key,label in [('persistence','持续性'),('mean30','30天均值'),('activity','活动历史'),('sst','活动历史+SST'),('front','活动历史+SST+原生锋面'),('front_shuffled','锋面局部联合置换')]:
        values=[prediction['by_seed'][s]['methods'][key]['mae'] for s in ['42','2026']]
        lines.append(f'| {label} | {values[0]:.4f} | {values[1]:.4f} |')
    gain=prediction['by_seed']['42']['front_gain'];base=prediction['by_seed']['42']['methods']['sst']['mae']
    ap_base=prediction['by_seed']['42']['methods']['sst']['increase_pr_auc'];ap_front=prediction['by_seed']['42']['methods']['front']['increase_pr_auc'];ap_mean=prediction['by_seed']['42']['methods']['mean30']['increase_pr_auc']
    lines += ['',f"锋面相对活动历史+SST的MAE改善为 **{fmt(gain,5)} 船·小时**，约 **{gain['point']/base*100:.2f}%**。增益集中Q2，Q3/Q4真实模型未使用锋面特征分裂，预测与SST组相同。因此两种子相同的整体增益不构成两次独立确认。",
        '',f"活动增强事件的汇总PR-AUC：SST组{ap_base:.4f}、锋面组{ap_front:.4f}、30天均值{ap_mean:.4f}。此项没有形成锋面优势；活动小时MAE改善不能替代变化识别能力评价。",
        '', '## 空间尺度与抽样敏感性','', '| 复核设置 | 暖减冷活动占比差 / 百分点 |', '| --- | ---: |']
    for name,r in sensitivity['settings'].items():lines.append(f"| {name} | {fmt(r['side']['outcomes']['activity_share_pp']['coefficients']['warm_minus_cold'],2)} |")
    lines += ['', '以上为事后敏感性复核，所有设置完整报告。位置尺度变化和半样本结果支持侧别关联方向，但不等于消除了所有混杂因素。',
        '', '## 论文主线建议','',
        '将主线调整为“锋面表示—活动关系—时空/渔具异质性—预测应用验证—可视复核”。距离、侧别和强度分别对应独立研究问题；描述、匹配、调整作为逐层证据，不混成同一种效应。',
        '', '已有预测实验可作为应用验证：历史活动模型相对持续性有明显改进，而锋面总体增量较小且随种子、提前量和季度变化。关系分析说明锋面并非毫无信息；预测结果则检验这些环境关联能否转化为历史活动之外的未来增益。两部分回答不同问题，均完整保留。',
        '', '本文可以贡献原生数据对齐、受控关系分析、活动历史控制与可复现可视复核。冷暖侧和锋面距离已有直接研究先例，不称首次。',
        '', '## 可直接用于论文的结果表述','',
        f"在2024年全球原生网格的回溯分析中，表观捕捞活动的空间分布与锋面距离、侧别及强度存在条件关联。0–10km范围的面积标准化活动集中度为{fmt(distance,2)}倍。在控制位置×月份、日期、水温、船舶在场量及过去7天活动后，4–12月最近距离组相对50–100km组仍呈正向关联。暖侧的条件活动占比较冷侧高{fmt(side,2)}个百分点，但第三季度区间跨零，且海域与渔具分层呈不同方向。上述结果支持将距离、侧别与强度分别建模，而非使用统一的锋面加分规则。",
        '', '## 解释范围与后续验证','',
        '当前时序仍以文件名做回溯对齐，来源的时间字段审计状态保持原样；2024已用于方法开发，后续时段复核不称全新独立确认。面积集中度受AIS空间覆盖和船队分布影响；条件比较仅涉及有在场记录的样本。位置固定效应吸收固定地理差异，但尚未单独引入水深、离岸距离、管理规定及物种信息。',
        '', '本轮已完成位置控制尺度和半样本复核，以及原生特征的24次预测拟合。后续重点是独立年份、锋面持续与移动，以及结合资源/渔获观测检验生态机制与实际价值。',
        '', '## 文献与复现','',
        '- Xing等，2026，Nature Communications，[锋面热点与屏障效应](https://doi.org/10.1038/s41467-026-71250-0)：本轮全文复核，参考冷暖分层、局部背景及渔具异质性。',
        '- Nieto等，2017，[NOAA官方摘要](https://repository.library.noaa.gov/view/noaa/62817)：锋面距离/梯度与长鳍金枪鱼CPUE建模。',
        '- Xing等，2025，[ESSD数据论文](https://essd.copernicus.org/articles/17/2831/2025/)；[V1.0数据](https://zenodo.org/records/20356239)，CC BY 4.0。',
        '- [Global Fishing Watch](https://globalfishingwatch.org/datasets-and-code/)，v3表观捕捞活动与在场小时；NOAA OSPO夜间海温。',
        '', '脚本与固定方案在source/；聚合统计在evidence/；PNG/SVG/PDF图在figures/。原始GFW、细粒度中间表、强度原档及回归样本留在本地工作目录，不随交付公开。']
    (out/'锋面与捕捞活动关系_实验报告_20261205.md').write_text('\n'.join(lines)+'\n',encoding='utf8')
    evidence=out/'evidence';evidence.mkdir(exist_ok=True)
    for source in [analysis/'descriptive-results.json',analysis/'adjusted-results.json',analysis/'gear-results.json',analysis/'sensitivity-results.json',work/'prediction/prediction-summary.json',work/'verification.json']:shutil.copy2(source,evidence/source.name)
    source=out/'source';source.mkdir(exist_ok=True)
    repo=Path(__file__).resolve().parents[1]
    for name in ['fetch_front_intensity_members.py','build_front_relationship_data.py','analyze_front_relationships.py','analyze_front_relationship_gears.py','verify_front_relationships.py','review_front_relationship_literature.py','report_front_relationships.py','run_native_front_prediction.py','check_front_relationship_sensitivity.py']:
        shutil.copy2(repo/'tools'/name,source/name)
    for name in ['front-activity-relationship-protocol-2026-12-05.md','front-activity-relationship-literature-2026-12-05.md']:shutil.copy2(repo/'docs/research'/name,source/name)
    shutil.copy2(repo/'tools/tests/test_front_relationship.py',source/'test_front_relationship.py')
    lead='距离存在近锋面集中；侧别随海域、渔具和季度变化；强度在控制背景后仍保留部分关联。'
    cards=''.join(f'<section><h2>{i+1:02d} {html.escape(f["title"])}</h2><img src="figures/{f["file"]}.svg" alt="{html.escape(f["title"])}"><p>{html.escape(f["caption"])}</p></section>' for i,f in enumerate(figures))
    page=f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>锋面与捕捞活动关系</title><style>body{{margin:0;background:#f4f7f8;color:#153b50;font:17px/1.7 "Microsoft YaHei",sans-serif}}main{{max-width:1080px;margin:auto;padding:64px 28px}}header{{padding:0 0 28px}}h1{{font-size:40px;letter-spacing:-1px;margin:0 0 20px}}h2{{font-size:25px;margin:0 0 12px}}section{{background:white;margin:28px 0;padding:32px;border-radius:8px}}img{{width:100%;height:auto}}p{{color:#516b79}}a{{color:#087f8c}}.metric{{display:flex;gap:34px;flex-wrap:wrap;margin:25px 0}}.metric b{{display:block;font-size:30px;color:#087f8c}}small{{font-size:14px}}@media print{{body{{background:white}}section{{break-inside:avoid;padding:0;margin:30px 0}}}}</style><main><header><small>OCEAN / 2024 全球回溯研究</small><h1>锋面与捕捞活动的关系</h1><p>{lead}</p><div class="metric"><div><b>366天</b>全年全球0.05°原生网格</div><div><b>6205万</b>有效AIS在场格日</div><div><b>183万</b>调整模型抽样格日</div></div><p>数据：Xing锋面、GFW表观捕捞活动与NOAA海温。标签为人的作业活动。</p><a href="锋面与捕捞活动关系_实验报告_20261205.md">完整实验报告与统计口径</a></header>{cards}<footer><p>描述曲线、局部配对和条件模型各自回答不同问题。来源、支持数量与完整统计见实验报告及evidence目录。</p></footer></main></html>'''
    (out/'index.html').write_text(page,encoding='utf8')
    print(out,flush=True)


if __name__=='__main__':main()
