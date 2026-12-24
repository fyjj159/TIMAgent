"""Run with the original v7 directory intact. Steps: draw, deck, pdf, embed, proof, verify."""
import os, sys, io, json, re, csv, hashlib, zipfile, shutil
from pathlib import Path
from copy import deepcopy
from collections import Counter
D = Path(__file__).resolve().parent
X = D.parent
F = X / 'figures_stage2'
SRC = D/'source_panels'
QA = D/'_qa'
PNG = D/'figures'
for folder in (SRC, QA, PNG):
    folder.mkdir(exist_ok=True)
if __name__ == '__main__':
    allowed = {k: os.environ[k] for k in ('SystemRoot','WINDIR','PATH','COMSPEC','PATHEXT','SYSTEMDRIVE','USERPROFILE','PROGRAMDATA','TEMP','TMP','LOCALAPPDATA','APPDATA') if k in os.environ}
    os.environ.clear()
    os.environ.update(allowed)
sys.dont_write_bytecode=True
sys.path.insert(0,str(F))
os.environ['MPLBACKEND']='Agg'
import fitz
from pptx import Presentation
from pptx.util import Pt
from pptx.dml.color import RGBColor
from PIL import Image, ImageDraw, ImageChops
from lxml import etree as ET
from hashlib import sha256
NAME='TIM_Agent_V3_Final_Editable_Figures'
deck_path=D/(NAME+'.pptx')
pdf_path=D/(NAME+'.pdf')
IDS=['1','2','3','4','5','6','7','8a','8b','8c','S1']
DOCS=sorted(X.glob('*20261218_终版.docx'))
assert len(DOCS)==2 and DOCS[0].name.startswith('TIM_')
def digest(p):
    return sha256(p.read_bytes()).hexdigest()
def rows(path):
    with path.open(encoding='utf-8-sig',newline='') as fp:
        return list(csv.DictReader(fp))
def draw():
    import generate_stage2_main_figures as g
    g.OUT=SRC
    for n in ['3','4','5','6','7','S2']:
        getattr(g,'build_fig'+n)()
    import render_stage2_cases_and_s1 as c
    c.OUT=SRC
    audit={(r['condition'],r['task']):r for r in rows(c.AUDIT_CSV)}
    panel={}
    for r in rows(c.POLL_SCORES):
        key=r['group'],r['task_id']
        panel.setdefault(key,{})[r['judge']]=[int(r[f'D{i}_sens']) for i in range(1,7)]+[int(r['total_sens'])]
    for case in c.CASES:
        c.render_case(case,audit,panel)
    shutil.copyfile(F/'case_excerpts_mapping.json',SRC/'case_excerpts_mapping.json')
    for file in SRC.glob('FigureS2*'):
        dst=file.with_name(file.name.replace('FigureS2','FigureS1'))
        if dst.suffix=='.json':
            dst.write_text(file.read_text(encoding='utf8').replace('Figure S2','Figure S1'),encoding='utf8')
            file.unlink()
        else:
            file.replace(dst)
    for file in SRC.glob('*.csv'):
        old=F/file.name.replace('FigureS1','FigureS2')
        if file.read_bytes()!=old.read_bytes():
            print('CSV compare',file.name,rows(file)==rows(old))
    checks=rows(SRC/'Figure5a.csv')
    assert all(sum(int(i) for i in list(r.values())[1:])==19 for r in checks)
    assert [sum(int(r[k])for r in checks) for k in list(checks[0])[1:]]==[37,5,30,4]
    for file in SRC.glob('*.csv'):
        assert rows(file)==rows(F/file.name.replace('FigureS1','FigureS2')),file
    print('Source sheets match',len(list(SRC.glob('*.csv'))))
def deck():
    import build_stage2_pptx as b
    p=Presentation(F/(NAME+'.pptx'))
    assert len(p.slides)==11
    # Preserve the native architecture and workflow. Convert the regenerated vector plots.
    tmp=Presentation()
    tmp.slide_width=p.slide_width
    tmp.slide_height=p.slide_height
    for i,n in enumerate(IDS[2:],2):
        path=SRC/f'Figure{n}.pdf'
        b.add_pdf(tmp,path,b.SLIDES[i][1])
        converted=tmp.slides[-1]
        sl=p.slides[i]
        for shape in list(sl.shapes):
            shape._element.getparent().remove(shape._element)
        sl.name=b.SLIDES[i][1]
        for shape in converted.shapes:
            sl.shapes._spTree.insert_element_before(deepcopy(shape._element),'p:extLst')
        if n.startswith('8'):
            case_text(sl,path,p.slide_width.pt,p.slide_height.pt)
    p.save(deck_path)
    print([(s.name,len(s.shapes))for s in p.slides])
