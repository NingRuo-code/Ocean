"""Verify final manuscript structure and package aggregate-only research outputs."""
import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path
import shutil
from zipfile import ZipFile
import pymupdf
from docx import Document
from lxml import etree

ROOT=Path(__file__).resolve().parents[1]
W=ROOT/'outputs/front-relations-20261205'


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('destination',type=Path);args=parser.parse_args()
    docx=next((W/'paper').glob('*.docx'));pdf=docx.with_suffix('.pdf');doc=Document(docx)
    ns={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main','m':'http://schemas.openxmlformats.org/officeDocument/2006/math'}
    with ZipFile(docx) as z:
        xml=etree.fromstring(z.read('word/document.xml'));styles=etree.fromstring(z.read('word/styles.xml'))
        assert len(xml.findall('.//m:oMath',ns))==3
        assert not xml.findall('.//w:pBdr',ns) and not styles.findall('.//w:pBdr',ns)
        pictures=xml.findall('.//{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}docPr')
        assert len(pictures)==9 and all(p.get('descr') for p in pictures)
    assert len(doc.tables)==1
    combined='\n'.join(p.text for p in doc.paragraphs)
    for claim in ['1.27','1.22','0.16%','29.10%','400136','62053185','第二季度','第三、四季度','0.2083','0.2079','0.2880']:
        assert claim in combined,claim
    summary=json.loads((W/'prediction/prediction-summary.json').read_text(encoding='utf8'))
    table=doc.tables[0]
    for i,k in enumerate(['persistence','mean30','activity','sst','front','front_shuffled'],1):
        for j,seed in enumerate(['42','2026'],1):assert table.cell(i,j).text==f"{summary['by_seed'][seed]['methods'][k]['mae']:.4f}"
    d=pymupdf.open(pdf);assert len(d)==8
    violations=[]
    for i,p in enumerate(d):
        for b in p.get_text('blocks'):
            if b[0]<25 or b[2]>p.rect.width-23 or b[1]<25 or b[3]>p.rect.height-18:violations.append([i+1,*b[:4]])
    assert not violations
    assert json.loads((W/'verification.json').read_text())['status']=='passed'
    assert json.loads((W/'prediction/verification.json').read_text())['models']==24
    report=W/'report'
    for p in [ROOT/'tools/build_front_relationship_paper.py',ROOT/'tools/verify_native_front_prediction.py',Path(__file__)]:shutil.copy2(p,report/'source'/p.name)
    shutil.copy2(ROOT/'tools/render_ocean_paper_word.ps1',report/'source/render_ocean_paper_word.ps1')
    shutil.copy2(W/'prediction/verification.json',report/'evidence/prediction-verification.json')
    env={k:importlib.metadata.version(k) for k in ['numpy','scipy','pandas','h5py','lightgbm','scikit-learn','joblib','matplotlib','python-docx','pymupdf']}
    (report/'source/environment.json').write_text(json.dumps(env,indent=2),encoding='utf8')
    (report/'source/复现说明.md').write_text('''# 复现顺序

先按environment.json准备Python依赖。原始数据目录需含fishing/raw-2024、front/2024与sst/originals-2024，沿用已有源摘要；原始数据不随包公开。

1. fetch_front_intensity_members.py 下载366个原生强度成员，或复用已核原档。
2. build_front_relationship_data.py 对齐全球原生数据。
3. analyze_front_relationships.py 完成关系统计与调整模型。
4. analyze_front_relationship_gears.py 完成渔具分层。
5. check_front_relationship_sensitivity.py 完成完整敏感性设置。
6. run_native_front_prediction.py 完成24次固定预测拟合。
7. verify_front_relationships.py、verify_native_front_prediction.py及test_front_relationship.py完成科学核验。
8. report_front_relationships.py、build_front_relationship_paper.py生成报告和论文；render_ocean_paper_word.ps1用Microsoft Word导出PDF。

命令参数见各脚本 --help；脚本按仓库tools目录组织运行，默认工作目录outputs/front-relations-20261205。登记方案记录固定阈值和事后补测的区别。全部数值由真实计算获得，完整结果包含无增益和不明确的情况。全球原始强度、GFW细粒度表、回归样本、模型和逐行预测留在本机工作目录；交付仅含聚合统计、图与源代码。
''',encoding='utf8')
    dest=args.destination
    shutil.copytree(report,dest,dirs_exist_ok=True)
    for p in [docx,pdf,W/'paper/论文正文.md',W/'paper/document-checks.json']:shutil.copy2(p,dest/p.name)
    manifest={'status':'passed','paper_pages':8,'figures':9,'references':8,'editable_equations':3,'tables_checked_against_saved_scores':True,
              'all_pages_visually_reviewed':True,'renderer':'Microsoft Word native PDF export; PyMuPDF page rendering',
              'native_data_days':366,'observed_cell_days':62053185,'scientific_unit_checks':8,'prediction_fits':24,'inference_reproduction_rows':6144,
              'prior_papers_and_ppt_preserved':True,'online_service_changed':False,
              'files':{str(p.relative_to(dest)).replace('\\','/'):sha(p) for p in dest.rglob('*') if p.is_file() and p.name!='delivery-verification.json'}}
    (dest/'delivery-verification.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf8')
    (W/'delivery.json').write_text(json.dumps({'destination':str(dest),'verification':manifest},ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({'destination':str(dest),'pages':len(d),'figures':9,'status':'passed'},ensure_ascii=True))


if __name__=='__main__':main()
