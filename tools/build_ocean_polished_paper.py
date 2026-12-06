"""Build the polished single-column manuscript from audited numeric evidence.

Run with the Codex bundled Python. Figures are built separately with the scientific runtime.
"""
import argparse
import json
import re
from pathlib import Path
from docx import Document
from docx.shared import Cm,Pt,RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH,WD_BREAK,WD_TAB_ALIGNMENT
from docx.enum.section import WD_SECTION
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.table import WD_TABLE_ALIGNMENT,WD_CELL_VERTICAL_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

ROOT=Path(__file__).resolve().parents[1]
TITLE='面向捕捞活动预测的海洋锋面动态表示与可视分析'


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--figures',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True);p.add_argument('--refined',action='store_true');a=p.parse_args();a.output.mkdir(parents=True,exist_ok=True)
    e=json.loads((a.figures/'paper-evidence.json').read_text(encoding='utf-8'))['data']
    global_runs=e['global']['runs'];g=global_runs[0];metrics=g['metrics'];fixed=e['fixed']['runs']
    doc=Document();doc.core_properties.title=TITLE;doc.core_properties.subject='2024年全球回溯实验与区域筛选研究'
    doc.core_properties.author='';doc.core_properties.keywords='海洋锋面; 表观捕捞活动; 区域筛选; 时间前推; 可视分析'
    sec=doc.sections[0];sec.page_width=Cm(21);sec.page_height=Cm(29.7)
    sec.top_margin=Cm(2.2);sec.bottom_margin=Cm(2.1);sec.left_margin=Cm(2.3);sec.right_margin=Cm(2.3)
    sec.header_distance=Cm(.75);sec.footer_distance=Cm(.75)
    def style(name,size,bold=False,before=0,after=0):
        st=doc.styles[name] if name in doc.styles else doc.styles.add_style(name,WD_STYLE_TYPE.PARAGRAPH)
        st.font.name='Times New Roman';st.font.size=Pt(size);st.font.bold=bold;st.font.color.rgb=RGBColor(0,0,0)
        st.element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'),'SimSun' if not bold else 'SimHei')
        pf=st.paragraph_format;pf.space_before=Pt(before);pf.space_after=Pt(after);pf.widow_control=True
        return st
    normal=style('Normal',11,after=3);normal.paragraph_format.line_spacing=Pt(16)
    normal.paragraph_format.alignment=WD_ALIGN_PARAGRAPH.JUSTIFY;normal.paragraph_format.first_line_indent=Cm(.36)
    style('Title',17,True,after=9).paragraph_format.alignment=WD_ALIGN_PARAGRAPH.CENTER
    for name,size,before in [('Heading 1',13,12),('Heading 2',11.5,8)]:
        s=style(name,size,True,before,3);s.paragraph_format.keep_with_next=True;s.paragraph_format.first_line_indent=Cm(0)
    style('Caption',9.5,after=8).paragraph_format.line_spacing=Pt(13)
    style('Bibliography',9.5,after=4).paragraph_format.line_spacing=Pt(13)
    style('Table Text',10,after=0).paragraph_format.line_spacing=Pt(13.5)
    for s in ['Title','Caption','Bibliography','Table Text']:
        doc.styles[s].paragraph_format.first_line_indent=Cm(0)
    for st in doc.styles:
        for node in list(st.element.iter(qn('w:pBdr'))):node.getparent().remove(node)
    if a.refined:
        normal.font.size=Pt(10);normal.paragraph_format.line_spacing=Pt(12.6);normal.paragraph_format.space_after=Pt(3.0)
        for name in ['Normal','Caption','Bibliography','Table Text']:
            pr=doc.styles[name].element.get_or_add_pPr();snap=OxmlElement('w:snapToGrid');snap.set(qn('w:val'),'0');pr.append(snap)
        for name in ['Title','Heading 1','Heading 2']:
            st=doc.styles[name];st.font.name='Arial';st.element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'),'Microsoft YaHei')
        doc.styles['Title'].font.size=Pt(20);doc.styles['Title'].paragraph_format.line_spacing=Pt(27)
        doc.styles['Title'].paragraph_format.space_after=Pt(8)
        doc.styles['Heading 1'].paragraph_format.space_before=Pt(8)
        doc.styles['Caption'].font.size=Pt(8.2);doc.styles['Caption'].paragraph_format.line_spacing=Pt(10.3)
        sec.top_margin=Cm(1.9);sec.bottom_margin=Cm(1.8)
        sec.different_first_page_header_footer=True
        hp=sec.header.paragraphs[0];hp.paragraph_format.first_line_indent=Cm(0);hp.paragraph_format.space_after=Pt(0)
        hp.add_run('海洋锋面与捕捞活动').font.size=Pt(7)
        hp.paragraph_format.tab_stops.add_tab_stop(Cm(17.3),WD_TAB_ALIGNMENT.RIGHT)
        hp.add_run('\tFRONT–ACTIVITY MODELLING').font.size=Pt(7)
        for run in hp.runs:run.font.color.rgb=RGBColor.from_string('667C86')
    footer=sec.footer.paragraphs[0];footer.alignment=WD_ALIGN_PARAGRAPH.CENTER
    field=OxmlElement('w:fldSimple');field.set(qn('w:instr'),'PAGE');footer._p.append(field)
    for rr in footer.runs:rr.font.size=Pt(8)
    # Avoid figure recompression in Word.
    settings=doc.settings.element;comp=OxmlElement('w:doNotAutoCompressPictures');settings.append(comp)
    manuscript=[]
    def body(text,style_name=None,indent=True):
        para=doc.add_paragraph(style=style_name);para.add_run(text)
        if not indent:para.paragraph_format.first_line_indent=Cm(0)
        manuscript.append(text);return para
    def heading(text,level=1):
        manuscript.append('\n'+'#'*(level+1)+' '+text);return doc.add_paragraph(text,style=f'Heading {level}')
    def columns(section,n):
        c=section._sectPr.find(qn('w:cols'))
        if c is None:c=OxmlElement('w:cols');section._sectPr.append(c)
        c.set(qn('w:num'),'1');c.set(qn('w:space'),'340')
    def new_columns(n,kind=WD_SECTION.CONTINUOUS):
        s=doc.add_section(kind);columns(s,n);return s
    def figure(name,caption,width=12.2):
        width=min(width,16.2)
        para=doc.add_paragraph();para.alignment=WD_ALIGN_PARAGRAPH.CENTER
        para.paragraph_format.first_line_indent=Cm(0);para.paragraph_format.space_before=Pt(4);para.paragraph_format.space_after=Pt(2)
        para.paragraph_format.line_spacing=1;para.paragraph_format.keep_with_next=True
        pic=para.add_run().add_picture(str(a.figures/(name+'.png')),width=Cm(width))
        pic._inline.docPr.set('descr',caption)
        para=body(caption,'Caption',False);para.alignment=WD_ALIGN_PARAGRAPH.JUSTIFY;para.paragraph_format.keep_with_next=False
    def table(title,headers,rows,widths):
        total=sum(widths);widths=[w*16.2/total for w in widths]
        cap=body(title,'Caption',False);cap.paragraph_format.keep_with_next=True;cap.paragraph_format.space_after=Pt(3)
        tab=doc.add_table(rows=1,cols=len(headers));tab.alignment=WD_TABLE_ALIGNMENT.CENTER;tab.autofit=False
        for j,w in enumerate(widths):tab.columns[j].width=Cm(w)
        def border(el,side,val='single',sz='6'):
            b=OxmlElement('w:'+side);b.set(qn('w:val'),val);b.set(qn('w:sz'),sz);b.set(qn('w:color'),'000000');el.append(b)
        borders=OxmlElement('w:tblBorders')
        for side in ['top','bottom']:border(borders,side,sz='7')
        for side in ['left','right','insideH','insideV']:border(borders,side,'nil','0')
        tab._tbl.tblPr.append(borders)
        margins=OxmlElement('w:tblCellMar')
        for side,value in [('top','40' if a.refined else '55'),('bottom','40' if a.refined else '55'),('left','45'),('right','45')]:
            el=OxmlElement('w:'+side);el.set(qn('w:w'),value);el.set(qn('w:type'),'dxa');margins.append(el)
        tab._tbl.tblPr.append(margins)
        for ri,vals in enumerate([headers]+rows):
            row=tab.rows[0] if ri==0 else tab.add_row()
            trpr=row._tr.get_or_add_trPr();trpr.append(OxmlElement('w:cantSplit'))
            if ri==0:trpr.append(OxmlElement('w:tblHeader'))
            for j,val in enumerate(vals):
                cell=row.cells[j];cell.width=Cm(widths[j]);cell.vertical_alignment=WD_CELL_VERTICAL_ALIGNMENT.CENTER
                para=cell.paragraphs[0];para.style=doc.styles['Table Text'];para.paragraph_format.first_line_indent=Cm(0)
                para.alignment=WD_ALIGN_PARAGRAPH.LEFT if j==0 else WD_ALIGN_PARAGRAPH.CENTER
                para.paragraph_format.keep_with_next=ri<len(rows)
                r=para.add_run(str(val));r.bold=ri==0
                if ri==0:
                    b=OxmlElement('w:tcBorders');border(b,'bottom',sz='4');cell._tc.get_or_add_tcPr().append(b)
        # Keep header with first body row; let multirow tables flow naturally.
        for para in tab.rows[0].cells[0].paragraphs:para.paragraph_format.keep_with_next=True
        manuscript.append(title+'\n'+' | '.join(headers)+'\n'+'\n'.join(' | '.join(map(str,r)) for r in rows))
        tail=doc.add_paragraph();tail.paragraph_format.line_spacing=Pt(2);tail.paragraph_format.space_after=Pt(2);tail.paragraph_format.first_line_indent=Cm(0)
    def math_run(text):
        r=OxmlElement('m:r');t=OxmlElement('m:t');t.text=text;r.append(t);return r
    def sub(base,index):
        node=OxmlElement('m:sSub');b=OxmlElement('m:e');b.append(math_run(base));s=OxmlElement('m:sub');s.append(math_run(index));node.append(b);node.append(s);return node
    def equation(parts,number):
        para=doc.add_paragraph();para.paragraph_format.first_line_indent=Cm(0);para.paragraph_format.space_before=Pt(3);para.paragraph_format.space_after=Pt(4)
        para.paragraph_format.line_spacing=1.1;para.paragraph_format.tab_stops.add_tab_stop(Cm(16.1),WD_TAB_ALIGNMENT.RIGHT)
        math=OxmlElement('m:oMath')
        for item in parts:math.append(sub(*item) if isinstance(item,tuple) else math_run(item))
        para._p.append(math);para.add_run('\t('+str(number)+')')
        manuscript.append('公式 '+str(number)+' '+str(parts))
    doc.add_paragraph(TITLE,style='Title')
    en=body('Dynamic Ocean Front Representation and Visual Analysis for Fishing Activity Forecasting',indent=False)
    en.alignment=WD_ALIGN_PARAGRAPH.CENTER
    for r in en.runs:r.font.size=Pt(11)
    authors=body('孙晨涵　崔家瑞　郭力华　刘佳禾',indent=False);authors.alignment=WD_ALIGN_PARAGRAPH.CENTER
    aff=body('山东大学计算机科学与技术学院',indent=False);aff.alignment=WD_ALIGN_PARAGRAPH.CENTER
    for r in aff.runs:r.font.size=Pt(10)

    if a.refined:
        en=doc.add_paragraph('The Incremental Value of Ocean Fronts for Fishing Activity Forecasting and Regional Selection')
        en.alignment=WD_ALIGN_PARAGRAPH.CENTER;en.paragraph_format.first_line_indent=Cm(0);en.paragraph_format.space_after=Pt(10)
        en.paragraph_format.line_spacing=Pt(12)
        for run in en.runs:run.font.size=Pt(9.2);run.font.name='Times New Roman'
    abstract=('摘要　海洋锋面为渔业分布提供环境线索，将其用于未来作业区域预测，需要区分船队活动惯性、锋面内容和观测覆盖的作用。本文设计由侧别差、历史统计和变化量组成的动态锋面表示，与活动历史、海表温度及有效支持联合建模。在2024年全球日尺度资料上，以季度前推、联合消融、匹配置换和固定历史窗口分别检验预测能力与锋面增量。'
      '在101.54万共同实测格日上，活动历史模型MAE为54.27船·小时，较持续性降低10.17%；扩展锋面在主设置下额外改善0.23%，收益随抽样和提前量变化。区域排序未稳定优于小时回归；第二季度固定40天训练窗后，锋面在三种抽样下使选格损失分别下降2.74%、8.71%和10.19%。'
      '系统进一步以共享格网投影、几何复用和视野裁剪降低重绘开销，六轮浏览器实测中位数从73.50 ms降至7.45 ms。研究形成动态锋面建模、条件增量检验与交互可视分析相衔接的应用流程。')
    par=body(abstract,indent=False);par.paragraph_format.left_indent=Cm(.5);par.paragraph_format.right_indent=Cm(.5)
    par.paragraph_format.line_spacing=Pt(15)
    for r in par.runs:r.font.size=Pt(10)
    key=body('关键词　海洋锋面；表观捕捞活动；时间前推；区域筛选；可视分析',indent=False)
    for r in key.runs:r.font.size=Pt(9)
    figure('fig1_framework','图1　研究流程。多源数据在共同截止时间与格网上构造特征，分别检验活动小时预测和区域筛选，并以配对对照追踪锋面增量。',17.0)
    new_columns(2)
    heading('1　引言')
    body('海洋锋面连接温度、营养盐和水团差异，能够改变生物聚集与捕捞活动的空间分布。已有研究利用锋面、上升流等衍生海洋特征辅助栖息地预测与动态管理[1]，并将锋面距离和温度梯度用于金枪鱼CPUE建模[2]。高分辨率日产品的积累，为检验这些环境关系能否转化为可用预测提供了条件。')
    body('面向实际应用，环境关联与未来选区之间仍有两层距离。首先，船队具有显著活动惯性，环境模型需在历史活动基线之外体现增量。其次，逐格数值误差与区域筛选并非同一目标：误差较低的模型未必选出更有参考价值的位置。观测缺失、产品时间和资料覆盖还会改变比较范围。')
    body('本文围绕锋面动态表示、未来活动估计和区域筛选建立统一流程。针对静态比例缺少时间状态的问题，以冷暖侧比例差和历史变化补充锋面描述；针对活动惯性与观测覆盖的混杂，将活动历史、环境内容和有效支持分组建模；通过同学习器消融与匹配置换检验锋面贡献，并分别评价小时误差与选格损失。')
    body('本文的工作体现在三个方面。方法上，构建七项锋面内容与独立历史支持率组成的动态扩展表示，并与活动记忆联合预测。实验上，在全球日尺度资料上完成468次正式拟合，给出特征、结构和目标对照，识别收益的时距与季度条件。系统上，实现同一海域的数据浏览、预测查询和历史复核，并以共享格网投影与视野裁剪减少重复计算。')
    heading('2　相关工作')
    body('渔业预测主要沿环境适宜性、统计学习和动态决策三条路线发展。热锋与叶绿素适宜区叠加可形成潜在渔区[3]；提升树、GAM和随机森林则学习环境变量与CPUE的非线性关系[2,4]。这些方法为本文的规则、加性样条和树模型参照提供依据，文献任务与本文活动小时标签分别评价。')
    body('锋面表示也影响可见的关系结构。已有全球研究揭示跨锋两侧的偏好与屏障作用[5]，提示整体汇总可能掩盖不同响应。本文在静态锋线及冷暖侧比例之外加入历史统计，检验表示细化是否提供额外预测信息。EcoCast等系统将目标物种与兼捕风险转为动态管理图层[6]；本文借鉴其预测到决策的衔接思路，将小时误差与选格损失分别报告。')
    heading('3　任务与方法')
    heading('3.1　数据对齐与观测支持',2)
    body('研究使用2024年366天数据。锋面来自全球日尺度中尺度锋面产品[7]，SST来自NOAA OSPO夜间融合产品[9]；两者原生网格均为0.05°。活动来自GFW固定v3分发[8,13]，以0.01°记录累加为1°格内的在场小时与表观捕捞小时。SST取有效水面像元均值与标准差，锋线、暖侧和冷侧取有效产品像元比例。')
    body('目标格存在在场记录时，捕捞小时可作为已观测标签，其中零值保留；无在场记录则标为不可用。在场支持用于区分已记录零与未知，并不等同于完整AIS接收覆盖。锋面采用产品名义日历与编码，SST原生时间另行核验；实验使用固定分发版本作历史回放。')
    table('表1　受控特征组与维度',['组别','内容','维度'],[
      ['A　活动','滞后活动、在场、统计量、位置与年内周期','21'],
      ['C　覆盖控制','A＋SST均值/波动及SST/锋面有效比例','25'],
      ['F　静态锋面','C＋锋线、暖侧、冷侧比例','28'],
      ['H　扩展锋面','F＋侧别差、历史变化与支持率','36']], [2.0,4.9,1.3])
    body('设目标日为d，提前量为h，统一假定发报前4天的数据可用，则最新输入日u=d−h−4。各提前量使用相同输入限制，避免把较新的环境或活动赋予某一模型。该设定是保守的离线发布情景；真实业务延迟需要另行校准。')
    heading('3.2　锋面动态表示与活动记忆',2)
    body('同一日的锋线比例只描述当前空间足迹，难以区分近期稳定出现、刚进入或持续减弱的锋面。为保留这类历史差异，我们将逐日锋面快照扩展为包含侧别、历史状态和变化量的格网表示（图2）。')
    figure('fig7_dynamic_design','图2　动态锋面表示。侧别差与过去窗口统计构成七项新增内容，历史支持率单独保留，用于区分环境内容与资料可用性。',14.8)
    body('活动组A包含u、u−1、u−2三天的活动、在场与记录标志，以及截至u的7/30天活动均值、标准差、最大值和有效记录比例，并加入经纬度与年内周期。覆盖控制组C增加SST及两类产品有效比例；F再加入三类静态锋面比例。')
    body('扩展组H增加冷暖侧比例差、过去7/14天锋线均值、7天标准差、相对1/7日前的变化、7天侧别差均值及有效支持率。历史统计只使用锋面有效比例不低于0.8的日期，缺失输入由LightGBM原生处理；随机森林与样条参照使用训练期中位数填补。1°比例描述格内混合足迹，原生强度和精确跨锋距离留待细网格研究。')
    figure('fig8_joint_model','图3　活动记忆与动态锋面联合建模。所有输入遵循同一海格和截止时间，提升树输出未来活动小时，再在查询范围内选格。',15.7)
    equation([('x','i,d'),' = [',('a','i,≤u'),', ',('s','i,u'),', ',('c','i,u'),', ',('z','i,≤u'),']'],1)
    body('式(1)中，a、s、c、z分别表示活动历史、海温、有效支持和锋面内容。联合特征通过LightGBM[10]学习非线性交互，原始小时目标采用绝对误差损失；log1p目标版本作为对照。相同学习器、训练行与超参数下比较C、F和H，以分离特征内容与模型结构的作用。')
    equation([('L','reg'),' = ∑ |',('y','i,d'),' − ',('f','θ'),'(',('x','i,d'),')|'],2)
    body('另比较持续性、3/30日均值、训练逐格均值、环境分箱规则、随机森林[11]与加性样条Ridge参照。残差方案先用训练期内部时间前推生成活动基线预测，再学习环境修正；修正强度仅由验证期从0、0.25、0.5、1选择。')
    body('采用提升树的动机是活动滞后、环境与支持变量之间可能存在非线性交互；随机森林与加性样条分别提供另一类树结构和加性参照。LightGBM承担预测器角色，本文重点检验锋面表示及其附加信息。残差修正用于检验环境能否单独修正历史基线，区域排序用于检验目标对齐；这些候选均通过相同时间协议评价，结构和特征的作用分别报告。')
    heading('3.3　区域筛选与排序目标',2)
    body('在12个固定海域中心的500km圈内，候选集合由最近可用日有在场记录的格组成。模型先对全部候选评分并选择首位，再核目标观测。以最佳已观测候选为参照，定义选格损失R：')
    equation([('R','d,r'),' = max ',('y','j,d'),' − ',('y','i*,d')],3)
    body('式(3)的最大值在圈内已观测候选中取，i*由模型在全部候选中选出。所选目标未知时，该模型在该圈日不可评价；主比较取所有参与方法首选均有观测的共同圈日，并报告保留比例。')
    body('区域模型使用相同查询组训练小时回归与LambdaMART[12]。原排序将组内正活动名次离散为1–4级，真实零为0。效用对齐版本改用训练全局小时量级编码，并按训练组最大活动规模加权；另设不加权版本，分别检验编码与权重。完整定义见附录。')
    heading('4　实验设计')
    body('实验按Q2、Q3、Q4前推，训练边界分别为2月底、5月底、8月底，验证边界为3月底、6月底、9月底。训练及验证标签截止按输入延迟清除，模型选择只读取验证期。全部2024数据已用于方法开发，本研究报告回溯检验结果；年度留出另行开展。')
    body('全球任务比较1–3天提前量，主设置为1天、seed42；另以seed2026检查抽样。每个学习器共享至多15万训练行。区域任务固定3天，采用seed42、2026、7的80%完整查询组抽样，所有方法共享同一抽样。回归误差在共同实测格日上计算；区域损失在共同可评价圈日上计算。')
    body('LightGBM固定200树、31叶、学习率0.05、叶最少50条和L2正则1。配对误差按日汇总，以ISO日历周为块重采样1000次，seed42[14]。错位对照在同日、地理分区、相近覆盖和相同缺失模式内联合置换锋面内容。固定40天训练窗用于检查扩展历史长度对季度比较的影响。')
    heading('5　结果')
    heading('5.1　活动历史提供主要预测能力',2)
    body('主设置包含1,630,294候选格日，其中1,015,377具有目标观测。活动历史模型MAE为54.27船·小时，较持续性的60.41降低10.17%（表2、图4）。加入SST及覆盖后为54.27，静态锋面为54.25，扩展锋面为54.15。复杂残差修正为54.55，未显示稳定结构优势。')
    rows=[]
    for label,key in [('持续性','persistence'),('3日均值','mean3'),('30日均值','mean30'),('随机森林（静态/log）','rf_static_log'),('活动历史（L1）','lgb_activity_raw'),('SST及覆盖','lgb_coverage_raw'),('静态锋面','lgb_static_raw'),('扩展锋面','lgb_dynamic_raw'),('残差修正','residual_dynamic')]:
        rows.append([label,f'{metrics[key]["mae"]:.2f}',f'{metrics[key]["rmse"]:.2f}'])
    table('表2　主设置的逐格预测误差',['方法','MAE','RMSE'],rows,[4.2,2.0,2.0])
    body('表2为固定配置的描述性汇总。各季度按验证期冻结的完整候选均为残差动态模型，其对验证所选非锋面基线的MAE改善为1.29，95%周块区间为[−0.53,3.50]。后续分析分别检验模型结构和受控特征的作用。')
    figure('fig2_prediction','图4　全局误差比较。活动历史构成主要预测能力；扩展锋面在主设置中的附加收益较小。')
    heading('5.2　锋面增量依赖抽样与提前量',2)
    body('相对覆盖控制，静态锋面改善0.015船·小时，区间[−0.007,0.038]；扩展锋面改善0.123，区间[0.016,0.235]，约为控制MAE的0.23%。加入相同历史有效支持率后，扩展特征增量仍为0.123。')
    figure('fig3_front_robustness','图5　扩展锋面相对覆盖控制的MAE改善及95%周块区间。正值有利于锋面；改变训练抽样或提前量后，增量未保持一致。')
    body('同为1天提前量时，seed2026的增量为−0.066；2天、3天分别为−0.212和−0.075（图5）。正确配准相对错位的增量也随设置变化：主设置为0.204，第二种子为−0.017。该结果表明，模型利用锋面内容的程度受训练资料和目标时距影响，单一正向消融不足以概括整体收益。')
    heading('5.3　排序目标未稳定改善选区',2)
    body('区域同样本对照中，原名次排序相对小时回归的损失改善分别为−53.63、−77.61、−34.79船·小时。效用对齐后，相应改善为−55.33、−23.25、−63.59（图6）。保留活动量级改善了部分设置，但尚未形成稳定的目标优势。')
    figure('fig4_objective','图6　两种区域排序相对同输入小时回归的选格损失改善。蓝色为原名次排序，橙色为效用加权排序；误差线为95%周块区间。')
    body('原排序中，完整锋面相对覆盖及历史支持的增量在三种子下为18.77、3.66、6.93船·小时，区间均跨零。区域阶段共同可评价圈日占比为83.4%–83.8%；加入效用模型后为82.1%–83.0%。固定结构比较支持将小时回归列为后续实现的优先候选，区域排序用于检验目标差异及条件增量；验证期实际选择与固定配置比较分别报告。')
    heading('5.4　第二季度的条件性锋面信号',2)
    body('在原区域排序的季度分析中，第二季度三个种子加入锋面后的损失下降约14%–17%。将各折训练历史统一为40天后，三个点估计仍为正：损失分别下降2.74%、8.71%、10.19%，其中两组95%区间为正、一组跨零（图7、表3）。')
    figure('fig5_q2_control','图7　第二季度固定40天训练窗后的锋面增量。三种抽样方向一致，点估计及置信区间显示效应幅度仍有不确定性。')
    table('表3　第二季度固定历史复核（船·小时）',['种子','改善量','95%区间','相对改善'],[
      [r['seed'],f'{r["quarters"]["Q2"]["gain"]["point"]:.2f}',
       f'[{r["quarters"]["Q2"]["gain"]["ci95"][0]:.2f}, {r["quarters"]["Q2"]["gain"]["ci95"][1]:.2f}]',
       f'{r["quarters"]["Q2"]["gain"]["relative_gain_percent"]:.2f}%'] for r in fixed],[1.0,1.9,3.4,1.9])
    body('其他季度的效应方向及幅度波动更大。对Q2与Q4增量之差直接重采样，三种子中仅一组区间为正。当前证据支持特定季度条件下的增量线索，尚需在其他年度区分环境、船队组成与训练资料的影响。固定窗与扩展窗的可评价集合不同，二者分别解释。')
    heading('6　交互证据系统')
    body('系统采用校内研究计算、受控发布与公网查询的分层架构，将数据浏览、历史比较和区域查询组织为同一流程（图8）。全球SST以1°概览显示，区域内保留细分辨率海温；共享经纬边界网格解决球面投影下长矩形像元的条带接缝。用户选择日期和观测中心后，可对照锋面、活动与同格历史，并查看来源日期、有效支持和模型依据。')
    body('数值计算与证据呈现分开：研究流水线完成特征构造、训练和模型推理，线上确定性服务提供查询与聚合，界面负责结果和不可用状态。研究LightGBM尚未接入现行网页，图8显示现行冻结模型的查询结果。历史研究产品、近期热锋候选和线上模型分别管理；近期更新脚本已完成首轮14天SST与候选生成。功能验收覆盖日期、全球层、旋转、缩放和源值核对，用户任务效率留待独立使用研究。')
    figure('fig10_live_system','图8　系统真实界面。区域预测展示推荐格、预计值与事后观测，同海域历史页展示一周锋面梯度。截图对应2024年8月22日，线上模型与本文研究模型分开管理。',16.0)
    heading('6.1　共享格网投影与视野裁剪',2)
    body('原全球球面绘制逐格重复投影相邻顶点。优化后先计算一度共享格网，同一球心复用几何路径，日期变化只更新颜色分组；球缘沿用原裁剪，保持相邻格边界一致。平面视图裁剪屏外游程，并保留视野缓冲区；平移越界或缩小时重新生成几何。同帧数据到达和滚轮事件合并处理，区域日栅格采用容量为三天的缓存。')
    heading('6.2　绘制效率与一致性',2)
    body('在同一浏览器、同一日期和视野下，交替执行两版各六次全球与区域切换。全球SVG重绘中位数由73.50 ms降至7.45 ms，约加速9.9倍（图9）；新版首次几何生成61.8 ms也计入样本。区域重绘中位数由22.75 ms降至16.10 ms，路径文本减少62.4%。计时包含路径生成与DOM构造，网络等待和随后页面合成另计。')
    figure('fig9_render_performance','图9　全球海图重绘耗时。点表示各次测量，含新版首次几何生成；对比检验整套绘制优化的开销变化，不分配各模块的独立贡献。',13.5)
    body('四个日期与六个球心组成24组全球路径对照，所有颜色路径与原版逐字符串一致；四组平面裁剪通过独立像元相交计算核对。真实页面验证平移、滚轮、球面转动、换日和推荐格定位。上述测试说明显示优化保留了既有几何与交互行为，用户任务效率仍需独立实验。')
    heading('7　讨论')
    body('锋面关联转为预测收益，需要同时面对活动惯性、表示尺度与观测支持。1°聚合适合全球比较，却会混合单条锋面的两侧与细尺度响应；扩展历史特征改善了部分设置，但未覆盖原生强度和几何。未来应在固定评价器下逐项引入距离、强度和跨锋结构，并通过年度留出确认条件性发现。')
    body('本研究以AIS作业行为而非鱼群调查或渔获为标签，观测支持也随船队和接收条件变化。时间块区间主要描述时间不确定性，空间依赖及未观测候选仍影响区域评价。后续应扩大可评价范围，并结合渔获、航程和成本检验实际作业效用。')
    heading('8　结论')
    body('本文构建活动记忆与动态锋面联合建模流程，以侧别差、历史统计和变化量补充静态表示，并通过覆盖控制、消融和匹配置换检验附加信息。活动历史提供主要预测能力；锋面在特定设置及第二季度区域筛选中呈现增量线索，其收益随抽样、时距与历史窗口变化。共享格网投影与视野裁剪进一步降低了可视分析的重绘开销，形成可复跑的研究流程和可交互的应用系统。').paragraph_format.keep_together=True
    heading('参考文献')
    refs=[
      '[1] A. J. Hobday and J. R. Hartog. Derived Ocean Features for Dynamic Ocean Management. Oceanography, 27(4):134–145, 2014. doi:10.5670/oceanog.2014.92.',
      '[2] K. Nieto, Y. Xu, S. L. H. Teo, S. McClatchie, and J. Holmes. How important are coastal fronts to albacore tuna (Thunnus alalunga) habitat in the Northeast Pacific Ocean? Progress in Oceanography, 150:62–71, 2017. doi:10.1016/j.pocean.2015.05.004.',
      '[3] A. G. Suhadha and W. Asriningrum. Potential Fishing Zones Estimation Based on Approach of Area Matching Between Thermal Front and Mesotrophic Area. Jurnal Ilmu dan Teknologi Kelautan Tropis, 12(2):567–583, 2020. doi:10.29244/jitkt.v12i2.28305.',
      '[4] H. Han et al. Environment variables affect CPUE and spatial distribution of fishing grounds on the light falling gear fishery in the northwest Indian Ocean at different time scales. Frontiers in Marine Science, 9:939334, 2022. doi:10.3389/fmars.2022.939334.',
      '[5] Q. Xing et al. Underestimated barrier effects of ocean fronts shape global fishery distribution. Nature Communications, 17:4545, 2026. doi:10.1038/s41467-026-71250-0.',
      '[6] E. L. Hazen et al. A dynamic ocean management tool to reduce bycatch and support sustainable fisheries. Science Advances, 4(5):eaar3001, 2018. doi:10.1126/sciadv.aar3001.',
      '[7] Q. Xing, H. Yu, W. Yu, X. Chen, and H. Wang. A global daily mesoscale front dataset from satellite observations: in situ validation and cross-dataset comparison. Earth System Science Data, 17:2831–2848, 2025. doi:10.5194/essd-17-2831-2025.',
      '[8] D. A. Kroodsma et al. Tracking the global footprint of fisheries. Science, 359(6378):904–908, 2018. doi:10.1126/science.aao5646.',
      '[9] NOAA OSPO. Geo Polar Blended Night Sea Surface Temperature, global 0.05° daily product. NOAA CoastWatch data archive, 2024 observations. https://coastwatch.noaa.gov/ (accessed 2026-12-05).',
      '[10] G. Ke et al. LightGBM: A Highly Efficient Gradient Boosting Decision Tree. Advances in Neural Information Processing Systems, 30:3146–3154, 2017.',
      '[11] L. Breiman. Random Forests. Machine Learning, 45:5–32, 2001. doi:10.1023/A:1010933404324.',
      '[12] C. J. C. Burges. From RankNet to LambdaRank to LambdaMART: An Overview. Microsoft Research Technical Report MSR-TR-2010-82, 2010.',
      '[13] Global Fishing Watch. Apparent fishing effort, fleet daily CSV release v3, 2025 distribution. Zenodo record 14982712. https://zenodo.org/records/14982712 (accessed 2026-12-05).',
      '[14] S. N. Lahiri. Resampling Methods for Dependent Data. Springer, 2003.'
    ]
    for ref in refs:
        para=body(ref,'Bibliography',False);para.paragraph_format.left_indent=Cm(.45);para.paragraph_format.first_line_indent=Cm(-.45)
        para.alignment=WD_ALIGN_PARAGRAPH.LEFT
    new_columns(2)
    # Supplementary methods use a new page, keeping the main narrative continuous.
    new_columns(1,WD_SECTION.CONTINUOUS)
    heading('附录A　复现细节与补充结果')
    heading('A.1　训练与评价边界',2)
    table('表A1　季度前推边界',['测试季','训练边界','验证边界'],[
      ['Q2','2024-02-29','2024-03-31'],['Q3','2024-05-31','2024-06-30'],['Q4','2024-08-31','2024-09-30']],[1.3,3.45,3.45])
    body('令某阶段名义边界为b，该阶段可用训练/验证标签最晚为b−(h+3)。例如h=3时，Q2训练截止2月23日、验证截止3月25日；测试目标为第二季度。特征截止始终为目标前h+4日。固定40天窗包括标签截止日及其之前39个日历日。')
    body('全球模型的训练行按种子抽样至15万；区域模型先排除训练标签未知及组内常值组，再抽取80%完整组并施加15万行上限。候选组在测试时不按目标观测预筛。多个查询圈可能共享格，统计单位及空间依赖据此解释。')
    heading('A.2　模型与目标',2)
    body('树模型版本为LightGBM 4.6.0，固定200树、31叶、学习率0.05、叶最少50条、正则1、4线程。随机森林为60树、最大深度18、叶最少20条、特征比例0.8。加性参照每变量5结点三次B样条、常数外推，标准化后Ridge系数10；raw与log目标分别训练并保留。')
    body('原排序按组内正活动的平均名次编码为1–4级、零为0，增益为[0,1,3,7,15]，截断位置10。效用版本以训练小时99.9分位（至少1小时）设上限，将log1p小时划分31级，增益还原为小时量级；组权重为截断组最大小时除以训练组均值，各行在组内等权。加权时关闭LambdaRank梯度归一；不加权完整版本单独训练。')
    body('残差训练使用三段内部时间前推，至少保留14天初始历史；每段基线训练标签截止不晚于该段首个预测目标日−h−4。完整活动基线使用全训练行，修正器使用共同OOF行；同时保留OOF子集直接预测参照，以说明可用训练信息差异。')
    heading('A.3　实验规模与核验',2)
    table('表A2　正式拟合组成',['阶段','内容','次数'],[
      ['全球主/次任务','4条件×3季度×24拟合','288'],['覆盖及样条补测','历史支持6＋log样条12','18'],
      ['区域名次对照','3种子×3季度×10','90'],['效用对齐','3种子×3季度×6','54'],
      ['固定历史','3种子×3季度×2','18'],['合计','仅计正式完成配置','468']],[2.5,4.4,1.3])
    body('正式流程保留源文件与派生数组摘要、参数、验证选择锁和逐行预测。408个保存模型完成抽样推理复核；目标索引与日产品、动态特征的过去窗口、错位匹配与缺失掩膜、未知目标语义及日历周重采样均通过检查，共9项科学语义测试。失败或中止的开发尝试未计入表A2。')
    body('Q2与Q4增量差以季度内独立周块抽样计算，种子42、2026、7的95%区间分别为[−100.38,40.28]、[−58.15,76.54]、[29.02,241.54]。这些区间直接检验差异，不以单季度显著性替代季度对比。')
    figure('figA1_fixed_history','图A1　固定40天历史后的全部季度与种子。蓝、橙、灰分别为Q2、Q3、Q4；95%周块区间展示不确定性，第二季度同向线索与其他季度波动同时保留。')
    heading('A.4　评价支持与解释',2)
    body('主全球任务有目标观测的候选比例约62.3%。区域名次阶段共有3224圈日；三种子共同可评价数为2689、2703、2700，效用阶段为2648、2675、2664。固定窗双模型Q2配对数为967、970、954；比较方法集合变化时，共同支持也会变化，绝对损失不跨集合直接比较。')
    body('选格并列时以固定格编号排序，参照最大值仅取圈内已观测格。所有方法所选目标均已观测的圈日用于主比较；两方法配对与各方法可评价率作为敏感性结果保留。未知候选的真实最优及覆盖外新船队不在本轮评价范围。')
    # Full-width supplemental visual page: map and system each has one purpose.
    new_columns(1,WD_SECTION.CONTINUOUS)
    heading('附录B　研究范围与系统流程')
    figure('figA2_regions','图B1　12个固定区域中心及500km查询圈。底图采用Natural Earth海岸线；圆形足迹按球面距离计算，编号对应表B1。',15.0)
    table('表B1　区域中心与坐标',['编号','区域','经度/纬度','编号','区域','经度/纬度'],[
      ['1','东海','124°E / 30°N','7','智利','75°W / 35°S'],
      ['2','日本以东','145°E / 38°N','8','巴塔哥尼亚','58°W / 45°S'],
      ['3','北海','3°E / 56°N','9','本格拉','12°E / 28°S'],
      ['4','加利福尼亚','125°W / 35°N','10','阿拉伯海','65°E / 18°N'],
      ['5','西北大西洋','65°W / 43°N','11','西澳大利亚','113°E / 28°S'],
      ['6','秘鲁','80°W / 10°S','12','新西兰以东','175°E / 42°S']],[1.0,3.1,4.4,1.0,3.1,4.4])
    figure('fig6_system','图B2　系统证据流程。来源与有效支持随查询结果传递，用户可围绕同一位置比较历史与模型依据。此图为功能流程示意。',15.0 if a.refined else 17.0)
    body('实现范围：全球海温概览已覆盖2024年366天，区域研究图层按其实际支持显示；历史产品、研究模型及近期热锋候选分版保存。学校首轮更新生成14天SST与热锋候选，并登记一次后续调度。该工程流程与本文旧年度模型评估分开验收。',indent=False)
    name='论文_锋面动态表示与可视分析_润色版_20261205.docx';doc.save(a.output/name)
    (a.output/'论文正文.md').write_text('# '+TITLE+'\n\n'+'\n\n'.join(manuscript),encoding='utf-8')
    (a.output/'排版与证据说明.json').write_text(json.dumps({'title':TITLE,'format':'A4 single-column; 11pt body; 16pt leading; academic centered title; three-line tables',
        'sections':len(doc.sections),'tables':len(doc.tables),'equations':3,'references':len(refs),'figures':12,
        'official_venue_template':False,'main_results_source':'paper-evidence.json','completed_fits':468},ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'docx':str(a.output/name),'paragraphs':len(doc.paragraphs),'tables':len(doc.tables)},ensure_ascii=False))


if __name__=='__main__':main()
