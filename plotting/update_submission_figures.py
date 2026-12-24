"""Run from the original v7 workspace: python -B update.py deck pdf export word proof check"""
import os,sys,io,zipfile,hashlib,json,re
from pathlib import Path
from copy import deepcopy
from collections import defaultdict,Counter
if __name__=='__main__':
    allowed={k:os.environ[k] for k in ('SystemRoot','WINDIR','PATH','COMSPEC','PATHEXT','SYSTEMDRIVE','USERPROFILE','PROGRAMDATA','TEMP','TMP','LOCALAPPDATA','APPDATA') if k in os.environ}
    os.environ.clear()
    os.environ.update(allowed)
from pptx import Presentation
from pptx.util import Pt
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR, MSO_AUTO_SIZE
from pptx.dml.color import RGBColor
from PIL import Image,ImageFont,ImageDraw
from lxml import etree as ET
import fitz
D=Path(__file__).resolve().parent
X=D.parent
O=X/'publication_600dpi'
Q=D/'_proof'
F=D/'figures'
for p in (F,Q): p.mkdir(exist_ok=True)
ST='TIM_Agent_V3_Final_Editable_Figures'
PPT=D/'TIM_Agent_Submission.pptx'
PDF=PPT.with_suffix('.pdf')
OLD=[X/'TIM_Agent_中文论文_导师审阅版_20261218.docx',O/'补充材料_导师审阅版_20261218_终版.docx']
NEW=[D/'TIM_Agent_中文论文_投稿图件版.docx',D/'补充材料_投稿图件版.docx']
IDS=['1','2','3','4','5','6','7','8','9','S1']
PREV=['1','3','4','5','6','7','8a','8b','8c','S1']
rgb=RGBColor.from_string
def deselect(s):
    s._element.getparent().remove(s._element)
def text(sl,n,x,y,w,string,sz,col='20333B',bold=False,center=False):
    s=sl.shapes.add_textbox(Pt(x),Pt(y),Pt(w),Pt(sz*1.32))
    s.name=n
    fr=s.text_frame
    fr.word_wrap=False
    fr.auto_size=MSO_AUTO_SIZE.NONE
    fr.margin_left=fr.margin_right=fr.margin_top=fr.margin_bottom=0
    fr.vertical_anchor=MSO_ANCHOR.TOP
    p=fr.paragraphs[0]
    p.alignment=PP_ALIGN.CENTER if center else PP_ALIGN.LEFT
    p.space_after=p.space_before=0
    r=p.add_run(); r.text=string
    r.font.name='Arial'; r.font.bold=bold; r.font.size=Pt(sz);r.font.color.rgb=rgb(col)
    return s
def rect(sl,n,x,y,w,h,fill=None,line=None):
    s=sl.shapes.add_shape(MSO_SHAPE.RECTANGLE,Pt(x),Pt(y),Pt(w),Pt(h))
    s.name=n
    if fill:
        s.fill.solid();s.fill.fore_color.rgb=rgb(fill)
    else:s.fill.background()
    if line:
        s.line.color.rgb=rgb(line);s.line.width=Pt(.56)
    else:s.line.fill.background()
    s.shadow.inherit=False
    return s
def norm(s):return ''.join(s.split())
def read(sl):return {s.shape_id:s for s in sl.shapes}
def merge(p):
    a,b=p.slides[0],p.slides[1]
    g=a.shapes.add_group_shape(list(a.shapes))
    h=b.shapes.add_group_shape(list(b.shapes))
    for n in h._element.xpath('.//p:cNvPr'):
        n.set('id',str(int(n.get('id'))+500))
    a.shapes._spTree.insert_element_before(h._element,'p:extLst')
    for grp,label in [(g,'A'),(h,'B')]:
        grp.name='Panel '+label
        grp.height=round(grp.height*Pt(508)/grp.width)
        grp.width=Pt(508)
        grp.left=Pt(30)
    g.top=Pt((p.slide_height.pt-g.height.pt-h.height.pt-12)/2)
    h.top=g.top+g.height+Pt(12)
    for grp,label in [(g,'A'),(h,'B')]:
        text(a,'Panel label '+label,14,grp.top.pt-1.5,12,label,10.7,'20383A',True)
    idx=p.slides._sldIdLst[1]; p.part.drop_rel(idx.rId);p.slides._sldIdLst.remove(idx)
    a.name='Figure 1 | Architecture and workflow'
