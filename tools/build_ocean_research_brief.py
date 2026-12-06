"""Create a Chinese research briefing from audited experiment summaries."""
import argparse
import html
import json
from pathlib import Path
import shutil

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager
import numpy as np


def read(path):return json.loads(Path(path).read_text(encoding='utf-8'))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,default=Path('docs/reports/desktop-demo-2026-12-08/research-brief-2026-12-05'))
    a=p.parse_args();out=a.output;out.mkdir(parents=True,exist_ok=True);assets=out/'assets';assets.mkdir(exist_ok=True)
    available={f.name for f in font_manager.fontManager.ttflist}
    plt.rcParams.update({'font.family':next((n for n in ['Microsoft YaHei','SimHei','Noto Sans CJK SC'] if n in available),'DejaVu Sans'),
                         'axes.unicode_minus':False,'font.size':11,'axes.spines.top':False,'axes.spines.right':False,
                         'figure.facecolor':'white','axes.labelcolor':'#233c4b','text.color':'#183344'})
    previous=read('outputs/experiments/method-improvement-20261205/run1/report/analysis.json')
    regional=read('outputs/experiments/regional-ranking-20261205/run3/report/analysis.json')
    utility=read('outputs/experiments/utility-ranking-20261205/run1/report/analysis.json')
    fixed=read('outputs/experiments/fixed-history-front-20261205/run1/report/analysis.json')
    fits=previous['total_fitted_models']+regional['fits']+utility['fits']+fixed['fits'];assert fits==468
    evidence={'date':'2026-12-05','scope':'2024 retrospective development','completed_fits':fits,
              'global':previous,'regional':regional,'utility':utility,'fixed_history':fixed}
    (out/'evidence.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding='utf-8')
    colors=['#183e50','#178b98','#d18a3e'];primary=previous['runs'][0];m=primary['metrics']
    names=['持续性','30日均值','活动历史模型','＋静态锋面','＋扩展锋面','残差修正']
    keys=['persistence','mean30','lgb_activity_raw','lgb_static_raw','lgb_dynamic_raw','residual_dynamic']
    fig,ax=plt.subplots(figsize=(8.8,4.3));values=[m[k]['mae'] for k in keys]
    ax.barh(names,values,color=[colors[0],colors[0],colors[1],colors[1],colors[2],colors[0]],height=.58)
    for i,v in enumerate(values):ax.text(v+.25,i,f'{v:.2f}',va='center',fontsize=11)
    ax.set_xlim(0,66);ax.invert_yaxis();ax.set_xlabel('MAE（船·小时，越低越好）');ax.set_title('活动历史构成主要预测能力',loc='left',fontweight='bold',pad=17)
    fig.tight_layout();fig.savefig(assets/'01_prediction.png',dpi=180);plt.close(fig)
    def forest(items,title,filename,xlabel='MAE改善（船·小时，正值表示有帮助）'):
        fig,ax=plt.subplots(figsize=(8.8,4.3))
        for i,(label,r) in enumerate(items):
            color=colors[1] if r['point']>=0 else '#b37656'
            ax.plot(r['ci95'],[i,i],color=color,lw=3);ax.plot(r['point'],i,'o',color=color,ms=8)
        ax.axvline(0,color='#b2c1c7',ls='--');ax.set_yticks(range(len(items)),[x[0] for x in items]);ax.invert_yaxis()
        ax.set_xlabel(xlabel);ax.set_title(title,loc='left',fontweight='bold',pad=17)
        fig.tight_layout();fig.savefig(assets/filename,dpi=180);plt.close(fig)
    forest([(f'{r["horizon"]}天 · 种子{r["seed"]}',r['gains']['joint_dynamic_gain_raw']) for r in previous['runs']],
           '锋面增量随抽样与提前量变化','02_front_robustness.png')
    forest([(f'种子{r["seed"]}',r['comparisons']['ranking_over_regression']) for r in regional['runs']],
           '通用名次排序尚未优于小时回归','03_ranking.png','选区损失改善（船·小时，正值表示排序更好）')
    forest([(f'种子{r["seed"]}',r['quarters']['Q2']['gain']) for r in fixed['runs']],
           '第二季度：固定40天训练窗后的锋面增量','04_q2_fixed.png','选区损失改善（船·小时，正值表示锋面有帮助）')
    forest([(f'{q} · 种子{r["seed"]}',r['quarters'][q]['gain']) for q in ['Q2','Q3','Q4'] for r in fixed['runs']],
           '固定历史后，不同季度仍表现不同','05_all_quarters.png','选区损失改善（船·小时）')
    # Actual aggregated NOAA field, with missingness retained.
    with np.load('outputs/global-ocean-20261204/daily/2024-02-29.npz') as f:sst=f['sst'].reshape(180,360)
    fig,ax=plt.subplots(figsize=(10,4.7),facecolor='#102e3f');ax.set_facecolor('#102e3f')
    im=ax.imshow(sst,origin='lower',extent=(-180,180,-90,90),cmap='turbo',vmin=-2,vmax=32,aspect='auto',interpolation='nearest')
    ax.set_xticks([-180,-90,0,90,180]);ax.set_yticks([-60,-30,0,30,60]);ax.tick_params(colors='#d1e8ee')
    ax.set_xlabel('经度',color='#d1e8ee');ax.set_ylabel('纬度',color='#d1e8ee')
    ax.set_title('全球海温研究底座 · 2024-02-29 · 1°有效像元均值',color='white',loc='left',pad=16)
    cb=fig.colorbar(im,ax=ax,pad=.025,fraction=.025);cb.ax.tick_params(colors='#d1e8ee');cb.set_label('海温 / °C',color='#d1e8ee')
    fig.tight_layout();fig.savefig(assets/'06_global_sst.png',dpi=180,facecolor=fig.get_facecolor());plt.close(fig)
    gain_activity=100*(m['persistence']['mae']-m['lgb_activity_raw']['mae'])/m['persistence']['mae']
    q2=[r['quarters']['Q2']['gain'] for r in fixed['runs']]
    q2rows=''.join(f'<tr><td>{r["seed"]}</td><td>{r["quarters"]["Q2"]["gain"]["relative_gain_percent"]:.1f}%</td><td>{r["quarters"]["Q2"]["gain"]["point"]:.2f}</td><td>[{r["quarters"]["Q2"]["gain"]["ci95"][0]:.2f}, {r["quarters"]["Q2"]["gain"]["ci95"][1]:.2f}]</td></tr>' for r in fixed['runs'])
    def section(n,kicker,title,body,cls=''):
        return f'<section id="s{n}" class="slide {cls}"><div class="eyebrow">{n:02d} / {kicker}</div><h2>{title}</h2>{body}<div class="page">OCEAN · RESEARCH BRIEF <span>{n:02d} / 09</span></div></section>'
    slides=[]
    slides.append(section(1,'研究问题','从海洋锋面出发，<br>寻找可验证的渔业应用。',
      '<p class="lead">把优质锋面数据转化为可比较的预测特征，检验其对作业区域筛选的价值，并让每一次判断都有证据可查。</p>'
      '<div class="chips"><span>全球多源数据</span><span>预测与选区对照</span><span>交互证据系统</span></div>'
      '<div class="hero-map"><img src="assets/06_global_sst.png" alt="真实全球海温聚合图"></div><p class="meta">2026.12.05 · 课程项目阶段汇报 · 2024年回溯研究</p>','hero'))
    slides.append(section(2,'已有工作与切入点','已有方法能描述分布，<br>我们追问它能否帮助未来选区。',
      '<div class="three"><article><b>环境适宜性</b><p>SST、叶绿素与热锋叠加，寻找潜在渔区。</p><small>Suhadha 等，2020</small></article>'
      '<article><b>统计与树模型</b><p>用环境与锋面距离拟合CPUE或栖息地。</p><small>Nieto 等，2017；Han 等，2022</small></article>'
      '<article><b>时空与动态决策</b><p>融合历史与环境，生成预测或管理图层。</p><small>Hazen 等，2018；3DCNN相关研究</small></article></div>'
      '<div class="takeaway">本文切入：控制历史活动与观测支持后，锋面还增加多少预测和选区信息？</div>'
      '<p class="foot">本文观测为AIS表观捕捞活动小时；CPUE、渔获与活动小时分别对待。</p>'))
    slides.append(section(3,'数据与实验','建立了全球、逐日、可追溯的研究底座。',
      f'<div class="stats"><div><strong>366</strong><span>天全球对齐日产品</span></div><div><strong>468</strong><span>次正式模型拟合</span></div><div><strong>12</strong><span>个固定查询海域</span></div><div><strong>3</strong><span>种训练抽样复核</span></div></div>'
      '<div class="flow"><span>SST 海温</span><span>锋面几何与侧别</span><span>AIS 活动</span><i>→</i><span>时间与空间对齐</span><i>→</i><span>共同支持评价</span></div>'
      '<div class="two"><article><b>时间检验</b><p>三个季度前推，1–3天提前量；训练、验证选择、测试分开。</p></article><article><b>归因检验</b><p>同模型消融、覆盖控制、匹配错位、固定训练历史；每张图回答一个问题。</p></article></div>'
      '<p class="foot">468＝前轮306＋区域排序90＋效用对齐54＋固定历史18；失败/中止尝试不计入。种子复核不视为独立测试数据。</p>'))
    slides.append(section(4,'预测成果','活动历史提供了稳健的起点。',
      '<div class="figure"><img src="assets/01_prediction.png" alt="各模型MAE比较"></div>'
      f'<div class="takeaway">主设置中，活动历史模型相对持续性降低MAE约 {gain_activity:.1f}%；扩展锋面的额外改善约0.23%。</div>'
      '<p class="foot">全球1°、提前1天、seed42，1,015,377共同实测格日。图为描述性汇总，各季度模型选择以验证期为准。</p>'))
    slides.append(section(5,'方法比较','精度、排序与锋面增量，需要分别验证。',
      '<div class="two chart"><div><img src="assets/02_front_robustness.png" alt="锋面稳健性"></div><div><img src="assets/03_ranking.png" alt="排序对照"></div></div>'
      '<div class="takeaway">扩展锋面收益依赖设置；通用排序与效用对齐尝试均未稳定超过小时回归。直接回归保留为当前主方法。</div>'
      '<p class="foot">效用对齐保留活动量级并按训练组规模加权；完整消融与所有种子保存在证据表中。</p>'))
    slides.append(section(6,'条件性发现','第二季度存在可复核的锋面增量。',
      '<div class="two"><div><img src="assets/04_q2_fixed.png" alt="固定历史二季度增量"></div><div>'
      '<p>扩展窗实验中，三种子损失下降约14%–17%。固定40天训练窗后，三个方向仍为正：</p>'
      '<table><thead><tr><th>种子</th><th>相对改善</th><th>小时改善</th><th>95%周块区间</th></tr></thead><tbody>'+q2rows+'</tbody></table>'
      '<p class="muted">两组区间为正，一组跨零。后续季度波动更大，季度差异本身也需直接检验。</p></div></div>'
      '<div class="takeaway">研究发现：锋面的应用价值是有条件的，值得围绕具体时段与海域继续建模。</div>'
      '<p class="foot">12中心、500km圈、3天提前量、原名次排序同模型有/无锋面对照；2024开发后复核。该比较未证明锋面方法优于最强活动基线。</p>'))
    slides.append(section(7,'系统成果','把研究结果组织成可追溯的使用流程。',
      '<div class="system"><div class="system-top">Ocean · 渔场向导 <span>数据 → 对比 → 证据</span></div><div class="system-grid">'
      '<article><small>01 / 浏览</small><b>看海温与锋面</b><p>全球海温概览、日期切换、球面旋转；区域内核对锋线与作业图层。</p></article>'
      '<article><small>02 / 比较</small><b>查历史与预测</b><p>围绕同一观测中心和候选格，比较活动变化与预测依据。</p></article>'
      '<article><small>03 / 复核</small><b>追日期与来源</b><p>显示资料日期、覆盖和不可用原因，区分观测、推断与规则。</p></article></div></div>'
      '<div class="two"><article><b>持续更新工程</b><p>学校已完成首轮14天SST与热锋候选生成，并登记下一轮调度。</p></article><article><b>验证与可用性</b><p>全球海温、球面接缝与日期切换已实测；研究模型的保存推理可重现。</p></article></div>'
      '<p class="foot">此页是功能流程示意。全球海温候选与公网现行版本分开管理；近期热锋候选与原CCAIM产品分开保存，尚未替换线上模型。</p>'))
    slides.append(section(8,'贡献与下一步','成果已经形成，下一步把条件性信号做实。',
      '<div class="three"><article><b>数据成果</b><p>建立全球多源时序底座，保留来源、日期、支持和版本。</p></article><article><b>研究成果</b><p>完成多路线对照，识别活动惯性与锋面条件增量，明确有效边界。</p></article><article><b>工程成果</b><p>实现浏览、历史比较、区域查询与证据复核流程。</p></article></div>'
      '<ol class="road"><li><b>年度确认</b><span>先补同源缺日规则，完成年度留出回放。</span></li><li><b>锋面精细表示</b><span>加入原生距离、强度和跨锋侧别，分别消融。</span></li><li><b>应用评价</b><span>扩大可评价覆盖，检验热点筛选与实际作业效用。</span></li></ol>'
      '<p class="foot">现阶段成果定位为全球锋面应用的建模、检验与证据系统；经济收益需要渔获和成本资料另行验证。</p>'))
    slides.append(section(9,'汇报结语','让锋面从“可见”，<br>走向“可比较、可检验、可使用”。',
      '<p class="lead">我们建立了全球数据与实验体系，验证了历史活动的预测能力，发现了锋面在特定条件下的增量，并将数据、模型和证据组织到一个可操作系统中。</p>'
      '<div class="chips"><span>数据有出处</span><span>方法有对照</span><span>发现有边界</span><span>系统可复核</span></div>'
      '<p class="meta">完整统计与实验锁：evidence.json<br>口头讲稿与答辩要点：notes.md</p>','closing'))
    css='''*{box-sizing:border-box}html{scroll-behavior:smooth}body{margin:0;background:#071f2c;color:#153749;font-family:"Microsoft YaHei","PingFang SC",sans-serif}nav{position:fixed;top:0;left:0;right:0;height:48px;background:#071f2ceF;color:#d9f5f3;display:flex;align-items:center;justify-content:space-between;padding:0 4vw;z-index:10;border-bottom:1px solid #365364}nav a{color:#b4d6de;text-decoration:none;margin-left:18px;font-size:12px}main{max-width:1440px;margin:auto}.slide{position:relative;min-height:810px;background:#f7faf9;padding:68px 72px 65px;border-bottom:12px solid #071f2c;scroll-margin-top:48px;overflow:hidden}.eyebrow{font-size:12px;color:#16828d;letter-spacing:3px;font-weight:700}h2{font-size:38px;line-height:1.35;letter-spacing:-1px;max-width:1100px;margin:18px 0 24px}p{line-height:1.9;font-size:17px}.lead{font-size:23px;max-width:900px;line-height:1.9}.hero,.closing{background:#102e3f;color:#effaf8}.hero{min-height:930px}.hero h2,.closing h2{font-size:54px}.hero .eyebrow,.closing .eyebrow{color:#6dd6d5}.hero-map{margin:30px -10px 0}.hero-map img{width:100%;max-height:350px;object-fit:contain}.chips{display:flex;gap:14px;flex-wrap:wrap;margin-top:30px}.chips span{padding:10px 17px;border:1px solid #50818e;border-radius:30px;font-size:15px}.meta{font-size:13px;opacity:.6;margin-top:35px}.page{position:absolute;bottom:22px;left:72px;right:72px;font-size:10px;letter-spacing:2px;color:#68848e;display:flex;justify-content:space-between}.three,.two{display:grid;gap:25px;margin:28px 0}.three{grid-template-columns:repeat(3,1fr)}.two{grid-template-columns:1fr 1fr;align-items:center}.three article,.two article{padding:27px;background:#eaf1f0;border-top:3px solid #198695;border-radius:3px;min-height:180px}article b{font-size:22px;display:block}article p{font-size:17px;margin-bottom:10px}small,.muted{color:#6d8189}.takeaway{padding:19px 25px;border-left:4px solid #d18a3e;background:#f5ede0;font-size:20px;line-height:1.7;margin-top:28px}.foot{font-size:12px;line-height:1.8;color:#6d8189;margin-top:25px;max-width:1180px}.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:25px;padding:25px 0}.stats strong{font-size:64px;letter-spacing:-3px;font-weight:600;color:#0d7a88;display:block}.stats span{font-size:15px;color:#56727f}.flow{display:flex;align-items:center;justify-content:space-around;gap:10px;margin:40px 0;padding:28px 12px;background:#102e3f;color:#e2f4f4;border-radius:6px;font-size:14px}.flow i{color:#7dcfd1;font-size:25px}.figure{max-width:1000px;margin:8px auto}.figure img,.two img{width:100%;display:block}.chart{align-items:start}table{border-collapse:collapse;width:100%;font-size:13px;margin:22px 0}th{text-align:left;color:#53727f;font-weight:400}td,th{padding:13px 8px;border-bottom:1px solid #d1dfdf}.system{margin:28px 0;background:#102e3f;border-radius:10px;color:#eaf7f5;padding:28px}.system-top{font-size:24px;font-weight:bold;padding-bottom:24px;border-bottom:1px solid #335361}.system-top span{float:right;font-size:13px;color:#7dcfd1}.system-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:26px;padding-top:25px}.system-grid article b{font-size:21px;margin-top:10px}.system-grid article p{font-size:16px;color:#b6cdd4}.system-grid small{color:#70cfd0}.road{list-style:none;margin:35px 0;padding:0}.road li{display:flex;gap:30px;margin:18px 0;padding:18px 0;border-bottom:1px solid #d7e2e2}.road b{min-width:120px;color:#14818c}.closing{display:flex;flex-direction:column;justify-content:center;min-height:810px}.closing .lead{max-width:1000px}button{cursor:pointer;background:#123c4c;border:1px solid #496a76;border-radius:4px;color:#e0f6f5;padding:5px 12px}@media(max-width:850px){.slide{padding:70px 25px;min-height:0}h2{font-size:29px}.hero h2,.closing h2{font-size:36px}.two,.three,.system-grid{grid-template-columns:1fr}.stats{grid-template-columns:1fr 1fr}.stats strong{font-size:48px}.page{left:25px;right:25px}.flow{flex-wrap:wrap}.lead{font-size:20px}nav a{margin-left:9px}.system-top span{float:none;display:block;margin-top:10px}}@media print{@page{size:landscape;margin:0}nav{display:none}.slide{width:297mm;height:210mm;min-height:0;padding:15mm 18mm 16mm;border:0;break-after:page}h2{font-size:27px;margin:10px 0 17px}.hero h2,.closing h2{font-size:38px}p,article p{font-size:13px}.lead{font-size:18px}.hero-map img{max-height:80mm}.stats strong{font-size:45px}.figure img{max-height:115mm;object-fit:contain}.two img{max-height:100mm;object-fit:contain}.foot{font-size:9px}.three,.two{gap:15px;margin:15px 0}.three article,.two article{padding:15px;min-height:0}.takeaway{font-size:15px;margin-top:16px}.page{bottom:7mm;left:18mm;right:18mm}.closing{display:flex}.hero,.closing{-webkit-print-color-adjust:exact;print-color-adjust:exact}.flow{margin:20px 0}.system{padding:20px;margin:17px 0}.road{margin:20px 0}}'''
    page='<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Ocean · 研究成果汇报</title><style>'+css+'</style></head><body><nav><strong>OCEAN / 研究成果</strong><div><a href="#s3">数据</a><a href="#s4">结果</a><a href="#s6">发现</a><a href="#s7">系统</a> <button onclick="window.print()">打印 / PDF</button></div></nav><main>'+''.join(slides)+'</main><script>document.addEventListener("keydown",e=>{if(["ArrowRight","PageDown","ArrowLeft","PageUp"].includes(e.key)){e.preventDefault();let ss=[...document.querySelectorAll(".slide")];let at=ss.reduce((best,s,i)=>Math.abs(s.getBoundingClientRect().top-48)<Math.abs(ss[best].getBoundingClientRect().top-48)?i:best,0);ss[Math.max(0,Math.min(ss.length-1,at+(["ArrowRight","PageDown"].includes(e.key)?1:-1)))].scrollIntoView({behavior:"smooth"})}});</script></body></html>'
    (out/'index.html').write_text(page,encoding='utf-8')
    notes=f'''# 8分钟汇报讲稿与答辩要点

## 推荐题目

海洋锋面与表观捕捞活动的关系建模、预测检验及交互证据系统。

## 一句话主张

围绕锋面数据如何服务渔业区域筛选，建立全球多源时序底座、开展受控模型比较，并用交互系统呈现条件性发现和预测证据。

## 1｜问题与背景（约1分钟）

锋面是海洋环境的重要边界，已有研究将它用于CPUE和栖息地建模。我们进一步关注：在已知历史活动的条件下，锋面是否还能帮助判断未来应优先查看哪些区域？这里观测的是AIS表观捕捞活动，代表作业行为，不等同于鱼群丰度或渔获。

## 2｜数据与方案（约1分钟）

我们对齐了366天全球日产品，包括SST、锋面和活动。用三个季度前推比较，测试1–3天提前量，并控制输入可获得时间。两轮正式研究累计468次模型拟合。方法包括持续性、均值、统计参照、树模型、残差修正、名次排序和效用对齐排序。每种改进都对应同结构消融和必要的负对照。

## 3｜预测结果（约1分钟）

活动历史是主要预测来源。主设置中活动模型MAE为{m['lgb_activity_raw']['mae']:.2f}，相对持续性降低约{gain_activity:.1f}%。加入扩展锋面后为{m['lgb_dynamic_raw']['mae']:.2f}，相对覆盖控制多改善约0.23%。后续种子和提前量表明，这个额外收益不稳定。因此我们把主方法保留为直接回归，而不是更复杂的残差模型。

## 4｜区域筛选与条件性发现（约2分钟）

区域筛选关注选中格与最佳已观测格之间的活动小时差。直接优化组内名次没有稳定超过小时回归；我们又用保留活动量级和查询组权重的效用模型检验目标错配，结果仍显示小时回归更有竞争力。

锋面在具体条件下存在增量：原扩展窗实验中，第二季度三种子选区损失下降约14%–17%。为检查训练历史长度的影响，再固定每折最近40天，三个点估计仍同向，分别下降{q2[0]['relative_gain_percent']:.1f}%、{q2[1]['relative_gain_percent']:.1f}%、{q2[2]['relative_gain_percent']:.1f}%；两组95%周块区间为正，一组跨零。其他季度不一致。因此成果是识别条件性价值，下一步用其他年度确认，而不是将某一季度当成全球结论。

## 5｜系统与工程成果（约1分钟）

系统支持海温与锋面浏览、历史变化、区域查询和证据复核。全球SST已完成366天概览，球面显示接缝已修复。持续更新首轮在学校完成14天SST及热锋候选生成。研究模型与线上模型分开管理，来源、日期和不可用状态可以追踪。

## 6｜结尾（约1分钟）

本项目形成三类成果：可追溯的全球数据底座、系统性的模型与锋面增量检验、可操作的交互证据工具。研究将锋面的应用问题从“看起来有关”推进到“在何种条件下能带来预测或选区增量”。下一步优先做年度留出、原生精细锋面表示及更完整的应用评价。

## 常见问答

- 创新在哪里？贡献组合是可追溯数据对齐、条件性锋面表示的受控检验、预测与选区评价及交互证据闭环；锋面用于渔业已有先例。
- 模型是不是最优？当前直接活动回归更有竞争力，复杂候选按实验取舍；完整比较表公开保留。
- 锋面有没有作用？存在条件性增量线索，二季度同向复核；全年和其他提前量未出现稳定统一收益。
- 14%–17%能否作为主结果？它是扩展窗二季度原排序的条件结果，固定窗复核降为2.7%–10.2%，主汇报两者一起展示。
- 能否称为经济收益？本轮量化的是活动预测和选区损失。经济回报需要渔获、航程、成本和实际作业资料。
- 为什么不用某个显著结果下结论？我们用种子、时距、覆盖和历史窗口检验结论的适用范围；这是应用研究的成果之一。
- 数据是否真的持续更新？学校首轮更新与一次后续排队已核；展示与旧研究产品分版，近期候选不冒充原CCAIM锋面。

## 结果与复现入口

本目录evidence.json为聚合统计；本地原预测和训练锁保存在outputs/experiments。正式模型数为306+90+54+18=468，初次序列化失败和中止尝试保留但不计入完成数。主图使用1000次ISO周块bootstrap，种子42；三种训练种子共享测试日期，不视为独立测试样本。细粒度GFW未随汇报提交。
'''
    (out/'notes.md').write_text(notes,encoding='utf-8')
    print(json.dumps({'output':str(out),'fits':fits,'slides':9,'figures':6,'global_activity_gain_percent':gain_activity},ensure_ascii=False))


if __name__=='__main__':main()
