"""Revise the latest relationship manuscript with verified supplementary evidence."""
from pathlib import Path
from copy import deepcopy
import json,hashlib,argparse
from docx import Document
from docx.shared import Cm,Pt,RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
ROOT=Path(__file__).resolve().parent.parent;W=ROOT/'outputs/paper-final-20261206';W.mkdir(exist_ok=True)
parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('source',type=Path,help='Source relationship manuscript DOCX');args=parser.parse_args()
SRC=args.source
doc=Document(SRC);paras=list(doc.paragraphs)
def change(i,text):
    p=paras[i];p.clear();p.add_run(text)
change(4,'摘要　海洋锋面刻画水团边界及跨锋差异，其渔业价值需要通过活动关系和预测增量共同检验。本文将全球逐日锋面距离、冷暖侧和强度与捕捞活动对齐，通过面积标准化、局部配对和历史控制分析其条件关联，再以统一时间边界比较锋面表示与预测管线。2024年366天数据包含6205万有效AIS在场格日，距锋线0–10 km的活动面积集中度为1.27倍；冷暖侧差异随海域、作业类型和季度变化，较强锋面在部分区间保留正向关联。在400136个共同未来目标上，完整锋面表示使历史与海温基线的MAE由3.6307降至3.6249，约改善0.16%，并优于仅距离及分项删减版本。补充的普通与残差三维卷积比较中，当前固定预算下提升树管线误差最低，残差卷积加入锋面后也获得改善。可视系统连接多源浏览与历史复核，共享格网投影使全球重复重绘构造耗时中位数由73.50 ms降至7.45 ms。结果表明，锋面包含历史活动之外的附加信息，其利用需要保留结构差异并结合具体条件。')
change(8,'本文观测目标是GFW从AIS行为推断的表观捕捞活动[5]，而非鱼类资源量或实际渔获。努力量描述船舶作业投入，CPUE还需结合渔获量并处理可捕性等影响[10]。因此，历史活动对预测贡献较大，与船队行为的持续性相符；锋面价值的检验则应回答：控制这些历史线索后，锋面能否提供附加信息。')
change(9,'本文围绕两个目标展开：一是识别距离、冷暖侧和强度与活动分布的关系；二是检验这些信息能否帮助未来活动预测。针对背景不均、跨锋混合和历史惯性，分别构建面积标准化、同日局部配对和历史控制模型，并通过简化表示、属性删减、局部置换和卷积管线比较建立预测证据。贡献在于原生锋面结构、观测支持和历史信息的统一组织，以及关系分析、预测验证与交互应用的衔接。')
change(28,'图1展示活动相对锋线的距离分布。距锋线0–10 km的活动面积集中度为1.27 [1.22,1.32]，10–25 km为1.15 [1.11,1.19]，随后逐渐下降。该指标比较活动小时与海域面积的相对占比，说明记录活动在近锋水域更集中。') if paras[28].text.startswith('图1') else None
change(46,'冷暖侧关系随季度变化。控制背景后的暖减冷活动占比差在第一、二、四季度为正；第三季度为0.18 [−0.64,1.00]个百分点（图5），总体差异尚不明确。')
change(49,'位置×月份控制改为0.5°和2°后，4–12月侧别占比差分别为1.07 [0.62,1.51]和1.13 [0.56,1.69]个百分点；两个随机半样本也保留正向关系（附录图A3）。4–12月三个主问题的密度响应整体BH校正q均小于0.005。敏感性结果支持关联方向，预测用途则由后续时间前推实验单独检验。')
change(51,'以未来原生格网的活动小时为目标，输入截止目标日前5日，对应假定4日数据延迟和1日提前量。每天从截止日有AIS在场的格网抽取最多5000个候选，目标日无在场记录保持未知；所有管线在相同400136个有效未来格日评分。三折按第二、三、四季度前推，保留独立验证时段。')
change(52,'LightGBM是梯度提升树学习器[7]，以多棵树逐步修正预测损失。基线包含16项活动、在场、支持比例和位置季节特征，以及1项SST；完整输入再加入log距离、冷侧、暖侧、锋线标记和log强度，共22维。固定200棵树、31叶、学习率0.05、最小叶50、L1目标及L2正则1，每折训练最多20万行。训练与验证标签截止分别留出5日间隔，所有固定候选完整报告。')
change(55,'历史活动构成预测主体。加入完整锋面后，seed42的MAE从3.630736降至3.624903，改善0.005833 [0.002458,0.009672]船·小时，约0.16%；真实锋面相对同日同2°块联合置换改善0.003054 [0.001038,0.005408]（图6）。收益集中第二季度；第三、四季度模型未使用锋面分裂，预测与SST组相同。两个训练种子的相同增量来自同一第二季度结果，不计为独立重复。')
change(59,'小时误差与活动增强识别呈现不同结果，说明锋面的预测收益取决于任务定义、时间和训练支持。以下通过锋面表示及学习器对照，进一步检验这些信息如何进入模型。')
change(61,'系统以全球海温、锋面与捕捞活动为入口，支持按日期和观测中心浏览海况、查询区域预测并复核同海域历史变化。图层携带来源、单位与支持状态，便于将空间关系与具体海况对照。机器学习承担活动预测研究，现行网页的可读摘要由规则模板生成。线上服务使用冻结查询模型，本轮研究模型尚未替换线上版本。')
change(62,'可视化采用共享一度格网顶点和同球心几何缓存，减少重复投影；区域视图使用带缓冲的视野裁剪，并合并同帧事件，将日期缓存限制为三日。同一浏览器、2024年2月29日与相同视野下，交替执行两版本各六轮，全球路径生成与DOM构造耗时中位数由73.50 ms降至7.45 ms，约提速9.9倍。首次几何生成61.8 ms计入样本，计时不含网络等待与后续布局、光栅化。24组全球路径逐字符串一致及四组平面裁剪核验支持几何正确性。')
change(64,'完整锋面表示在固定提升树配置下优于标记、仅距离和各类删减版本，说明表示方式影响信息利用。距离描述邻近程度，侧别保留跨锋差异，强度描述温度空间变化；三者联合带来的收益并非单项点估计的简单相加。提升树与卷积比较支持当前固定预算下的管线选择，也显示残差卷积能够利用新增锋面信息。成熟特征和学习器在本文中作为工具，研究价值体现为结构表示的增量证据及其适用条件。')
change(65,'表观活动受到环境、经验、成本和船队安排共同影响。历史输入可能已包含部分环境线索，锋面增量较小仍具有明确的活动预测意义，但尚不能据此量化鱼类资源或经济收益。渔具分层与文献中的鱼种侧别差异相呼应，当前聚合标签并不提供物种层面的直接验证。')
change(66,'本研究使用已开发的2024年资料开展回溯与事后补充比较。观测覆盖、不同季度的训练历史及单种子小型卷积预算限制了外推范围；空间邻域仅从AIS在场格获取环境，卷积与树模型也并非严格同信息输入。后续将优先使用独立年份和区域调查资料复核，并引入水深、离岸距离、管理条件及锋面持续与移动过程。')
change(68,'本文将原生锋面结构与全球捕捞活动对齐，发现近锋集中、跨锋侧别差异及强度的条件关联。统一预测对照表明，完整距离、侧别和强度表示提供历史与海温之外的增量，并优于简化与删减表示；当前预算下提升树管线误差低于普通和残差三维卷积。交互系统将这些资料组织为可浏览、可查询和可复核的应用，并降低重复重绘开销。由此形成从信息价值识别、预测用途验证到可视应用的研究流程。')
change(80,'复现材料包括登记方案、来源摘要、统计结果、预测输出和保存模型。旧实验与新增表示、分项及卷积对照分别记账，所有子集、负结果和逐折结果完整保留；交付提供聚合证据和脚本，原始GFW及细网格中间资料保留本地。')