def headers(sl,num):
    values={3:([387,388,404,405],184.1,[(30,48,218),(283,297,231)]),
            4:([99,100,127,128],155.0,[(47,63,195),(274,291,210)]),
            5:([138,139,162,163],149.8,[(49,63,206),(283,298,205)])}
    ids,y,dims=values[num]
    shapes=read(sl)
    for k,(x,tx,w) in enumerate(dims):
        for j in [0,1]:
            s=shapes[ids[2*k+j]]
            s.left=Pt(tx if j else x)
            s.width=Pt(w if j else 10)
            scale={3:1,4:0.935,5:0.908}[num]
            s.top=Pt(y if j else y-1.95*scale)
            par=s.text_frame.paragraphs[0]
            par.alignment=PP_ALIGN.CENTER if j else PP_ALIGN.LEFT
            for r in par.runs:
                r.text=r.text.strip()
                r.font.name='Arial'; r.font.size=Pt((8.55 if j else 10.5)*scale);r.font.bold=True
    if num==4:
        shapes[126].top=Pt(168)
# Dimension colours are independent of the original verdict inks.
TINT=['E3EDF4','EDE7F3','F6E9DC','E2ECE5']
MID=['7497B1','9C86B1','C3946B','7C9F88']
INK=['315F7F','715286','8C542B','3B684E']
def wrap_runs(words,w,size):
    fonts=[ImageFont.truetype('C:/Windows/Fonts/'+n,round(size*20)) for n in ['arial.ttf','arialbd.ttf']]
    lines=[];ln=[];length=0
    for token,b in words:
        wid=fonts[int(b)].getlength(token)/20
        if length+wid>w and ln:
            lines.append(ln);ln=[];length=0
        ln.append((token,b));length+=wid+fonts[int(b)].getlength(' ')/20
    if ln:lines.append(ln)
    return lines
def task_blocks(sheet,first,last):
    left=' '.join(sheet[i].text for i in range(first,last) if sheet[i].left.pt<200)
    right=' '.join(sheet[i].text for i in range(first,last) if sheet[i].left.pt>=200)
    b=left.index('Pre-calendering' if 'Pre-calendering' in left else 'Krieger–Dougherty')
    c=right.index('Enforce the')
    return [left[:b].strip(),left[b:].strip(),right[:c].strip(),right[c:].strip()]
def emphasis(s,k):
    pats=[r'\d+–\d+ (?:vol%|wt%)|\d+ g |[A-Z]:[A-Z] = \d+:\d+',
          r'φ < φ_m = \d\.\d+|η_r ≤ \d+|\[η\] = 2.5',
          r'≤ \d+ (?:μm|mm²·K/W)|900 μm|243.24 mm²·K/W|\d\.\d W/\(m·K\)',
          r'\d-step|≤ \d+ °C']
    hits=list(re.finditer(pats[k],s))
    # Keep quantities with units and prevent a dangling comparison operator.
    group=r"(?:φ < φ_m = [\d.]+|η_r ≤ \d+|\[η\] = 2.5\.|A:B = 2:1|(?:[≤<>] )?\(?\d+(?:[.–]\d+)* (?:g/cm³|vol%|wt%|mm²·K/W|W/\(m·K\)|Pa·s|°C|μm|mm|g|s|N)\S*|\S+)"
    return [(m.group(),any(r.start()<m.end() and m.start()<r.end()for r in hits))for m in re.finditer(group,s)]
