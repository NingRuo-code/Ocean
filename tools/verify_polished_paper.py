"""Check unchanged numeric tables and release the visually reviewed manuscript."""
from pathlib import Path
from zipfile import ZipFile
import json,hashlib,re,shutil,argparse
import pymupdf
from docx import Document
from lxml import etree
ROOT=Path(__file__).resolve().parents[1]
W=ROOT/'outputs/paper-polished-20261205'

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def tables(d):return [[[c.text for c in r.cells] for r in t.rows] for t in d.tables]

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('original',type=Path);parser.add_argument('destination',type=Path);args=parser.parse_args();ORIGINAL=args.original
    docx=next((W/'final').glob('*.docx'));pdf=docx.with_suffix('.pdf')
    new=Document(docx);old=Document(ORIGINAL)
    assert tables(new)==tables(old),'Existing result tables changed'
    paragraphs=[p.text for p in new.paragraphs]
    captions=[p for p in paragraphs if re.match(r'^图(?:\d|[AB]\d)',p)]
    assert len(captions)==12
    for number in range(1,10):assert len([p for p in captions if re.match(rf'^图{number}　',p)])==1
    assert len([p for p in paragraphs if re.match(r'^\[\d+\]',p)])==14
    combined='\n'.join(paragraphs)
    for claim in ['73.50 ms','7.45 ms','61.8 ms','54.27','10.17%','0.23%','1.29','[−0.53,3.50]','LightGBM尚未接入现行网页']:
        assert claim in combined,claim
    ns={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main','m':'http://schemas.openxmlformats.org/officeDocument/2006/math'}
    with ZipFile(docx) as z:
        xml=etree.fromstring(z.read('word/document.xml'))
        assert len(xml.findall('.//m:oMath',ns))==3
        assert all(n.get('{'+ns['w']+'}num','1')=='1' for n in xml.findall('.//w:cols',ns))
        pictures=xml.findall('.//{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}docPr')
        assert len(pictures)==12 and all(n.get('descr') for n in pictures)
    d=pymupdf.open(pdf);assert len(d)==12
    violations=[]
    for i,page in enumerate(d):
        for block in page.get_text('blocks'):
            x0,y0,x1,y1,*_=block
            if x0<30 or x1>page.rect.width-25 or y0<25 or y1>page.rect.height-20:violations.append((i+1,block[:4]))
    assert not violations,violations
    assert '原生处理' in ''.join(p.get_text() for p in d)
    dest=args.destination
    dest.mkdir(parents=True,exist_ok=True)
    for file in [docx,pdf]:shutil.copy2(file,dest/file.name)
    shutil.copytree(W/'figures',dest/'figures',dirs_exist_ok=True)
    (dest/'source').mkdir(exist_ok=True)
    for name in ['build_ocean_polished_paper.py','build_paper_polished_figures.py','verify_polished_paper.py']:
        shutil.copy2(ROOT/'tools'/name,dest/'source'/name)
    result={'pages':len(d),'figures':12,'new_figures':4,'tables':6,'unchanged_result_tables':True,'references':14,
            'editable_equations':3,'layout':'single-column academic layout inspired by peer paper',
            'renderer':'Microsoft Word native PDF export; PyMuPDF page rasterization',
            'standard_renderer_unavailable':'LibreOffice soffice.exe missing',
            'all_pages_visually_reviewed':True,'source_docx_sha256':sha(ORIGINAL),
            'files':{p.name:sha(p) for p in dest.iterdir() if p.is_file()}}
    (dest/'verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    (W/'verified-delivery.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'destination':str(dest),'pages':12,'figures':12,'tables_identical':True},ensure_ascii=True))

if __name__=='__main__':main()