def case_text(sl,path,W,H):
    # A line of coloured prose needs a single text frame to retain spaces across runs.
    with fitz.open(path) as doc:
        pg=doc[0]
        dx,dy=(W-pg.rect.width)/2,(H-pg.rect.height)/2
        frames=iter(s for s in sl.shapes if s.has_text_frame and s.text.strip())
        for block in pg.get_text('dict')['blocks']:
            for line in block.get('lines',[]):
                spans=[s for s in line['spans'] if s['text'].strip()]
                if not spans:continue
                boxes=[next(frames)for _ in spans]
                assert all(b.text==s['text'] for b,s in zip(boxes,spans))
                if not (226 < spans[0]['origin'][1]<pg.rect.height-75 and 90<spans[0]['origin'][0]):continue
                if line['bbox'][2]-line['bbox'][0]>142:continue
                box=boxes[0]
                for other in boxes[1:]:
                    other._element.getparent().remove(other._element)
                box.width=Pt(135)
                par=box.text_frame.paragraphs[0]
                par.clear()
                for s in spans:
                    run=par.add_run()
                    run.text=s['text']
                    run.font.name='Arial'
                    run.font.bold='Bold' in s['font']
                    run.font.size=Pt(7.18)
                    rgb=s['color']
                    run.font.color.rgb=RGBColor(rgb>>16,(rgb>>8)&255,rgb&255)
        assert next(frames,None) is None

def office(proof=False):
    import win32com.client as wc
    if not proof:
        ppt=wc.Dispatch('PowerPoint.Application')
        pres=ppt.Presentations.Open(str(deck_path),True,False,False)
        try:
            assert pres.Slides.Count==len(IDS)
            pres.SaveAs(str(pdf_path),32)
        finally:
            pres.Close()
        return
    app=wc.DispatchEx('Word.Application')
    app.Visible=False
    app.DisplayAlerts=0
    try:
        for idx,doc in enumerate(DOCS):
            for mode,folder in [('old',X),('new',D)]:
                dest=QA/f'{mode}{idx}.pdf'
                if mode=='old' and dest.exists(): continue
                w=app.Documents.Open(str(folder/doc.name),ReadOnly=True,AddToRecentFiles=False,Visible=False)
                try:
                    print(doc.name,mode,w.InlineShapes.Count,w.OMaths.Count,w.Tables.Count)
                    w.ExportAsFixedFormat(str(dest),17,OpenAfterExport=False)
                finally:
                    w.Close(False)
    finally:
        app.Quit(False)

def slots(z):
    root=ET.fromstring(z.read('word/document.xml'))
    rel={v.get('Id'):v.get('Target') for v in ET.fromstring(z.read('word/_rels/document.xml.rels'))}
    for el in root.findall('.//{*}inline'):
        bl=el.find('.//{*}blip')
        ext=el.find('{*}extent')
        rid=bl.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed')
        yield 'word/'+rel[rid],tuple(round(int(ext.get(k))*600/914400) for k in ('cx','cy'))

def crop(page):
    pix=page.get_pixmap(matrix=fitz.Matrix(5,5),colorspace=fitz.csGRAY,alpha=False)
    im=Image.frombytes('L',(pix.width,pix.height),pix.samples)
    box=im.crop((6,6,im.width-6,im.height-6)).point(lambda x:255 if x<248 else 0).getbbox()
    return fitz.Rect(*[(p+6)/5 for p in box])