def task(sl,parts,y):
    size=7.10
    lines=[wrap_runs(emphasis(s,k),210,size)for k,s in enumerate(parts)]
    print('Task lines',list(map(len,lines)))
    step=8.7
    top=y+17.7
    split=top+max(6,len(lines[0]),len(lines[2]))*step+4.6
    bottom=split+max(4,len(lines[1]),len(lines[3]))*step+5
    if bottom>547:
        split=top+max(len(lines[0]),len(lines[2]))*step+2.4
        bottom=split+max(len(lines[1]),len(lines[3]))*step+4
    assert bottom<551,bottom
    rect(sl,'Task frame',32.6,y,487.6,bottom-y,None,'8FA6AF')
    rect(sl,'Task heading band',32.9,y+.3,487,13.9,'EFF4F5')
    text(sl,'Task title',38.5,y+1.8,87,'Engineering task',8.5,'1D292E',True)
    text(sl,'Task subtitle',125,y+3.2,260,'Summary of task specification in English',6.85,'49616C')
    rect(sl,'Task divider',276.2,top-.3,.4,bottom-top-4,'C4D3D8')
    for k,ls in enumerate(lines):
        a=top if k%2==0 else split
        xx=38.4 if k<2 else 282.1
        rect(sl,'Dimension H'+str(k+1),xx,a+.1,14.3,8.9,TINT[k])
        text(sl,'Task cue',xx,a+.22,14.3,'H'+str(k+1),6.8,INK[k],True,True)
        for j,line in enumerate(ls):
            sh=text(sl,'Task H'+str(k+1)+' line '+str(j+1),xx+17.1,a+j*step,215,'',size)
            par=sh.text_frame.paragraphs[0];par.clear()
            for it,(v,highlight) in enumerate(line):
                if it and line[it-1][1]==highlight:
                    r.text+=' '+v
                else:
                    r=par.add_run();r.text=(' ' if it else '')+v
                    r.font.name='Arial';r.font.size=Pt(size);r.font.bold=highlight
                    r.font.color.rgb=rgb(INK[k] if highlight else '203038')
    return bottom

def case(sl,num):
    ss=read(sl)
    first=next(i for i in ss if ss[i].has_text_frame and ss[i].text=='Engineering task')
    last=max(ss)
    parts=task_blocks(ss,first+2,last)
    for i in range(first,last): deselect(ss[i])
    deselect(ss[137]); ss[138].left=Pt(32.6)
    ss[138].text_frame.paragraphs[0].runs[0].text=ss[138].text.lstrip()
    # Keep the full text of every original line, combining only fragments of a single line.
    rows=defaultdict(list)
    for i,s in ss.items():
        if 196<i<first and s.left.pt>100 and s.has_text_frame and s.text:
            col=sum(s.left.pt>v for v in (248,386))
            rows[col,round(s.top.pt,1)].append(s)
    for seq in rows.values():
        a=seq[0]; para=a.text_frame.paragraphs[0]
        for other in seq[1:]:
            for run in other.text_frame.paragraphs[0].runs:
                para._p.append(deepcopy(run._r))
            deselect(other)
        a.width=Pt(134)
        for r in para.runs:
            r.font.name='Arial';r.font.size=Pt(7.18)
    offset=415-ss[28].top.pt
    for i,s in ss.items():
        if i<first:s.top+=Pt(offset)
    for k in range(4):
        top=ss[2+k].top.pt
        rect(sl,'Check background H'+str(k+1),32.6,top,114,9.2,TINT[k])
        rect(sl,'Check rail H'+str(k+1),32.6,top,2.1,9.2,MID[k])
        label=ss[142+k]
        label.left=Pt(37.1)
        label.top=Pt(top+.03)
        for r in label.text_frame.paragraphs[0].runs:
            r.font.color.rgb=rgb(INK[k]);r.font.name='Arial';r.font.bold=True;r.font.size=Pt(7.15)
        label._element.getparent().remove(label._element)
        sl.shapes._spTree.insert_element_before(label._element,'p:extLst')
        start,stop=ss[23+k].top.pt,ss[24+k].top.pt
        rect(sl,'Answer side bar H'+str(k+1),32.6,start+.32,2.1,stop-start-.63,MID[k])
        labels=[s for i,s in ss.items() if 196<=i<first and s.left.pt<100 and start<s.top.pt<stop]
        for s in labels:
            s.left=Pt(37.1)
            for r in s.text_frame.paragraphs[0].runs:
                r.font.name='Arial';r.font.color.rgb=rgb(INK[k]);r.font.size=Pt(7.4)
        yy=start+len(labels)*8.25+3.2
        rect(sl,'Excerpt label tint',37.1,yy,14.3,8.8,TINT[k])
        text(sl,'Answer cue',37.1,yy+.12,14.3,'H'+str(k+1),6.8,INK[k],True,True)
    bottom=task(sl,parts,420)
    ss[162].left-=Pt(4)
    foot=ss[last];foot.top=Pt(bottom+3)
    foot.width=Pt(487.6)
    for r in foot.text_frame.paragraphs[0].runs:
        r.font.name='Arial';r.font.size=Pt(6.45)
    print(num,ss[138].top.pt,bottom)