def before(anchor,text,style='Normal'):
    p=anchor.insert_paragraph_before(text,style=style);return p
def figure(anchor,path,caption):
    p=before(anchor,'');p.alignment=WD_ALIGN_PARAGRAPH.CENTER;p.paragraph_format.first_line_indent=Cm(0);p.paragraph_format.line_spacing=1;p.paragraph_format.space_after=Pt(2);p.paragraph_format.keep_with_next=True
    p.add_run().add_picture(str(path),width=Cm(15.5));c=before(anchor,caption,'Caption');c.paragraph_format.first_line_indent=Cm(0)
def table(anchor,caption,headers,rows):
    c=before(anchor,caption,'Caption');c.paragraph_format.keep_with_next=True
    t=doc.add_table(rows=1,cols=len(headers));t.autofit=False; widths=[8.4,3.9,4.1]
    for j,v in enumerate(headers):t.rows[0].cells[j].text=v
    for row in rows:
        for c,v in zip(t.add_row().cells,row):c.text=str(v)
    pr=t._tbl.tblPr;bd=OxmlElement('w:tblBorders')
    for side in ['top','bottom','left','right','insideH','insideV']:
        e=OxmlElement('w:'+side);e.set(qn('w:val'),'single' if side in ['top','bottom'] else 'nil');e.set(qn('w:sz'),'6');bd.append(e)
    pr.append(bd)
    for i,row in enumerate(t.rows):
        row._tr.get_or_add_trPr().append(OxmlElement('w:cantSplit'))
        if i==0:row._tr.get_or_add_trPr().append(OxmlElement('w:tblHeader'))
        for j,c in enumerate(row.cells):
            c.width=Cm(widths[j]);p=c.paragraphs[0];p.paragraph_format.first_line_indent=Cm(0);p.paragraph_format.line_spacing=Pt(13);p.paragraph_format.space_after=Pt(3);p.paragraph_format.space_before=Pt(3)
            for r in p.runs:r.font.size=Pt(9.5);r.bold=i==0
    anchor._p.addprevious(t._tbl)