def embed():
    proof=fitz.open(pdf_path)
    assert len(proof)==11
    pos=0
    for doc in DOCS:
        with zipfile.ZipFile(doc) as z:
            pictures=list(slots(z))
            assert len(pictures)==(10 if pos==0 else 1)
            updates={}
            for target,(w,h) in pictures:
                n=IDS[pos]
                pg=proof[pos]
                assert not pg.get_images() and pg.get_text().strip()
                box=crop(pg)
                pw,ph=w*.12,h*.12
                scale=min((pw-6)/box.width,(ph-4)/box.height)
                cx,cy=(box.x0+box.x1)/2,(box.y0+box.y1)/2
                frame=fitz.Rect(cx-pw/scale/2,cy-ph/scale/2,cx+pw/scale/2,cy+ph/scale/2)
                src=pg.rect & frame
                dst=fitz.Rect(*[(v-[frame.x0,frame.y0][i%2])*scale for i,v in enumerate(src)])
                with fitz.open() as single:
                    page=single.new_page(width=pw,height=ph)
                    page.show_pdf_page(dst,proof,pos,clip=src)
                    pdf=PNG/f'Figure{n}.pdf'
                    if pdf.exists():pdf.unlink()
                    single.save(pdf,garbage=4,deflate=True)
                    img=page.get_pixmap(dpi=600,alpha=False)
                    assert abs(img.width-w)<=1 and abs(img.height-h)<=1
                    png=PNG/f'Figure{n}.png'
                    img.save(png)
                    updates[target]=png.read_bytes()
                    print(n,img.width,img.height)
                pos+=1
            dest=D/doc.name
            with zipfile.ZipFile(dest,'w') as out:
                for info in z.infolist():
                    data=z.read(info)
                    out.writestr(deepcopy(info),updates.get(info.filename,data))
    assert pos==11

def verify():
    results={}
    pos=0
    for doc in DOCS:
        with zipfile.ZipFile(doc) as z, zipfile.ZipFile(D/doc.name) as out:
            assert z.namelist()==out.namelist() and not out.testzip()
            replaced={n for n in z.namelist() if z.read(n)!=out.read(n)}
            assert replaced=={name for name,_ in slots(z)}
            for name,(w,h) in slots(out):
                path=PNG/f'Figure{IDS[pos]}.png'
                assert out.read(name)==path.read_bytes()
                im=Image.open(path)
                assert all(abs(v-600)<.1 for v in im.info['dpi'])
                assert abs(im.width-w)<=1 and abs(im.height-h)<=1
                pos+=1
        results[doc.name]={'updated_images':len(replaced),'all_nonimage_parts_identical':True}
    assert pos==11
    ppt=Presentation(deck_path)
    assert len(ppt.slides)==11
    results['native_shapes']=[len(sl.shapes) for sl in ppt.slides]
    for sl in ppt.slides:
        assert not sl._element.xpath('.//p:pic') and len(sl._element.xpath('.//a:t'))>10
    with fitz.open(pdf_path) as pdf,fitz.open(F/(NAME+'.pdf')) as before:
        assert len(pdf)==len(before)==11
        for i,pg in enumerate(pdf):
            assert not pg.get_images() and pg.get_drawings()
            assert ''.join(pg.get_text().split())==''.join(before[i].get_text().split()),i
        assert 'Ablation' in pdf[3].get_text()
        assert all(t in pdf[4].get_text() for t in ['FAIL → PASS (37)','UNKNOWN → PASS (5)','PASS → PASS (30)','Remaining FAIL/UNR (4)','69.6%'])
    for i in range(2):
        with fitz.open(QA/f'old{i}.pdf') as old,fitz.open(QA/f'new{i}.pdf') as new:
            assert len(old)==len(new)
            results[DOCS[i].name]['pages']=len(new)
            for a,b in zip(old,new):
                assert ''.join(a.get_text().split())==''.join(b.get_text().split()),(i,a.number)
                assert [tuple(v['bbox'])for v in a.get_image_info()]==[tuple(v['bbox'])for v in b.get_image_info()], (i,a.number)
    results['dpi']=600
    results['panel_data_tables']=len(list(SRC.glob('*.csv')))
    results['source_sha256']={p.name:digest(p)for p in [*DOCS,F/(NAME+'.pptx'),F/(NAME+'.pdf'),*F.glob('*.py'),X/'v3_paper_master_stats.json']}
    print(results)
    (D/'QA.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf8')
    m=D/'SHA256.json'
    files={p.relative_to(D).as_posix():{'bytes':p.stat().st_size,'sha256':digest(p)} for p in sorted(D.rglob('*')) if p.is_file() and p!=m and QA not in p.parents}
    m.write_text(json.dumps(files,ensure_ascii=False,indent=2),encoding='utf8')
    assert all(digest(D/k)==v['sha256'] for k,v in files.items())

if __name__=='__main__':
    for cmd in sys.argv[1:]:
        {'draw':draw,'deck':deck,'pdf':office,'embed':embed,'proof':lambda:office(True),'verify':verify}[cmd]()