def deck():
    ppt=Presentation(O/(ST+'.pptx'))
    merge(ppt)
    for i,s in enumerate(ppt.slides):
        if 2<=i<=4: headers(s,i+1)
        if 6<=i<=8: case(s,i+1)
        if i:
            before=s.name.split(' |')[0]
            for obj in s.shapes:
                if obj.name.startswith(before+' |'):obj.name='Figure '+IDS[i]+obj.name[len(before):]
            s.name='Figure '+IDS[i]+' | '+s.name.split(' | ')[1]
        sn=s._element.xpath('.//p:cNvPr')
        assert len(set(a.get('id') for a in sn))==len(sn)
    ppt.save(PPT)
def office(proof=False):
    import win32com.client as wc
    if not proof:
        ppt=wc.Dispatch('PowerPoint.Application')
        pres=ppt.Presentations.Open(str(PPT),True,False,False)
        try:
            assert pres.Slides.Count==10
            pres.SaveAs(str(PDF),32)
        finally:pres.Close()
        return
    app=wc.DispatchEx('Word.Application')
    app.Visible=False;app.DisplayAlerts=0
    try:
        for j,docs in enumerate([OLD,NEW]):
            for i,p in enumerate(docs):
                dest=Q/('doc%d%d.pdf'%(j,i))
                if j==0 and dest.exists():continue
                w=app.Documents.Open(str(p),ReadOnly=True,AddToRecentFiles=False,Visible=False,ConfirmConversions=False)
                try:
                    w.Repaginate()
                    print(p.name,w.ComputeStatistics(2),w.InlineShapes.Count,w.OMaths.Count)
                    w.ExportAsFixedFormat(str(dest),17,OpenAfterExport=False)
                finally:w.Close(False)
    finally:app.Quit(False)
def export():
    doc=fitz.open(PDF)
    for i,p in enumerate(doc):
        assert not p.get_images()
        pix=p.get_pixmap(matrix=fitz.Matrix(5,5),colorspace=fitz.csGRAY)
        im=Image.frombytes('L',(pix.width,pix.height),pix.samples)
        box=fitz.Rect(*[v/5 for v in im.point(lambda t:255 if t<249 else 0).getbbox()])
        assert p.rect.contains(box) and min(box.x0,box.y0,p.rect.width-box.x1,p.rect.height-box.y1)>3
        wd=4134*.12
        ht=round((box.height*(wd-6)/box.width+5)/.12)*.12
        if i in (2,3,4):
            # Equal physical heading size after trimming the three different chart widths.
            tt=[s for b in p.get_text('dict')['blocks'] for l in b.get('lines',[]) for s in l['spans']
                if s['text'].strip().startswith(('Component Ablation','State Transitions','Six-Dimension'))]
            assert len(tt)==1
            scale=8.50/tt[0]['size']
            ht=round((box.height*scale+5)/.12)*.12
        if i in [1,5,9]:
            orig=O/'figures'/('Figure'+PREV[i])
            for suf in ['.pdf','.png']:
                (F/('Figure'+IDS[i]+suf)).write_bytes(orig.with_suffix(suf).read_bytes())
        else:
            with fitz.open() as one:
                a=one.new_page(width=wd,height=ht)
                src=box+(-2.4,-2,2.4,2)
                if i in (2,3,4):
                    dx=(wd/scale-box.width)/2;dy=(ht/scale-box.height)/2
                    assert min(dx,dy)>1.9
                    src=box+(-dx,-dy,dx,dy)
                a.show_pdf_page(a.rect,doc,i,clip=src)
                one.save(F/f'Figure{IDS[i]}.pdf',garbage=4,deflate=True)
                px=a.get_pixmap(dpi=600,alpha=False)
                px.save(F/f'Figure{IDS[i]}.png')
        with fitz.open(F/f'Figure{IDS[i]}.pdf') as pdf:
            pdf[0].get_pixmap(matrix=fitz.Matrix(2.3,2.3)).save(Q/f'new{IDS[i]}.png')
            print(IDS[i],box,round(pdf[0].rect.height*25.4/72,1))