anchor=paras[10]
before(anchor,'已有渔场建模提供两类技术思路。Nieto等[2]将锋面距离、温度梯度及其他环境变量输入提升回归树，建模长鳍金枪鱼CPUE分布；Xing等[1]进一步区分冷暖侧，表明相同近锋距离下仍可能存在不同响应。Li等[9]使用海洋环境时序与空间邻域进行三维卷积，并比较残差等机制。本文借鉴显式环境表示与时空学习路线，以未来活动小时为共同目标，用受控对照检验锋面信息的实际增量。')

anchor=paras[60]
before(anchor,'4.1　锋面表示与属性消融','Heading 2')
before(anchor,'为区分“增加变量”与“保留结构”的作用，新增固定配置下的表示对照。历史与SST输入保持不变，分别加入锋线二值标记、锋区标记、距锋线≤10 km标记或连续距离；另将完整表示拆为距离、侧别、强度及其组合。每组使用原有训练抽样、三时间折与共同测试目标，表示对照新增24次拟合，属性子集新增36次拟合。两组均属于既有2024资料上的事后探索性比较。')
before(anchor,'锋线标记组与基线预测相同，锋区与10 km标记的增量区间跨零；连续距离改善0.002802 [0.000841,0.005091]，完整表示改善0.005833 [0.002458,0.009672]（图7）。完整表示相对仅距离仍改善0.003032 [0.000912,0.005497]，表明冷暖结构与强度联合编码带来额外信息。')
figure(anchor,ROOT/'outputs/front-method-comparison-20261206/01-representation-gain.png','图7　固定历史与SST后的锋面表示增量。正值表示MAE下降，横线为1000次ISO周块95%区间；所有组使用共同400136个目标。')
before(anchor,'从完整表示移除距离、侧别或强度后，MAE分别增加0.004002 [0.001821,0.006343]、0.005504 [0.002788,0.008417]和0.006841 [0.003270,0.010883]。完整组优于三种删减版本，但逐项增加特征并非单调改善：仅侧别的区间跨零，距离与侧别组合也未改善基线。全部子集结果见表2。')
A=json.loads((ROOT/'outputs/front-component-ablation-20261205/summary.json').read_text())['by_seed']['42'];R=json.loads((ROOT/'outputs/front-representation-baselines-20261206/summary.json').read_text())['by_seed']['42']
rows=[]
for label,k in [('锋线标记','line_marker'),('锋区标记','front_zone'),('近锋≤10 km','near10km')]:
    r=R['methods'][k];rows.append([label,f"{r['mae']:.6f}",f"{r['gain_vs_sst']['point']:+.6f}"])
for label,k in [('距离','distance'),('侧别','side'),('强度','strength'),('距离＋侧别','distance_side'),('侧别＋强度','side_strength'),('距离＋强度','distance_strength')]:
    r=A['methods'][k];rows.append([label,f"{r['mae']:.6f}",f"{r['gain_vs_sst']['point']:+.6f}"])
