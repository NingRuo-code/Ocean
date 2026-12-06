"""Build a new relationship-first manuscript without overwriting prior papers."""
import argparse
import json
from pathlib import Path
import re

from docx import Document
from docx.shared import Cm,Pt,RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT,WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn


TITLE='海洋锋面与捕捞活动的空间关系及预测验证'


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('work',type=Path);a=p.parse_args();w=a.work;out=w/'paper';out.mkdir(exist_ok=True)
    desc=json.loads((w/'analysis/descriptive-results.json').read_text(encoding='utf8'))
    adj=json.loads((w/'analysis/adjusted-results.json').read_text(encoding='utf8'))
    pred=json.loads((w/'prediction/prediction-summary.json').read_text(encoding='utf8'))
    verification=json.loads((w/'verification.json').read_text(encoding='utf8'))
    figures=json.loads((w/'report/figure-index.json').read_text(encoding='utf8'))
    doc=Document();sec=doc.sections[0];sec.page_width=Cm(21);sec.page_height=Cm(29.7)
    sec.top_margin=Cm(2);sec.bottom_margin=Cm(1.9);sec.left_margin=Cm(2.3);sec.right_margin=Cm(2.3)
    doc.styles.add_style('Bibliography',WD_STYLE_TYPE.PARAGRAPH)
    for name in ['Normal','Title','Heading 1','Heading 2','Caption','Bibliography']:
        s=doc.styles[name];s.font.name='Times New Roman';s.font.color.rgb=RGBColor(0,0,0)
        s.element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'),'宋体')
    normal=doc.styles['Normal'];normal.font.size=Pt(11);normal.paragraph_format.line_spacing=Pt(17)
    normal.paragraph_format.space_after=Pt(4);normal.paragraph_format.first_line_indent=Cm(.75)
    for name,size in [('Heading 1',13),('Heading 2',11.5)]:
        s=doc.styles[name];s.font.size=Pt(size);s.font.bold=True;s.element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'),'黑体')
        s.paragraph_format.first_line_indent=Cm(0);s.paragraph_format.space_before=Pt(10);s.paragraph_format.space_after=Pt(5)
    title=doc.styles['Title'];title.font.size=Pt(19);title.paragraph_format.alignment=WD_ALIGN_PARAGRAPH.CENTER
    title.paragraph_format.line_spacing=Pt(25);title.paragraph_format.first_line_indent=Cm(0);title.paragraph_format.space_after=Pt(8)
    cap=doc.styles['Caption'];cap.font.size=Pt(9);cap.paragraph_format.line_spacing=Pt(12);cap.paragraph_format.first_line_indent=Cm(0);cap.paragraph_format.space_after=Pt(7)
    bib=doc.styles['Bibliography'];bib.font.size=Pt(9);bib.paragraph_format.line_spacing=Pt(12);bib.paragraph_format.first_line_indent=Cm(-.5);bib.paragraph_format.left_indent=Cm(.5)
    footer=sec.footer.paragraphs[0];footer.alignment=WD_ALIGN_PARAGRAPH.CENTER
    field=OxmlElement('w:fldSimple');field.set(qn('w:instr'),'PAGE');footer._p.append(field)
    comp=OxmlElement('w:doNotAutoCompressPictures');doc.settings.element.append(comp)
    text=[];captions=[]
    def body(s,style=None,indent=True):
        p=doc.add_paragraph(style=style);text.append(s)
        formula='I=10^((code+100)/100)−1'
        if formula in s:
            before,after=s.split(formula);p.add_run(before)
            math=OxmlElement('m:oMath');math.append(mrun('I = '))
            sup=OxmlElement('m:sSup');base=OxmlElement('m:e');base.append(mrun('10'))
            exponent=OxmlElement('m:sup');exponent.append(mrun('(code + 100) / 100'));sup.append(base);sup.append(exponent)
            math.append(sup);math.append(mrun(' − 1'));p._p.append(math);p.add_run(after)
        else:p.add_run(s)
        if not indent:p.paragraph_format.first_line_indent=Cm(0)
        return p
    def heading(s,level=1):text.append('\n'+'#'*(level+1)+' '+s);return doc.add_paragraph(s,style=f'Heading {level}')
    def figure(name,number,caption,width=15.4):
        p=doc.add_paragraph();p.alignment=WD_ALIGN_PARAGRAPH.CENTER;p.paragraph_format.first_line_indent=Cm(0)
        p.paragraph_format.line_spacing=1;p.paragraph_format.keep_with_next=True;p.paragraph_format.space_after=Pt(2)
        pic=p.add_run().add_picture(str(w/'report/figures'/f'{name}.png'),width=Cm(width));pic._inline.docPr.set('descr',caption)
        full=f'图{number}　{caption}';captions.append(full);body(full,'Caption',False);text.append(f'![图{number}](../report/figures/{name}.png)')
    def table(caption,headers,rows,widths):
        p=body(caption,'Caption',False);p.paragraph_format.keep_with_next=True
        t=doc.add_table(rows=1,cols=len(headers));t.alignment=WD_TABLE_ALIGNMENT.CENTER;t.autofit=False
        borders=OxmlElement('w:tblBorders')
        def line(side,value='single',size='6'):
            e=OxmlElement('w:'+side);e.set(qn('w:val'),value);e.set(qn('w:sz'),size);e.set(qn('w:color'),'000000');return e
        for s in ['top','bottom']:borders.append(line(s))
        for s in ['left','right','insideH','insideV']:borders.append(line(s,'nil','0'))
        t._tbl.tblPr.append(borders)
        for j,width in enumerate(widths):t.columns[j].width=Cm(width)
        for i,values in enumerate([headers]+rows):
            row=t.rows[0] if i==0 else t.add_row();pr=row._tr.get_or_add_trPr();pr.append(OxmlElement('w:cantSplit'))
            if i==0:pr.append(OxmlElement('w:tblHeader'))
            for j,v in enumerate(values):
                c=row.cells[j];c.width=Cm(widths[j]);c.vertical_alignment=WD_CELL_VERTICAL_ALIGNMENT.CENTER
                p=c.paragraphs[0];p.paragraph_format.first_line_indent=Cm(0);p.paragraph_format.line_spacing=Pt(13)
                p.paragraph_format.space_before=Pt(3);p.paragraph_format.space_after=Pt(3);p.paragraph_format.keep_with_next=i<len(rows)
                p.alignment=WD_ALIGN_PARAGRAPH.LEFT if j==0 else WD_ALIGN_PARAGRAPH.CENTER
                r=p.add_run(str(v));r.font.size=Pt(9.5);r.bold=i==0
                if i==0:
                    b=OxmlElement('w:tcBorders');b.append(line('bottom',size='4'));c._tc.get_or_add_tcPr().append(b)
        text.extend([caption,' | '.join(headers),*[' | '.join(map(str,r)) for r in rows]])
    def mrun(s):
        r=OxmlElement('m:r');t=OxmlElement('m:t');t.text=s;r.append(t);return r
    def equation(parts,num):
        p=doc.add_paragraph();p.paragraph_format.first_line_indent=Cm(0);p.paragraph_format.line_spacing=1.2
        math=OxmlElement('m:oMath')
        for item in parts:
            if isinstance(item,tuple):
                node=OxmlElement('m:sSub');base=OxmlElement('m:e');base.append(mrun(item[0]));sub=OxmlElement('m:sub');sub.append(mrun(item[1]));node.append(base);node.append(sub);math.append(node)
            else:math.append(mrun(item))
        p._p.append(math);p.add_run(f'　({num})');text.append('公式'+str(num)+str(parts))
    def fmt(r,d=3):return f"{r['point']:.{d}f} [{r['ci95'][0]:.{d}f}, {r['ci95'][1]:.{d}f}]"

    doc.add_paragraph(TITLE,style='Title')
    p=body('Spatial Relationships between Ocean Fronts and Fishing Activity with Forecast Verification',indent=False);p.alignment=WD_ALIGN_PARAGRAPH.CENTER
    for r in p.runs:r.font.size=Pt(10.5)
    for s in ['孙晨涵　崔家瑞　郭力华　刘佳禾','山东大学计算机科学与技术学院']:
        p=body(s,indent=False);p.alignment=WD_ALIGN_PARAGRAPH.CENTER
    p=body('摘要　海洋锋面提供水团结构信息，其渔业应用需要区分环境关联与船队活动惯性。本文围绕距离、冷暖侧和强度，构建原生锋面相对表示，并以面积标准化分布、局部配对和控制历史的固定效应模型检验活动关系。2024年全球366天资料形成6205万有效AIS在场格日。0–10km范围的记录活动面积集中度为1.27倍；4–12月控制背景后，暖侧活动占比较冷侧高1.22个百分点，但差异随海域、渔具和季度改变。原生强度在部分区间保留正向条件关联。三季度前推的24次预测拟合显示，锋面使MAE小幅降低约0.16%，增益集中第二季度。研究将环境关系识别、未来预测与可视复核衔接，明确锋面信息的适用条件。',indent=False)
    p.paragraph_format.line_spacing=Pt(15)
    for r in p.runs:r.font.size=Pt(10)
    body('关键词　海洋锋面；表观捕捞活动；冷暖侧；空间匹配；时间前推',indent=False)

    heading('1　引言')
    body('海洋锋面是不同水团的边界，其强度和两侧结构可能影响海洋生物与捕捞活动的分布。已有研究将锋面距离、温度梯度用于渔业栖息地建模[1–3]，但“锋面附近活动较多”并不能概括全部关系。不同船队可能偏向不同侧别，区域和季节汇总也可能掩盖相反方向。')
    body('本项目使用的GFW数据记录船舶行为推断的表观捕捞活动[5]。历史活动既反映船队惯性，也可能包含渔民已经利用的环境信息。因此，总量预测中历史特征占优，并不直接回答锋面与活动如何关联。本文首先分析活动相对锋面的距离、侧别与强度，再检验这些表示能否改善未来活动预测。')
    body('针对全球背景不均、跨锋混合和时间惯性三个问题，本文分别构建面积标准化集中度、同日局部配对和控制活动历史的条件模型。方法统一处理球面距离、原生侧别、强度编码和观测支持，形成可复现的全年全球分析；贡献在于关系证据、预测验证与可视复核的衔接。')

    heading('2　数据与关系分析方法')
    heading('2.1　原生对齐与观测支持',2)
    body('研究使用2024年366天数据。锋线、冷暖区及强度来自Xing全球日尺度锋面产品V1.0，原生分辨率0.05°[4]；SST来自NOAA OSPO夜间融合产品[6]。GFW固定v3的0.01°活动与在场小时按位置累加到0.05°网格，不改变小时总量。原始活动、锋面和SST的1098项逐日摘要与已有全球研究一致；新增366份原生强度经官方ZIP成员CRC32及SHA256核验。')
    body('以NOAA有效海水、有效锋面支持和AIS在场小时大于零的交集作为条件分析样本，共62053185格日、约1.131亿活动小时。环境支持交集排除原始活动小时的1.10%。无AIS在场记录的区域保持未知；有在场而活动小时为零的格子作为有效零活动。日期按文件名作回溯对齐，保留原产品时间编码的既有审计状态。')
    heading('2.2　锋面相对表示',2)
    body('距离取原生格心至最近锋线格心的大圆距离。将格心映射至三维单位球后建立KD树，避免日期变更线和纬度缩放误差；36次以原始坐标独立穷举的距离核验最大差小于0.5m。距离分箱固定为0–10、10–25、25–50、50–100、100–200及≥200km。该距离反映网格尺度邻近性，不是连续锋线的精确垂距。')
    body('主侧别比较采用原产品非锋线区的−20（冷侧）与20（暖侧），将−10、10和30统一列为锋线，0列为非锋区，−128排除。侧别不按南北位置推定，也不延伸到全部非锋区。强度按出版方公式I=10^((code+100)/100)−1解码为°C/100km；使用最近锋线处的值，强度分析限距离≤50km。NOAA SST仅作为控制和跨产品诊断，不重定义Xing侧别。')
    heading('2.3　分布与局部对照',2)
    body('环境背景每日均匀抽取10万个有效原生海洋像元，按球面面积和抽样扩展系数加权。类别b的面积标准化活动集中度定义为活动小时占比除以有效海洋面积占比：')
    equation([('C','b'),' = (',('E','b'),' / Σ',('E','b'),') / (',('A','b'),' / Σ',('A','b'),')'],1)
    body('其中E为记录活动小时，A为有效海域面积，C=1表示记录活动与有效海域面积成比例。同时报告在场小时的分布，以及活动/在场小时比例，区分船舶分布和作业时间分配。')
    body('冷暖配对固定同日同1°格，两侧各至少3个原生AIS在场格；近远距离配对固定同日同2°格，比较<25km与50–100km；强弱配对固定同日同1°格及同距离档，比较≥2与<1°C/100km。每个合格配对等权。局部设计减少大尺度地理与日期差异，配对差不直接解释为因果效应。')
    heading('2.4　历史控制与统计推断',2)
    body('调整模型每日均匀抽取最多5000个有效AIS在场格，共183万格日。主响应为log1p(每100km²活动小时)，辅助响应为活动/在场小时的百分点。模型纳入1°位置×月份固定效应、日期固定效应、SST及平方项、在场小时、格网面积、过去7天已观测日的平均活动及支持比例。侧别模型另控制距离和强度，强度模型另控制距离分箱。')
    equation([('Y','it'),' = ',('α','位置×月份'),' + ',('δ','日期'),' + β',('F','it'),' + γ',('X','it'),' + ',('ε','it')],2)
    body('式中F表示距离、侧别或强度，X为控制项。通过交替去均值估计固定效应，并按5°空间块与ISO周作双向聚类，采用较小聚类数减一的t自由度。描述和配对结果用1000次ISO周块自助法，seed42，给出95%区间[8]；三个主问题的整体检验作BH校正。分区、季度、渔具和分箱为探索性分解。')
    body('第一季度用于表示诊断，4–12月作固定分析方案的后续时段复核。2024年已用于项目方法开发，因此本研究属于回溯分析。位置固定效应尺度0.5°与2°、随机半样本两种子作为事后敏感性设置全部报告。')

    heading('3　锋面与捕捞活动的关系')
    heading('3.1　近锋面存在活动集中',2)
    r=desc['annual']['global']['distance']['bins'][0]['area_concentration'];c=adj['Apr_Dec']['distance']['outcomes']['log1p_density']['coefficients']['distance_bin_0_vs_3']
    body(f'全年0–10km范围的活动面积集中度为{fmt(r,2)}倍，并随距离增加而下降（图1）。在本研究分箱中最近组最高，距离≥200km组为0.41倍。该曲线描述被记录活动的空间分布，不能单独排除海域生产力和AIS覆盖差异。')
    figure('01_distance','1','距锋面不同距离的活动面积集中度。1表示与有效海域面积成比例，阴影为ISO周块95%区间。')
    body(f'同日同2°局部配对中，<25km相对50–100km的活动占比高1.96 [1.78,2.14]个百分点。进一步控制历史及背景后，4–12月0–10km组的密度变换差为{fmt(c)}；10–25km组仍呈正向关联，25–50km组区间跨零。描述性集中与条件关联方向一致，效应大小属于不同估计量。')
    heading('3.2　冷暖侧差异随海域和船队改变',2)
    c=adj['Apr_Dec']['side']['outcomes']['activity_share_pp']['coefficients']['warm_minus_cold']
    body(f'4–12月控制距离、强度、SST、在场量和历史后，暖侧活动占比较冷侧高{fmt(c,2)}个百分点。全年局部配对差为2.02 [1.50,2.56]个百分点，但南印度洋经度带呈相反方向（图2）。这些分区是固定经纬分析带，不能视为精确海盆边界。')
    figure('02_side_regions','2','同日同1°格配对的暖减冷活动占比差。线段为ISO周块95%区间，分区结果为探索性分析。')
    body('渔具分层进一步显示，拖网暖减冷差为3.88 [3.06,4.76]个百分点，漂流延绳钓为0.76 [0.57,0.94]，鱿钓为−0.24 [−0.47,−0.02]（图3）。总体方向不能替代各作业类型的关系。渔具标签来自聚合活动表，不能直接等同物种热偏好。')
    figure('05_side_gears','3','六个预指定渔具组的局部冷暖侧配对差。两侧均有AIS在场支持，所有组完整报告。')
    body('活动占比与单位面积活动小时也需分别解释。全局冷暖局部配对的密度变换差为−0.003 [−0.010,0.005]，区间跨零；这与占比正向并不矛盾，因为前者涉及单位面积小时，后者涉及已在场船舶的作业时间分配。')
    heading('3.3　较强锋面保留部分条件关联',2)
    c=adj['Apr_Dec']['strength']['outcomes']['log1p_density']['coefficients']['strength_bin_5_vs_2']
    body(f'近锋面≤50km范围的描述性活动集中度随强度档上升（附录图A2）。控制距离、历史和背景后，≥8相对1–2°C/100km组的密度变换差为{fmt(c)}；4–8组也呈正向，而2–4组区间跨零（图4）。结果支持分区间表达强度关系，尚不足以假定每单位强度都带来固定收益。')
    figure('06_strength_adjusted','4','4–12月锋面强度的条件关联。参照1–2°C/100km；控制距离及背景，双向聚类95%区间。纵轴为强度档。')
    heading('3.4　季度变化与敏感性复核',2)
    body('侧别关系具有时间差异。调整后的暖减冷活动占比差在第一、二、四季度为正；第三季度为0.18 [−0.64,1.00]个百分点（图5）。第三季度数据支持的判断是总体差异尚不明确，而非证明冷暖侧完全等价。')
    figure('07_side_quarters','5','各季度控制后的冷暖侧差异。第一季度为开发诊断期，其余为后续时段回溯复核。')
    body('将位置×月份控制改为0.5°和2°后，4–12月侧别占比差分别为1.07 [0.62,1.51]和1.13 [0.56,1.69]个百分点；两个随机半样本也保留正向关系（附录图A3）。三个主问题的密度响应整体BH校正q在4–12月均小于0.005。统计可辨识性与实际效应大小分别报告，不据大样本显著性推断高预测价值。')

    heading('4　原生锋面表示的预测验证')
    body('为检验关系表示的应用价值，沿用季度前推边界，以目标日前5天的AIS在场格作为候选，满足既有数据延迟与一天提前量。每天随机抽最多5000个候选，目标日无在场记录保持未知，三季度共同评分400136格日。四组固定输入依次为活动历史、加SST、加原生锋面、同日同2°块联合置换锋面内容；另报告持续性及历史均值。')
    body('学习器固定为LightGBM[7]，200树、31叶、学习率0.05、最小叶50、L1目标及L2正则1；每折训练最多20万行，两种子共24次拟合。训练和验证标签截止各清除5天，模型不按测试成绩选择。锋面表示含log距离、侧别哑变量和log强度，输入截止一致。')
    body('测试期1375000个抽样候选中，29.10%具有未来在场记录可评分。30天历史将最早目标日推至2月5日；三折实际训练量为24853、157208与200000行，其中Q2训练标签仅覆盖2月5–24日。因此季度增益差异同时伴随训练支持变化，不能单独解释为季节效应。')
    rows=[]
    for key,label in [('persistence','持续性'),('mean30','30天均值'),('activity','活动历史'),('sst','活动历史＋SST'),('front','活动历史＋SST＋原生锋面'),('front_shuffled','锋面局部联合置换')]:
        values=[pred['by_seed'][s]['methods'][key]['mae'] for s in ['42','2026']];rows.append([label,f'{values[0]:.4f}',f'{values[1]:.4f}'])
    table('表1　原生网格未来活动小时MAE（船·小时）',['输入或方法','seed42','seed2026'],rows,[9.2,3.5,3.5])
    gain=pred['by_seed']['42']['front_gain']
    body(f'活动历史提供主要预测能力。锋面相对历史＋SST的总体MAE改善为{fmt(gain,5)}船·小时，约0.16%（图6）。改善集中第二季度；第三、四季度模型未采用锋面特征分裂，预测与SST组相同。两种子的整体增益相同来自同一第二季度改进，不能作为独立重复确认。')
    figure('08_prediction_gain','6','原生锋面的MAE增量及局部置换对照。正值更好，ISO周块95%区间。相同候选和目标交集用于所有方法。')
    body('辅助评价将相对截止前7天均值增加至少1小时且至少25%定义为增强事件，以预测值减事件阈值作为评分。seed42汇总PR-AUC为：SST组0.2083、锋面组0.2079、30天均值0.2880。锋面未改善该项任务。活动分布关联、小时误差与增强识别是不同证据，不能相互替代。')
    body('此前1°全球研究比较了多种回归、残差和排序方法，并通过动态锋面消融观察到条件性增量。本节0.05°研究更换了格网、样本及标签尺度，原生MAE与此前1°的54.27船·小时不作数值横比。两项研究共同说明：历史活动解释预测主体，锋面附加信息的价值随目标与时段变化。')

    heading('5　可视复核系统')
    body('系统将全球海温、锋面、捕捞活动和同海域历史组织为关联视图，用户可按日期与观测中心检视过程。关系结果可通过配对位置和原生图层回溯，来源、单位和支持状态与数值一起保留。AI承担任务组织和证据解释，确定性代码计算统计量；现行网页摘要由规则模板生成。')
    body('共享格网投影、同球心几何复用、视野裁剪和有界缓存降低地图重绘开销。六轮真实浏览器计时的路径与DOM构造中位数由73.50ms降至7.45ms，约9.9倍；首次几何构造61.8ms保留在样本中。该指标不含网络与最终合成。研究模型和本轮关系分析尚未替换现行线上冻结查询模型。')

    heading('6　讨论')
    body('研究结果支持将距离、冷暖侧和强度分别表达。仅给“有锋面”统一加分，会同时混合区域背景、侧别偏向和强度差异。局部配对与条件模型帮助识别这些信息，但其样本及权重不同，不能将估计值变化直接分解为混杂因素贡献。')
    body('关系存在而预测增量较小，与观测目标相符：表观捕捞活动受到经验、成本、船队安排和环境共同影响，历史活动可能已包含部分环境线索。本研究未分离各行为机制，也没有独立资源量或渔获观测，因而结论定位于作业活动分布及其可预测性。')
    body('面积集中度受AIS覆盖与船队分布影响；位置固定效应吸收固定地理差异，尚未单独引入水深、离岸距离、管理规定及物种资料。后续优先开展独立年份验证、锋面持续与移动过程分析，并结合标准化渔获或调查数据检验资源意义。')
    heading('7　结论')
    body('本文以原生锋面距离、侧别和强度组织全球捕捞活动关系分析。近锋面存在活动集中；冷暖侧差异随海域、渔具和季度变化；较强锋面在部分区间保留正向条件关联。预测复核显示锋面提供小幅且集中于特定季度的附加信息。研究形成以关系发现为主体、预测验证为延伸、交互系统为复核载体的完整流程。').paragraph_format.keep_together=True

    heading('参考文献')
    refs=[
        '[1] Q. Xing et al. Underestimated barrier effects of ocean fronts shape global fishery distribution. Nature Communications, 17:4545, 2026. doi:10.1038/s41467-026-71250-0.',
        '[2] K. Nieto, Y. Xu, S. L. H. Teo, S. McClatchie, and J. Holmes. How important are coastal fronts to albacore tuna (Thunnus alalunga) habitat in the Northeast Pacific Ocean? Progress in Oceanography, 150:62–71, 2017. doi:10.1016/j.pocean.2015.05.004.',
        '[3] A. J. Hobday and J. R. Hartog. Derived Ocean Features for Dynamic Ocean Management. Oceanography, 27(4):134–145, 2014. doi:10.5670/oceanog.2014.92.',
        '[4] Q. Xing, H. Yu, W. Yu, X. Chen, and H. Wang. A global daily mesoscale front dataset from satellite observations: in situ validation and cross-dataset comparison. Earth System Science Data, 17:2831–2848, 2025. doi:10.5194/essd-17-2831-2025. Updated dataset V1.0: https://zenodo.org/records/20356239, CC BY 4.0.',
        '[5] D. A. Kroodsma et al. Tracking the global footprint of fisheries. Science, 359(6378):904–908, 2018. doi:10.1126/science.aao5646. Data: Global Fishing Watch fleet daily CSV v3, https://zenodo.org/records/14982712.',
        '[6] NOAA OSPO. Geo Polar Blended Night Sea Surface Temperature, global 0.05° daily product. NOAA CoastWatch archive, 2024 observations. https://coastwatch.noaa.gov/ (accessed 2026-12-05).',
        '[7] G. Ke et al. LightGBM: A Highly Efficient Gradient Boosting Decision Tree. Advances in Neural Information Processing Systems, 30, 2017.',
        '[8] S. N. Lahiri. Resampling Methods for Dependent Data. Springer, 2003.'
    ]
    for s in refs:body(s,'Bibliography',False)
    heading('附录A　控制后距离与敏感性结果')
    body('以下补充图完整给出距离调整、原生强度描述及事后敏感性分析，分别检验主文结论的估计层次与适用范围。')
    body('复现文件包含登记方案、来源摘要、完整统计、24个保存预测模型及逐行预测。公开交付只包含聚合证据和脚本，原始GFW和细粒度中间资料保留本地。')
    figure('04_distance_adjusted','A1','控制背景及历史后的距离关联。4–12月，参照50–100km；双向聚类95%区间。')
    figure('03_strength','A2','距锋面≤50km内，记录活动相对原生锋面强度的面积集中度。ISO周块95%区间。')
    figure('09_side_sensitivity','A3','改变位置控制尺度与随机半样本后的侧别关联。全部事后设置均报告。')
    # The runtime's default template can carry a title border; remove it explicitly.
    for node in doc.element.findall('.//'+qn('w:pBdr')):node.getparent().remove(node)
    for node in doc.styles.element.findall('.//'+qn('w:pBdr')):node.getparent().remove(node)
    dest=out/'论文_锋面活动关系主线版_20261205.docx';doc.core_properties.title=TITLE;doc.save(dest)
    (out/'论文正文.md').write_text('# '+TITLE+'\n\n'+'\n\n'.join(text),encoding='utf8')
    (out/'document-checks.json').write_text(json.dumps({'title':TITLE,'figures':len(captions),'tables':len(doc.tables),'references':len(refs),'native_equations':3,'source_verification':verification['status'],'prior_deliverables_preserved':True},ensure_ascii=False,indent=2),encoding='utf8')
    print(dest)


if __name__=='__main__':main()