W='{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
R='{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
def xml(root):return ET.tostring(root,encoding='utf-8',xml_declaration=True,standalone=True)
def line(p):return ''.join(n.text or '' for n in p.iter('{*}t'))
def body(z):return ET.fromstring(z.read('word/document.xml')).find(W+'body')
def pic(p):return p.find('.//{*}blip')
def num(m):
    v=m[1]
    return {'1':'1A','2':'1B','2a':'1B 中的 a','2b':'1B 中的 b','8a–c':'7–9','8a':'7','8b':'8','8c':'9'}.get(v,str(int(v[0])-1)+v[1:])
ref=re.compile(r'(?<=图 )(\d+(?:a–c|[a-d])?)')
def relabel(p):
    s=line(p)
    ns=list(p.iter('{*}t'))
    loc=[(n,j)for n in ns for j in range(len(n.text or ''))]
    for m in reversed(list(ref.finditer(s))):
        run,i=loc[m.start()]
        for r,j in reversed(loc[m.start():m.end()]):
            assert r.tag==W+'t'
            r.text=r.text[:j]+r.text[j+1:]
        run.text=run.text[:i]+num(m)+run.text[i:]
    assert line(p)==ref.sub(num,s)
def joint_caption(a,b):
    # Retain each native Word equation and its original math runs.
    na=list(a.iter(W+'t'));nb=list(b.iter(W+'t'))
    assert len(na)==7 and len(nb)==7,(len(na),len(nb))
    na[1].text=' 1　TIM Agent 总体架构与方案生成流程。（A）'
    na[2].text=na[2].text.replace('总体架构。','')
    na[-1].text=na[-1].text.split('缩写')[0]
    nb[2].text='（B）'+nb[2].text
    for el in list(b)[3:]: a.append(el)
    assert line(a).count('缩写')==1 and '（B）方案生成' in line(a)
def word():
    for j,pth in enumerate(OLD):
        with zipfile.ZipFile(pth) as z:
            root=ET.fromstring(z.read('word/document.xml'))
            b=root.find(W+'body')
            ps=list(b)
            rel=ET.fromstring(z.read('word/_rels/document.xml.rels'))
            mapping={a.get('Id'):a for a in rel}
            replace={};drop=set()
            if j==0:
                assert '图 1　' in line(ps[23]) and '图 2　' in line(ps[26])
                joint_caption(ps[23],ps[26])
                obsolete=mapping[pic(ps[25]).get(R+'embed')]
                drop.add('word/'+obsolete.get('Target')); rel.remove(obsolete)
                for k in (25,26):b.remove(ps[k])
                ps[22].addprevious(ps[24])
                for i,p in enumerate(ps):
                    if i not in (23,26) and ref.search(line(p)):relabel(p)
                replace['word/_rels/document.xml.rels']=xml(rel)
            for i,p in enumerate(a for a in b if pic(a) is not None):
                key=IDS[i] if j==0 else 'S1'
                name='word/'+mapping[pic(p).get(R+'embed')].get('Target')
                path=F/f'Figure{key}.png'
                replace[name]=path.read_bytes()
                if j:continue
                im=Image.open(path)
                p.find('.//{*}docPr').set('descr','fig'+key)
                size=p.find('.//{*}inline/{*}extent')
                for t in (size,p.find('.//{*}xfrm/{*}ext')):
                    if key in ('7','8','9'): t.set('cx',str(160*36000))
                    t.set('cy',str(round(int(t.get('cx'))*im.height/im.width)))
            if not j:replace['word/document.xml']=xml(root)
            assert len(replace)==(11 if j==0 else 1)
            with zipfile.ZipFile(NEW[j],'w')as out:
                for ent in z.infolist():
                    if ent.filename in drop: continue
                    out.writestr(deepcopy(ent),replace.get(ent.filename,z.read(ent)))
            print(NEW[j].name,NEW[j].stat().st_size)