rows.append(['完整距离＋侧别＋强度','3.624903','+0.005833'])
table(anchor,'表2　固定历史与SST基线后的锋面子集比较（seed42）',['新增锋面表示','MAE','相对基线改善'],rows)
before(anchor,'4.2　普通与残差三维卷积比较','Heading 2')
before(anchor,'参照时空环境建模思路[9]，构建普通与残差三维卷积，各训练有、无锋面版本。输入取截止日前三个可用时刻的3×3原生邻域，基础通道为log活动、log在场与SST；锋面版本加入距离、强度和冷暖侧通道。邻域未观测值以缺失掩码保留，归一化仅由训练集估计。卷积特征与同一格网的历史统计及位置季节信息融合，输出非负活动小时。')
before(anchor,'网络采用12通道卷积、全局池化及48单元回归头；残差版本在同尺寸卷积块中计算x＋F(x)。两者均用L1损失、Adam学习率0.001、批量1024训练，最多16轮，验证MAE连续4轮未改善则停止，并恢复验证最优权重。三折四版本共12次拟合，训练抽样与原seed42模型一致。该实验将原文环境二分类改为时间前推小时回归，提供管线比较，不作为原文复现。')
before(anchor,'当前固定预算下，完整锋面LightGBM的MAE为3.624903，低于四种卷积版本（图8）。含锋面残差卷积为3.662334，比完整树模型高0.037431 [0.019779,0.056444]。残差卷积加入锋面后MAE降低0.018377 [0.005034,0.033092]；普通卷积加入锋面的变化为−0.001348 [−0.011087,0.007974]，改善尚不明确。结果支持本次配置采用提升树，同时表明锋面信息也能被残差卷积利用。')
figure(anchor,ROOT/'outputs/front-method-comparison-20261206/02-model-mae.png','图8　相同未来目标与时间边界下的预测管线比较。展示全部有、无锋面卷积版本及提升树基线，MAE越低越好。')
before(anchor,'卷积具有额外邻域输入，且本轮只测试单种子、小型网络和固定训练预算；因此差异反映当前管线表现，不单独归因学习器结构。各项补充区间均为1000次ISO周块自助法、seed42，未作多重比较校正。新增表示组的训练种子增量仍由第二季度驱动，不视为独立重复验证。')

before(paras[63],'5.1　全球海图的重复绘制性能','Heading 2') if False else None
figure(paras[63],ROOT/'outputs/map-performance-20261205/global-render-time.png','图9　相同视野下六轮全球重绘的构造耗时。完整保留首次生成与缓存复用样本，验证重复绘制开销下降这一结论。')

before(paras[78],'[9] G. Li, C. Feng, Y. Shi, K. Jiang, and S. Yang. Prediction of Fishing Effort Intensity and Identification of Key Environmental Factors in Northwest Pacific Squid Fishing Grounds Using a Multi-Mechanism Integrate 3DCNN Model. Fishes, 11(5):270, 2026. doi:10.3390/fishes11050270.','Bibliography')
before(paras[78],'[10] M. N. Maunder et al. Interpreting catch per unit effort data to assess the status of individual stocks and communities. ICES Journal of Marine Science, 63(8):1373–1385, 2006. doi:10.1016/j.icesjms.2006.05.008.','Bibliography')

# Keep academic design and native equations; tune local pagination, not paper size or structure.
for p in doc.paragraphs:
    p.paragraph_format.widow_control=True
    if p.style.name.startswith('Heading'):p.paragraph_format.keep_with_next=True
    if p.style.name=='Caption':p.paragraph_format.keep_together=True
for table in doc.tables:
    for row in table.rows:
        for c in row.cells:
            for p in c.paragraphs:p.paragraph_format.keep_with_next=False
    for row in table.rows[:-1]:
        for c in row.cells:
            for p in c.paragraphs:p.paragraph_format.keep_with_next=True
for sec in doc.sections:
    sec.header_distance=Cm(.8);sec.footer_distance=Cm(.9)
doc.core_properties.title='海洋锋面与捕捞活动的空间关系及预测验证';doc.core_properties.subject='关系分析 原生锋面表示 预测管线比较 可视复核'
dest=W/'论文_海洋锋面与捕捞活动_最终润色版_20261206.docx';doc.save(dest)
(W/'editorial-checks.json').write_text(json.dumps({'source':str(SRC),'source_sha256':hashlib.sha256(SRC.read_bytes()).hexdigest(),'tables':len(doc.tables),'figures':len(doc.inline_shapes),'native_equations':len(doc.element.xpath('.//m:oMath')),'references':10,'old_sources_preserved':True,'new_experiment_fits':72},ensure_ascii=False,indent=2),encoding='utf8')
print(dest)