def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def compare():
    report=fitz.open()
    labels=['Architecture and workflow','Main comparison','Ablation','Feedback revision','External ratings','Verification and external ratings','Non-curing thermal grease','Two-part thermal silicone','Pre-cured thermal pad','Rheology']
    for i,k in enumerate(IDS):
        page=report.new_page(width=1136,height=656)
        page.insert_text((22,26),labels[i],fontname='hebo',fontsize=15,color=(.1,.22,.25))
        page.draw_line((568,44),(568,635),color=(.79,.84,.86),width=.55)
        for j in (0,1):
            x=22+565*j
            st='After   /   Figure '+k if j else ('Before   /   Figures 1 and 2' if not i else 'Before   /   Figure '+PREV[i])
            page.insert_text((x,53),st,fontsize=10,fontname='hebo',color=(.12,.4,.42) if j else (.32,.39,.44))
            page.draw_line((x,63),(x+525,63),color=(.79,.84,.86),width=.55)
            if not j and not i:
                for name,y0,y1 in [('1',198,391),('2',405,503)]:
                    with fitz.open(O/'figures'/('Figure'+name+'.pdf'))as prev:
                        page.show_pdf_page(fitz.Rect(x,y0,x+525,y1),prev,0)
            else:
                with fitz.open((F if j else O/'figures')/('Figure'+(k if j else PREV[i])+'.pdf'))as obj:
                    page.show_pdf_page(fitz.Rect(x,74,x+525,635),obj,0)
    report.save(D/'Figures_Before_After.pdf',garbage=4,deflate=True)
def contents(s):return ''.join(t.text or '' for t in s._element.xpath('.//a:t'))
def old_new_text(sl,old):
    # Check every excerpt in its original cell and with the original coloured verdict.
    original=read(old);after=read(sl)
    first=next(i for i in original if original[i].has_text_frame and original[i].text=='Engineering task')
    for idx in range(83,196):
        if idx==137:continue
        assert norm(contents(original[idx]))==norm(contents(after[idx]))
    for end in [False,True]:
        groups=[]
        for t in [original,after]:
            cells=defaultdict(list)
            for i in sorted(t):
                if not 196<=i<first:continue
                obj=t[i]
                row=sum(i>=k for k in [j for j,v in original.items() if j>=196 and j<first and v.left.pt<100 and v.text in ('Rheology','Thickness and','Process route','Evidence and')])
                col=sum(obj.left.pt>u for u in (100,248,386))
                for r in obj.text_frame.paragraphs[0].runs:
                    cells[row,col].extend((c,str(r.font.color.rgb) if end and col else None) for c in norm(r.text))
            groups.append(cells)
        assert len(groups[0])==20 and groups[0]==groups[1]
    for k,v in enumerate(task_blocks(original,first+2,max(original))):
        recovered=''.join(s.text for s in sl.shapes if s.name.startswith(f'Task H{k+1} line'))
        assert norm(v)==norm(recovered),(k,v,recovered)
    assert norm(contents(original[max(original)]))==norm(contents(after[max(original)]))
def check():
    stats={'inputs':{str(p.relative_to(X)):digest(p)for p in OLD+[O/(ST+'.pptx'),O/(ST+'.pdf')]},'figures':{},'documents':[]}
    old=Presentation(O/(ST+'.pptx')); deck=Presentation(PPT)
    assert len(deck.slides)==10
    with fitz.open(PDF)as master:
        assert len(master)==10
        for i,key in enumerate(IDS):
            s=deck.slides[i]
            assert not s._element.xpath('.//p:pic')
            if not i:
                assert [g.name for g in list(s.shapes)[:2]]==['Panel A','Panel B']
                for j in (0,1):
                    g=s.shapes[j]
                    assert g.left==Pt(30) and g.width==Pt(508)
                    assert [contents(t)for t in g.shapes]==[contents(t)for t in old.slides[j].shapes]
                    assert [r.attrib for r in g._element.xpath('.//a:rPr')]==[r.attrib for r in old.slides[j]._element.xpath('.//a:rPr')]
                assert s.shapes[1].top-s.shapes[0].top-s.shapes[0].height==Pt(12)
            elif 6<=i<=8:old_new_text(s,old.slides[i+1])
            else:assert norm(contents(s))==norm(contents(old.slides[i+1]))
            fig=F/f'Figure{key}.png'
            png=Image.open(fig)
            assert min(png.info['dpi'])>599.9 and png.width>=4133
            rec=stats['figures'][key]={'px':list(png.size),'dpi':600,'editable_shapes':len(s._element.xpath('.//p:sp|.//p:cxnSp'))}
            with fitz.open(F/f'Figure{key}.pdf') as one:
                pg=one[0]
                assert not pg.get_images() and not master[i].get_images() and pg.get_drawings()
                assert norm(pg.get_text())==norm(master[i].get_text()),key
                if i in [2,3,4]:
                    top=[a for b in pg.get_text('dict')['blocks']for l in b.get('lines',[])for a in l['spans'] if a['bbox'][1]<10 and len(a['text'].strip())>2]
                    assert len(top)==2 and abs(top[0]['origin'][1]-top[1]['origin'][1])<.02
                    assert all(abs(a['size']-8.5)<.02 for a in top)
                    rec['heading_size_pt']=[round(a['size'],3) for a in top]
                    rec['baseline_pt']=[round(a['origin'][1],3)for a in top]
                if i==3:assert all(t in pg.get_text()for t in ['FAIL → PASS (37)','UNKNOWN → PASS (5)','PASS → PASS (30)','Remaining FAIL/UNR (4)','69.6%'])
                if i in [6,7,8]:
                    rec.update(verified_excerpt_cells=15,verified_row_headers=5,verified_score_cells=54,verified_judgements=12,task_preserved=True)
    lines=['# 投稿图件修改前后对照','','本次以以下两份文件为底本。','',*[f'- {p.relative_to(X)}' for p in OLD],'','[逐图对照 PDF](Figures_Before_After.pdf) 左侧为原图，右侧为投稿版。','','| 原图 | 投稿版 | 变化 |','|---|---|---|','| 1、2 | 1A、1B | 上下组合。原流程图中的 a、b 保留。 |','| 3 | 2 | 仅改编号。 |','| 4、5、6 | 3、4、5 | 对齐左右标题、子图标签，统一印刷标题字号。 |','| 7 | 6 | 仅改编号。 |','| 8a、8b、8c | 7、8、9 | 各自独立编号。四类约束使用蓝、紫、赭、绿标识。判定色保留。题目增加边框，分两栏排版。 |','| S1 | S1 | 沿用原图。 |','','Word 内使用 600 dpi 源图。三张案例等比例排至 160 mm 宽，其余图约 175 mm 宽。独立图均按 175 mm 宽导出。','','## 正文与图注的全部文字变更','','按旧稿顺序列出。段落序号为 Word 文档主体中的位置，计入表格和插图。原生公式按字符显示，已另外比对公式对象。','']
    for j in (0,1):
        with zipfile.ZipFile(OLD[j])as z,zipfile.ZipFile(NEW[j])as zz:
            assert not zz.testzip()
            a,b=body(z),body(zz)
            for tag in ('oMath','tbl'):
                def tags(p):return Counter(ET.tostring(t,method='c14n')for t in p.iter('{*}'+tag))
                assert tags(a)==tags(b)
            for name in zz.namelist():
                if not name.startswith('word/media/') and (j or name not in ['word/document.xml','word/_rels/document.xml.rels']):
                    assert z.read(name)==zz.read(name),name
            rel={s.get('Id'):'word/'+s.get('Target') for s in ET.fromstring(zz.read('word/_rels/document.xml.rels'))}
            names=['S1'] if j else IDS[:-1]
            pics=[p for p in b if pic(p)is not None]
            assert len(pics)==len(names)
            for n,p in zip(names,pics):
                assert zz.read(rel[pic(p).get(R+'embed')])==(F/f'Figure{n}.png').read_bytes()
            if not j:
                changes=0
                assert len(b)==len(a)-2
                for idx,orig in enumerate(a):
                    if idx in (22,25,26):continue
                    if idx==23:
                        oldtext=line(orig)+'\n\n'+line(a[26]);newtext=line(b[24]);kind='合并图注'
                    else:
                        oldtext=line(orig)
                        after=b[22 if idx==24 else idx-2 if idx>26 else idx]
                        newtext=line(after)
                        assert ref.sub(num,oldtext)==newtext,(idx,newtext[:60])
                        kind='图注' if re.match(r'图 \d[a-c]?　',oldtext) else '正文引用'
                    if oldtext==newtext:continue
                    changes+=1
                    lines.extend([f'### {kind} · 原稿第 {idx+1} 段'+('与第 27 段' if idx==23 else ''),'','**修改前**','',oldtext,'','**修改后**','',newtext,''])
                assert [line(p).split('　')[0]for p in b if re.match(r'图 \d　',line(p))]==['图 '+n for n in names]
                stats['body_and_caption_comparisons']=changes
            with fitz.open(Q/f'doc0{j}.pdf') as prev,fitz.open(Q/f'doc1{j}.pdf') as doc:
                assert len(prev)==len(doc)
                pages={}
                for pg in doc:
                    s=norm(pg.get_text())
                    for n in names:
                        cap=next(line(p) for p in b if re.match('图 '+n+r'[\s　]',line(p)) and ('　'in line(p) or n=='S1'))
                        if norm(cap)[:15] in s:
                            assert norm(cap)[-10:] in s and pg.get_image_info(),(n,pg.number,norm(cap)[-10:])
                            pages[n]=pg.number+1
                assert list(pages)==names,pages
                stats['documents'].append({'name':NEW[j].name,'pages':len(doc),'caption_with_figure':pages,'unchanged_OMML':len(b.findall('.//{*}oMath')),'unchanged_tables':len(b.findall('.//{*}tbl'))})
    lines+=['## 补充材料','','文字没有变化。图 S1 保留原编号，恢复为高清源图。']
    (D/'正文文字逐项对照.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(stats['documents'],stats['body_and_caption_comparisons'])
    (D/'QA.json').write_text(json.dumps(stats,ensure_ascii=False,indent=2),encoding='utf-8')
    compare()
    for j,name in enumerate(['Main','Supplement']):
        (D/f'{name}_Word_Proof.pdf').write_bytes((Q/f'doc1{j}.pdf').read_bytes())
    m=D/'SHA256.json'
    listing={p.relative_to(D).as_posix():dict(bytes=p.stat().st_size,sha256=digest(p))for p in sorted(D.rglob('*'))if p.is_file() and p!=m and Q not in p.parents}
    m.write_text(json.dumps(listing,ensure_ascii=False,indent=2),encoding='utf8')
    assert all(digest(D/k)==v['sha256'] for k,v in listing.items())

if __name__=='__main__':
    for action in sys.argv[1:]:
        {'deck':deck,'pdf':office,'export':export,'word':word,'proof':lambda:office(True),'check':check}[action]()
